"""Digital multi-node checks for 24-bit Discovery01 + INFO and optional LED.

The existing instruction, UART, Flash and shared-bus interpreters are used
unchanged. Only initial EEPROM fixtures and diagnostic-log bounds are added.
The enumeration algorithm's packet factory is adapted in this process to
host CRC-F8; the original module on disk is not modified. Collision presence is
an ideal observation oracle, NOT an electrical USB/RS-485 collision decoder.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from time import perf_counter

sys.dont_write_bytecode = True
from check_combined import HERE, ROOT, APP, Check, PolarityMCU, load
from assemble_local import SOURCE, sha, profile_name
from check_combined import range_packet, select_token, INFO_REQUEST, parse_info
from discovery_model import DiscoveryBus
from model_bus import BOOT, F_CPU, RAMEND

sys.path.insert(0, str(ROOT/'experiments/discovery_protocol'))
import enum32

# A packet-format adapter, not an execution-state or CPU-model override.
enum32.range_packet = range_packet
enum32.select_token = select_token
enum32.MAX_ID = 0xFFFFFE
enum32.MAX_U32 = 0xFFFFFF


BusObserver = PolarityMCU

def run(led_enabled=True):
    started = perf_counter()
    rate = 115200
    paths = [SOURCE, Path(__file__), HERE/'check_combined.py', HERE/'host_frames.py',
             ROOT/'experiments/polarity256_gpio_eeprom/polarity_model.py',
             ROOT/'experiments/info256_eeprom/eeprom_model.py',
             ROOT/'experiments/discovery_protocol/enum32.py']
    paths += [ROOT/'tests'/name for name in
              ('model_base.py', 'model_strict.py', 'model_bus.py',
               'slow_model.py', 'discovery_model.py')]
    levels=(0,1) if led_enabled else (1,)
    paths += [HERE/'build_local'/profile_name(active_level=level,led_enabled=led_enabled)/f'baud_{rate}'/name
              for level in levels for name in ('program.bin','disassembly.txt','symbols.txt','build.json')]
    before_hashes = {str(p.relative_to(ROOT)): sha(p) for p in paths}
    image = load(rate,led_enabled=led_enabled)
    check = Check(image, rate, 'sw_gate',led_enabled=led_enabled)
    # Two 24-bit IDs cross a byte/carry boundary and have the same canonical
    # CRC8. The selected-ID check must still distinguish them in full.
    identities = (0x07FFFF, 0x0800F3)
    addresses = (17, 233)
    nodes = []
    for index, (identity, address) in enumerate(zip(identities, addresses)):
        level = 1-index if led_enabled else 1
        personalized = load(rate,active_level=level,led_enabled=led_enabled).with_token(select_token(identity))
        eeprom = bytes([address]) + bytes((k * 37 + index) & 255 for k in range(1, 512))
        node = BusObserver(personalized, flags=2, stack_top=0x8E, seed=index,
                           tied_receiver=True, eeprom=eeprom, active_level=level,led_enabled=led_enabled,
                           eear_initial=(0x1A5 + index) & 511)
        node.flash[:BOOT] = APP
        node.ram[RAMEND-1:RAMEND+1] = bytes(2)
        node.run_until(lambda: node.pc == check.sym['select_start'])
        check.stable(node)
        nodes.append(node)
    assert nodes[0].image.token[-1] == nodes[1].image.token[-1]
    snapshots = [bytes(node.flash) for node in nodes]
    bus = DiscoveryBus(nodes)
    counts = {'range_queries': 0, 'collision_queries': 0, 'verified_ids': []}

    def rearm():
        end = bus.send_break(duration=F_CPU//100)
        bus.run_until(lambda: all(node.cycles >= end and node.pc == check.sym['select_start']
                                  for node in nodes))
        assert not bus.active_drivers
        assert not any(node.led_on for node in nodes)
        for node in nodes:
            assert not node.rx and not node.scheduled_rx and not node.wd_reset
            check.stable(node)

    def exchange(packet, expected, source):
        first = len(bus.outputs)
        collisions = len(bus.collisions)
        end = bus.send(packet)
        bus.run_until(lambda: len(bus.outputs) >= first + len(expected)
                      and not bus.active_drivers
                      and all(node.cycles >= end + (len(expected)+2)*node.uart_frame_cycles
                              for node in nodes))
        output = bus.outputs[first:]
        assert bytes(byte for _, _, byte in output) == expected
        assert all(index == source for _, index, _ in output)
        assert len(bus.collisions) == collisions
        assert [node.led_on for node in nodes] == [led_enabled and index == source for index in range(len(nodes))]
        return bytes(byte for _, _, byte in output)

    def query(packet):
        rearm()
        assert len(packet)==10 and packet[4] == 0 and packet[9] == 1
        upper = int.from_bytes(packet[:3], 'little')
        lower = int.from_bytes(packet[5:8], 'little')
        first, collisions = len(bus.outputs), len(bus.collisions)
        end = bus.send(packet)
        bus.run_to(end + 3*nodes[0].uart_frame_cycles + 256)
        output = bus.outputs[first:]
        expected = {index for index, identity in enumerate(identities) if lower < identity <= upper}
        assert {source for _, source, _ in output} == expected
        assert len(output) == len(expected) and all(byte == 1 for _, _, byte in output)
        assert not bus.active_drivers and not any(node.led_on for node in nodes)
        for node, flash in zip(nodes, snapshots):
            assert bytes(node.flash) == flash and not node.spm_actions and not node.dirty_words
            assert not node.rx and not node.scheduled_rx and not node.io[0x0A] & 0x10
            check.stable(node)
        counts['range_queries'] += 1
        if counts['range_queries'] % 16 == 0:
            print('CHECK: multi-node Discovery01 queries', counts['range_queries'], flush=True)
        if len(bus.collisions) > collisions:
            assert len(expected) > 1
            counts['collision_queries'] += 1
            return enum32.Presence.COLLISION
        return enum32.Presence.PRESENT if output else enum32.Presence.ABSENT

    def verify(token):
        identity = int.from_bytes(token[:3], 'little')
        index = identities.index(identity)
        rearm()
        exchange(token + bytes.fromhex('30 20'), bytes.fromhex('20 2e'), index)
        answer = exchange(INFO_REQUEST, bytes([0x20, addresses[index], 0x2E]), index)
        assert parse_info(answer) == addresses[index]
        exchange(bytes.fromhex('03 00 1f 00 20'),
                 b'\x20' + nodes[index].image.binary + b'\x2e', index)
        counts['verified_ids'].append({'id': f'{identity:06X}',
                                       'EEPROM_address_byte': addresses[index]})
        return True

    devices = enum32.enumerate_ids(query, verify)
    assert [device.device_id for device in devices] == sorted(identities, reverse=True)
    assert max(device.binary_rounds for device in devices) <= 24
    print('PASS: two-node Discovery01 enumeration, full-image read, INFO; LED enabled:',led_enabled,flush=True)

    # A visible selected interval must not let either the selected node or
    # a parked peer time out. Repeated SYNC traffic feeds both WDT paths.
    rearm()
    exchange(select_token(identities[0]) + bytes.fromhex('30 20'), bytes.fromhex('20 2e'), 0)
    start = max(node.cycles for node in nodes)
    for _ in range(11):
        bus.run_to(max(node.cycles for node in nodes) + F_CPU//10)
        exchange(bytes.fromhex('30 20'), bytes.fromhex('20 2e'), 0)
        assert all(not node.wd_reset and node.pc != 0 for node in nodes)
    elapsed = min(node.cycles for node in nodes) - start
    assert elapsed > F_CPU and all(node.last_wdr > start + F_CPU for node in nodes)
    rearm()
    bus.run_to(max(node.cycles for node in nodes) + F_CPU//10)
    assert not any(node.led_on for node in nodes)
    exchange(select_token(identities[1]) + bytes.fromhex('30 20'), bytes.fromhex('20 2e'), 1)
    exchange(INFO_REQUEST, bytes([0x20, addresses[1], 0x2E]), 1)
    for node, flash in zip(nodes, snapshots):
        assert bytes(node.flash) == flash and not node.spm_actions and not node.eeprom_write_attempts
        assert not node.wd_reset and not node.self_echo_received
        check.stable(node)
    assert before_hashes == {str(p.relative_to(ROOT)): sha(p) for p in paths}
    report = {
        'status': 'PASS_bounded_digital_bus_NOT_electrical_qualification',
        'baud': rate, 'node_count': len(nodes), 'counts': counts,'identity_bits':24,
        'LED_enabled': led_enabled,
        'LED_active_levels': [node.active_level for node in nodes] if led_enabled else [],
        'maximum_binary_rounds': max(device.binary_rounds for device in devices),
        'image_personalization': 'static ID+CRC immediates before first instruction',
        'personalized_binary_sha256': [hashlib.sha256(node.image.binary).hexdigest() for node in nodes],
        'EEPROM_fixtures': 'initial EEPROM[0] values 17 and 233 before first instruction',
        'all_Flash_unchanged': True, 'all_EEPROM_unchanged': True,
        'keepalive': {'transactions': 11, 'idle_ms': 100, 'elapsed_seconds': elapsed/F_CPU,
                      'selected_and_parked_watchdogs_fed': True,
                      'LED_sequence': [[True, False], [False, False], [False, True]] if led_enabled else [],
                      'BREAK_ms': 10, 'visible_OFF_ms': 100},
        'maximum_call_depth': max(node.max_stack_depth for node in nodes),
        'minimum_SP': min(node.minimum_sp for node in nodes),
        'status_diagnostic_rows_omitted': [node.status_rows_omitted for node in nodes],
        'input_sha256_pre_and_post_equal': before_hashes,
        'collision_presence': 'ideal oracle from overlapping DE; no physical collision byte decoder',
        'host_suspend_USB_latency_analog_bus_NOT_qualified': True,
        'hardware_access': False, 'gnu_toolchain_assembled': False,
        'elapsed_seconds': round(perf_counter()-started, 3),
    }
    path = HERE/('verification_bus.json' if led_enabled else 'verification_bus_no_led.json')
    path.write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps({'report': str(path), 'elapsed_seconds': report['elapsed_seconds']}, indent=2))


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-led',action='store_true')
    run(not parser.parse_args().no_led)
