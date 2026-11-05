"""r2 BREAK tests using generated words and the UNCHANGED frozen executor.

Three kinds of evidence are deliberately distinguished in the output:

* Ordinary bounded instruction execution (all reset causes, GPIO/baud images,
  readiness ordering, interrupted sessions and two nodes sharing a wire).
* A literal 2-second BREAK, with a synthetic 2.5-second EEPROM write: every
  instruction and peripheral clock is executed, without time acceleration.
* An inductive hold-loop check: the decoded four instructions have no counter,
  every blocked path returns to WDR in five cycles, and executed fixed-point
  states agree. This establishes arbitrary repetition while inputs stay fixed,
  NOT a claim that an infinite or million-second simulation was executed.

Idle timeout tests use a separate, explicit fixed-point acceleration. After
64 real traversals of a decoded, event-free polling loop without WDR, only
whole proven loop periods are advanced through the unchanged peripheral
clock. No register, flag, PC, stack, watchdog timestamp or memory is changed
by the test. The final instruction(s) raise the actual model WatchdogReset;
that event is not represented as an executed reset vector or application run.
"""
from __future__ import annotations

from dataclasses import dataclass
import time

from discovery_model import DiscoveryBus
from model_bus import BOOT, F_CPU, RAMEND, WatchdogReset
from polarity_model import PolarityMCU


@dataclass(frozen=True)
class Profile:
    rate: int
    enabled: bool
    active: int
    generated: object
    image: object


def fresh(api, profile, *, flags=2, mailbox=0, reset_r1=0xa5, seed=0,
          lows=(), busy=False, completion=None):
    arguments = dict(flags=flags, seed=seed, stack_top=0x8e,
                     eeprom=bytes(profile.generated.eeprom), eear_initial=0x1a5,
                     reset_r1=reset_r1, led_enabled=profile.enabled,
                     active_level=profile.active, lows=lows, eewe_busy=busy,
                     eewe_clear_cycle=completion)
    if busy and completion is not None:
        arguments.update(pending_eeprom_address=0, pending_eeprom_value=99)
    mcu = PolarityMCU(profile.image, **arguments)
    api.initial_fixture(mcu, mailbox, reset_r1)
    return mcu


def architectural_state(mcu):
    """Observable state, omitting only clocks and diagnostic histories.

    Watchdog last_wdr is checked separately: changing it is the hold loop's
    essential effect and is forbidden in the accelerated idle-loop proof.
    """
    return (mcu.pc, tuple(mcu.r), mcu.sreg(), tuple(mcu.io), bytes(mcu.ram),
            bytes(mcu.flash), tuple(mcu.stack), mcu.get_sp(), bytes(mcu.spm_page),
            frozenset(mcu.dirty_words), mcu.pending_spm, mcu.spm_armed,
            mcu.rww_blocked, bytes(mcu.eeprom), mcu.eewe_busy, mcu.eear,
            mcu.ubrrh, mcu.ucsrc, mcu.wd_period, mcu.wd_reset,
            mcu.udre, mcu.txc, mcu.tx_done, mcu.tx_complete_delivered,
            tuple(mcu.tx), tuple(mcu.rx), tuple(mcu.scheduled_rx),
            mcu.wire_low_count, tuple(mcu.wire_events),
            tuple(mcu._rxen_history), tuple(mcu._de_history))


def one_loop(mcu, start, *, limit=12):
    assert mcu.pc == start
    first = mcu.cycles
    executed = []
    for _ in range(limit):
        executed.append((mcu.pc, mcu.instructions[mcu.pc]))
        mcu.step()
        if mcu.pc == start:
            return mcu.cycles - first, executed
    raise AssertionError(f"Not a bounded fixed-point loop at {start:#x}")


def assert_blocked(mcu, *, spm_count=0, eear_count=0, reads=0):
    assert not mcu.io[0x0a] & 0x10 and not mcu.io[0x12] & 4
    assert not mcu.led_on and not mcu.i and not mcu.wd_reset
    assert len(mcu.spm_events) == spm_count and len(mcu.eear_writes) == eear_count
    assert len(mcu.eeprom_reads) == reads and not mcu.eeprom_write_attempts


def structure_and_hold_invariants(api, profiles):
    count = 0
    for profile in profiles:
        image = profile.image
        wait = image.symbols["break_wait_release"]
        branch = image.code[image.symbols["mailbox_done"]]
        assert branch[0] == "rjmp" and branch[2] == image.symbols["park_high"]
        assert image.code[wait] == ("wdr", [], None)
        assert image.code[wait + 2][0] == "sbis"
        assert tuple(int(x, 0) for x in image.code[wait + 2][1]) == (0x1c, 1)
        assert image.code[wait + 4][0] == "sbis"
        assert tuple(int(x, 0) for x in image.code[wait + 4][1]) == (0x10, 0)
        assert image.code[wait + 6][0] == "rjmp" and image.code[wait + 6][2] == wait
        assert image.code[image.symbols["park_low"] + 4] == ("wdr", [], None)
        # No counter or architectural write is reachable inside this SCC;
        # WDR's timestamp is the sole state change during blocked iterations.
        for busy, low in ((False, True), (True, False), (True, True)):
            mcu = fresh(api, profile, busy=busy,
                        lows=((0, F_CPU * 1_000_000),) if low else ())
            mcu.run_until(lambda: mcu.pc == wait)
            state = architectural_state(mcu)
            for _ in range(64):
                before = mcu.cycles
                period, executed = one_loop(mcu, wait)
                assert period == 5 and executed[0][1][0] == "wdr"
                assert sum(op[0] == "wdr" for _, op in executed) == 1
                assert mcu.last_wdr == before and not mcu.wd_reset
                assert architectural_state(mcu) == state
            assert_blocked(mcu)
            assert mcu.cycles - mcu.last_wdr == 5 < mcu.wd_period
            count += 1
    assert count == 63
    print(f"PASS HOLD invariant: {count} baud/LED/EEWE/RX cases, 64 real five-cycle loops each; counter-free decoded graph proves arbitrary fixed-input repetition, not infinite execution.", flush=True)
    return count


def reset_gate_tests(api, profiles):
    count = low_qualified = direct = handed_to_application = 0
    for profile in (p for p in profiles if p.rate == 115200):
        for flags in range(16):
            for mailbox in (0, 0xffd3, 0xffff):
                for reset_r1 in (0, 0xa5):
                    for low in (False, True):
                        mcu = fresh(api, profile, flags=flags, mailbox=mailbox,
                                    reset_r1=reset_r1, seed=count,
                                    lows=((0, 100000),) if low else ())
                        wait = profile.image.symbols["break_wait_release"]
                        mcu.run_until(lambda: mcu.pc in (0, wait))
                        accepted_directly = bool(flags & 2 or flags & 8 and mailbox == 0xffd3)
                        assert mcu.r[2] == flags and mcu.io[0x34] == flags & 4
                        assert mcu.ram[RAMEND] == 4 and mcu.r[1] == reset_r1
                        assert mcu.r[18:20] == [0x8e, 0x18] and not mcu.i
                        assert not mcu.spm_events and not mcu.eear_writes and not mcu.eeprom_reads
                        assert bytes(mcu.flash) == bytes(profile.generated.flash)
                        if low or accepted_directly:
                            assert mcu.pc == wait and mcu.get_sp() == 0x8e
                            assert mcu.wd_period == F_CPU and mcu.uart_baud == profile.rate
                            if accepted_directly:
                                assert mcu.cycles < 50
                                direct += 1
                            else:
                                assert 22000 <= mcu.cycles <= 22060
                                low_qualified += 1
                            if low:
                                assert one_loop(mcu, wait)[0] == 5
                                assert_blocked(mcu)
                            else:
                                mcu.run_until(lambda: mcu.pc == profile.image.symbols["select_start"])
                                api.accepted(mcu, rate=profile.rate, bus_address=37, flags=flags)
                        else:
                            # Stop BEFORE executing the factory trampoline:
                            # otherwise that application stub would mask a
                            # wrong reset-to-application decision.
                            assert mcu.pc == 0 and mcu.cycles < 40
                            assert mcu.io[0x0a] == 0 and mcu.io[0x09] == 0
                            assert mcu.get_sp() == 0 and not mcu.stack
                            assert mcu.wd_period == int(F_CPU * .016)
                            handed_to_application += 1
                        count += 1
    assert count == 576 and low_qualified == handed_to_application == 120
    print(f"PASS reset gate: {count} all-flag/mailbox/r1 LOW/HIGH cases; {low_qualified} qualified LOW entries versus {handed_to_application} genuine PC=0 handoffs, including non-mailbox WDT/BOR. BORF retained; r1 unspecified until RWW helper.", flush=True)
    return count


def zero_byte_tests(api, profiles):
    count = 0
    bit = F_CPU // 9600
    assert 9 * bit == 6912 < 22000
    for profile in profiles:
        for flags in (1, 4, 8):
            mcu = fresh(api, profile, flags=flags)
            mcu.add_serial_waveform(b"\x00", 9600, start=0)
            mcu.run_until(lambda: mcu.pc in (0, profile.image.symbols["boot_enable"]))
            assert mcu.pc == 0 and 9 * bit <= mcu.cycles < 9 * bit + 30
            assert mcu.r[1] == 0xa5 and mcu.io[0x0a] == 0
            assert not mcu.eeprom_reads and not mcu.spm_events and not mcu.wd_reset
            count += 1
        mcu = fresh(api, profile)
        mcu.run_until(lambda: mcu.pc == profile.image.symbols["select_start"])
        api.select_sync(mcu)
        api.park_packet(mcu, b"\x00")
        mcu.capture_pin_intervals = True
        end = mcu.add_serial_waveform(b"\x00" * 16, 9600, start=mcu.cycles + 32)
        mcu.run_until(lambda: mcu.cycles >= end + 12)
        assert not mcu.io[0x0a] & 0x10 and not mcu.led_on
        assert len(mcu.eeprom_reads) == 1 and not mcu.wd_reset
        assert mcu.maximum_pin_interval <= (10 if profile.enabled else 8)
        assert mcu.maximum_low_sample_interval <= 7
        count += 1
    assert count == 84
    print(f"PASS 9600 zero byte: {count} POR/BOR/WDT and PARK cases across all baud/LED profiles; 6912-cycle LOW is not the 22000-cycle BREAK, including 16 consecutive zero frames.", flush=True)
    return count


def readiness_order_tests(api, profiles):
    count = 0
    for profile in (p for p in profiles if p.rate == 115200):
        for release, completion in ((30000, 60000), (60000, 30000), (60000, 60000)):
            mcu = fresh(api, profile, flags=4, busy=True, completion=completion,
                        lows=((0, release),))
            mcu.run_until(lambda: mcu.pc == profile.image.symbols["break_wait_release"])
            assert_blocked(mcu)
            mcu.run_until(lambda: mcu.cycles >= min(release, completion))
            assert_blocked(mcu)
            mcu.run_until(lambda: mcu.pc == profile.image.symbols["select_start"])
            api.accepted(mcu, rate=profile.rate, bus_address=99, flags=4)
            assert all(cycle >= max(release, completion) for cycle, *_ in mcu.spm_events)
            assert all(cycle >= max(release, completion) for cycle, *_ in mcu.eear_writes)
            assert len(mcu.eewe_completion_events) == 1
            assert bytes(mcu.flash) == bytes(profile.generated.flash)
            count += 1
    assert count == 9
    print(f"PASS dual readiness: {count} RX-first, EEWE-first and simultaneous completions; no SPM/EEAR/read before BOTH conditions, including BOR entry.", flush=True)
    return count


def interrupted_session_tests(api, profiles):
    count = 0
    for profile in profiles:
        for writing in (False, True):
            mcu = fresh(api, profile)
            mcu.run_until(lambda: mcu.pc == profile.image.symbols["select_start"])
            if writing:
                api.select_sync(mcu)
                packet = b"\x02\x40\x00\x40" + bytes(range(8))
            else:
                packet = profile.image.token[:2]
            mcu.feed(packet)
            mcu.run_until(lambda: not mcu.scheduled_rx and not mcu.rx
                          and mcu.pc == profile.image.symbols["getch"])
            assert len(mcu.dirty_words) == (4 if writing else 0)
            assert not mcu.spm_actions and not mcu.pending_spm
            old_spm, old_eear, old_reads = len(mcu.spm_events), len(mcu.eear_writes), len(mcu.eeprom_reads)
            discarded = mcu.discarded_stack_frames
            end = mcu.break_signal(duration=50000)
            wait = profile.image.symbols["break_wait_release"]
            mcu.run_until(lambda: mcu.pc == wait)
            assert mcu.cycles < end and mcu.get_sp() == 0x8e and not mcu.stack
            assert mcu.discarded_stack_frames > discarded
            assert len(mcu.dirty_words) == (4 if writing else 0)
            assert_blocked(mcu, spm_count=old_spm, eear_count=old_eear, reads=old_reads)
            for _ in range(8):
                assert one_loop(mcu, wait)[0] == 5
            mcu.run_until(lambda: mcu.pc == profile.image.symbols["select_start"]
                          and len(mcu.eeprom_reads) == old_reads + 1)
            assert mcu.cycles >= end and not mcu.dirty_words and not mcu.pending_spm
            assert mcu.r[1] == 0 and not mcu.led_on and not mcu.rx
            assert mcu.spm_events[old_spm:] and all(cycle >= end for cycle, *_ in mcu.spm_events[old_spm:])
            assert all(command == 17 for _, command, _ in mcu.spm_events[old_spm:])
            assert bytes(mcu.flash) == bytes(profile.generated.flash)
            api.select_sync(mcu)
            assert mcu.led_on == profile.enabled and not mcu.eeprom_write_attempts
            count += 1
    assert count == 42
    print(f"PASS interrupted sessions: {count} partial SELECT / four-dirty-word WRITE recoveries across all baud/LED profiles; held BREAK neither writes Flash nor accesses EEPROM, release clears buffer and abandoned stack before fresh SELECT.", flush=True)
    return count


def idle_timeout_event(mcu, start):
    """Accelerate only a proven event-free architectural fixed point.

    This function never services or postpones WDT. Whole idle loops contain
    no WDR and leave all modeled architectural state invariant. Peripheral
    advance is therefore equivalent to those loops until the next event,
    whose deadline here is exactly the unchanged watchdog. Histories/counts
    are diagnostics and not manufactured for the skipped iterations.
    """
    mcu.run_until(lambda: mcu.pc == start)
    assert mcu.bus is None, "Idle acceleration is only proved for isolated nodes"
    assert not mcu.scheduled_rx and not mcu.rx and not mcu.wire_events
    assert not mcu.wire_low_count and not mcu.pending_spm and not mcu.eewe_busy
    assert not mcu.spm_armed and mcu._eeprom_pending_stall == 0
    assert mcu.tx_done is None or mcu.tx_complete_delivered
    assert mcu.udre_at is None or mcu.udre_at <= mcu.cycles
    assert mcu.udre and mcu.txc
    period, path = one_loop(mcu, start)  # Warm-up normalizes PARK's MOVW pair.
    assert period in (3, 8, 10)
    allowed = {"sbis", "sbic", "rjmp", "movw", "cbi", "sbi"}
    assert all(instruction[0] in allowed for _, instruction in path)
    assert not any(instruction[0] == "wdr" for _, instruction in path)
    state, last_wdr = architectural_state(mcu), mcu.last_wdr
    for _ in range(64):
        actual_period, actual_path = one_loop(mcu, start)
        assert (actual_period, actual_path) == (period, path)
        assert architectural_state(mcu) == state and mcu.last_wdr == last_wdr
    deadline = last_wdr + mcu.wd_period
    assert mcu.wd_period == F_CPU and mcu.cycles < deadline
    repetitions = (deadline - mcu.cycles - 1) // period
    assert repetitions > 0
    first = mcu.cycles
    mcu.advance(repetitions * period)
    assert mcu.cycles == first + repetitions * period < deadline
    assert architectural_state(mcu) == state and mcu.last_wdr == last_wdr
    try:
        for _ in range(16):
            mcu.step()
    except WatchdogReset:
        assert mcu.wd_reset and mcu.last_wdr == last_wdr
        assert deadline <= mcu.cycles <= deadline + 1
        return repetitions
    raise AssertionError("Actual watchdog deadline failed to raise WatchdogReset")


def timeout_tests(api, profiles):
    count = accelerated_iterations = 0
    for profile in profiles:
        for state in ("no-select", "partial-select", "selected", "bad-select-park"):
            mcu = fresh(api, profile)
            mcu.run_until(lambda: mcu.pc == profile.image.symbols["select_start"])
            if state == "partial-select":
                mcu.feed(profile.image.token[:2])
                mcu.run_until(lambda: not mcu.scheduled_rx and not mcu.rx
                              and mcu.pc == profile.image.symbols["getch"])
            elif state == "selected":
                api.select_sync(mcu)
            elif state == "bad-select-park":
                bad = profile.image.token[:-1] + bytes([profile.image.token[-1] ^ 1])
                api.park_packet(mcu, bad + b"\x30")
            start = profile.image.symbols["park_high" if state == "bad-select-park" else "getch"]
            accelerated_iterations += idle_timeout_event(mcu, start)
            assert bytes(mcu.flash) == bytes(profile.generated.flash)
            assert not mcu.spm_actions and not mcu.eeprom_write_attempts
            count += 1
    assert count == 84
    print(f"PASS post-release WDT: {count} actual WatchdogReset deadline events after idle/partial SELECT, selected idle or bad-SELECT PARK. {accelerated_iterations} event-free idle-loop repetitions certified and clock-advanced; no claim of literal idle-second execution or executed reset vectors.", flush=True)
    return count


def literal_long_hold(api, profiles):
    profile = next(p for p in profiles if p.rate == 115200 and p.enabled and p.active == 1)
    release, completion = 2 * F_CPU, 5 * F_CPU // 2
    mcu = fresh(api, profile, flags=4, lows=((0, release),), busy=True, completion=completion)
    started = time.monotonic()
    # Every clock here comes from an executed instruction. The exaggerated
    # EEPROM completion is a stress fixture, not a real EEPROM time promise.
    mcu.run_until(lambda: mcu.cycles >= release, limit=12_000_000)
    assert mcu.eewe_busy and not mcu.wire_low_count and not mcu.wd_reset
    assert_blocked(mcu)
    assert mcu.cycles - mcu.last_wdr <= 5
    mcu.run_until(lambda: mcu.pc == profile.image.symbols["select_start"], limit=4_000_000)
    api.accepted(mcu, rate=profile.rate, bus_address=99, flags=4)
    assert mcu.cycles >= completion and mcu.cycles - mcu.last_wdr < 64
    assert all(cycle >= completion for cycle, *_ in mcu.spm_events)
    assert all(cycle >= completion for cycle, *_ in mcu.eear_writes)
    assert len(mcu.eewe_completion_events) == 1 and not mcu.wd_reset
    api.select_sync(mcu)
    assert mcu.led_on and bytes(mcu.flash) == bytes(profile.generated.flash)
    elapsed = time.monotonic() - started
    print(f"PASS literal hold: 2.000000 simulated seconds of BREAK and 2.500000 seconds of synthetic EEWE busy, all instructions executed (no acceleration); release waits for EEPROM, then SELECT works; wall {elapsed:.2f}s.", flush=True)
    return 1


def two_board_keepalive(api, generator, encoder):
    profiles, nodes = [], []
    # Same CRC, different 24-bit identities crossing a carry boundary.
    for index, identity in enumerate((0x07ffff, 0x0800f3)):
        generated = generator.make(rate=9600, identity=identity, active=1 - index,
                                   bus_address=17 + index)
        profile = Profile(9600, True, 1 - index, generated, api.decode_image(generated, encoder))
        profiles.append(profile)
        mcu = fresh(api, profile, seed=index)
        mcu.run_until(lambda: mcu.pc == profile.image.symbols["select_start"])
        nodes.append(mcu)
    assert profiles[0].image.token[-1] == profiles[1].image.token[-1]
    bus = DiscoveryBus(nodes)

    def exchange(packet, expected, source):
        before, collisions = len(bus.outputs), len(bus.collisions)
        end = bus.send(packet)
        bus.run_until(lambda: len(bus.outputs) >= before + len(expected)
                      and not bus.active_drivers
                      and all(node.cycles >= end + (len(expected) + 2) * node.uart_frame_cycles
                              for node in nodes))
        output = bus.outputs[before:]
        assert bytes(byte for _, _, byte in output) == expected
        assert all(index == source for _, index, _ in output)
        assert len(bus.collisions) == collisions
        assert [node.led_on for node in nodes] == [index == source for index in range(2)]
        assert all(not node.scheduled_rx and not node.rx and not node.wd_reset for node in nodes)

    exchange(profiles[0].image.token + b"\x30\x20", b"\x20\x2e", 0)
    assert not nodes[1].io[0x0a] & 0x10 and len(nodes[1].eeprom_reads) == 1
    first = max(node.cycles for node in nodes)
    wall = time.monotonic()
    for _ in range(5):
        expected = b"\x20" + bytes(nodes[0].flash[0x40:0x140]) + b"\x2e"
        exchange(b"\x03\x40\x00\x00\x20", expected, 0)
        assert not nodes[1].io[0x0a] & 0x10 and len(nodes[1].eeprom_reads) == 1
    elapsed = min(node.cycles for node in nodes) - first
    assert elapsed > F_CPU and all(node.last_wdr > first + F_CPU for node in nodes)
    end = bus.send_break(duration=F_CPU // 100)
    bus.run_until(lambda: all(node.cycles >= end and len(node.eeprom_reads) == 2
                              and node.pc == node.image.symbols["getch"] for node in nodes))
    assert not bus.active_drivers and not any(node.led_on for node in nodes)
    exchange(profiles[1].image.token + b"\x30\x20", b"\x20\x2e", 1)
    exchange(b"\x03\x00\x40\x01\x20", b"\x20\x12\x2e", 1)
    for node, profile in zip(nodes, profiles):
        assert bytes(node.flash) == bytes(profile.generated.flash)
        assert not node.spm_actions and not node.eeprom_write_attempts
        assert not node.wd_reset and not node.self_echo_received and not node.rx_overruns
    print(f"PASS literal two-board bus: {elapsed / F_CPU:.6f}s of ordinary 9600-baud READ traffic with one selected node and one PARK neighbour, all instructions executed (wall {time.monotonic() - wall:.2f}s); both watchdogs fed, repeated BREAK and target swap work, same CRC never aliases IDs.", flush=True)
    return 1


def run_holdbreak_tests(api, generator, encoder):
    profiles = []
    for rate in api.RATES:
        for enabled, active in ((True, 0), (True, 1), (False, 1)):
            generated = generator.make(rate=rate, led=("D", 3) if enabled else None, active=active)
            profiles.append(Profile(rate, enabled, active, generated, api.decode_image(generated, encoder)))
    total = structure_and_hold_invariants(api, profiles)
    total += reset_gate_tests(api, profiles)
    total += zero_byte_tests(api, profiles)
    total += readiness_order_tests(api, profiles)
    total += interrupted_session_tests(api, profiles)
    total += timeout_tests(api, profiles)
    total += literal_long_hold(api, profiles)
    total += two_board_keepalive(api, generator, encoder)
    assert total == 860
    return total
