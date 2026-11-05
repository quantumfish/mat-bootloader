"""Limited encoder for 24-bit Discovery01 + INFO + full-polarity LED.

Reuses the preserved encoder/independent binary decoder, but not its source
preprocessor. No GNU tools or device access are implied. Before emission all
seven frozen genuine GNU SW248 images are reproduced byte-for-byte.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
spec = importlib.util.spec_from_file_location('preserved_info_encoder',
    ROOT / 'experiments/info256_combined/assemble_local.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)
BOOT, META, RATES = base.BOOT, base.META, base.RATES
SOURCE = HERE / 'bus256_info_led.S'
FROZEN, FROZEN_SHA = base.FROZEN, base.FROZEN_SHA
sha, crc8, calibrate = base.sha, base.crc8, base.calibrate


def validate(led_port, led_bit, active_level):
    assert led_port in ('B', 'C', 'D')
    assert led_bit in (range(3, 8) if led_port == 'D' else range(6))
    assert active_level in (0, 1)


def parse_source(path, rate, identity=0x123456, led_port='D', led_bit=3, active_level=1, led_enabled=True):
    validate(led_port, led_bit, active_level)
    assert rate in RATES and 1 <= identity <= 0xFFFFFE
    text = re.sub(r'/\*.*?\*/', '', path.read_text(), flags=re.S)
    names = {**base.IO, **base.BITS, 'EEWE': 1, 'RAMEND': 0x45F,
             'START': BOOT, 'BAUD_RATE': rate, 'F_CPU': 7372800,
             'MAT_DEVICE_ID': identity,
             'MAT_DEVICE_CRC': crc8(identity.to_bytes(3, 'little')),
             'MAT_LED_PORT': base.IO['PORT' + led_port],
             'MAT_LED_DDR': base.IO['DDR' + led_port],
             'MAT_LED_BIT': led_bit, 'MAT_LED_ACTIVE_HIGH': active_level,
             'MAT_LED_ENABLED': int(led_enabled)}
    for name, value in re.findall(r'^#define\s+(\w+)\s+([^\n]+)$', text, re.M):
        if name in names:
            continue
        try:
            names[name] = base.expression(value.strip(), names)
        except (KeyError, ValueError, SyntaxError):
            pass
    assert names['MAT_SOFTWARE_RX_GATING'] == 1
    assert names['MAT_STACK_TOP'] == 0x8E
    assert names['MAT_BREAK_COUNTER'] == 0x188E and names['MAT_BREAK_DECREMENT'] == 2
    assert names['MAT_DISCOVERY_MODE'] == 1 and names['MAT_DISCOVERY_CRC_XOR'] == 0xF8
    assert names['MAT_ID_BITS'] == 24
    body = text.split('.section .init9', 1)[1].split('\n', 1)[1].split('.section .version', 1)[0]
    symbols, instructions, pc, conditions = {'urboot_version': META}, [], BOOT, []
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith('.'):
            continue
        if line.startswith('#if '):
            name = line[4:]
            assert name in ('MAT_SOFTWARE_RX_GATING', 'MAT_LED_ACTIVE_HIGH', 'MAT_LED_ENABLED'), line
            conditions.append([bool(names[name]), False])
            continue
        if line == '#else':
            assert conditions and not conditions[-1][1]
            conditions[-1] = [not conditions[-1][0], True]
            continue
        if line == '#endif':
            assert conditions
            conditions.pop()
            continue
        assert not line.startswith('#'), line
        if not all(value for value, _ in conditions):
            continue
        if line.endswith(':'):
            symbols[line[:-1]] = pc
            continue
        op, *tail = line.split(None, 1)
        args = [] if not tail else [x.strip() for x in tail[0].split(',')]
        instructions.append((pc, op, args))
        pc += 2
    assert not conditions
    names.update(symbols)
    return names, symbols, instructions, pc - BOOT


def assemble(path=SOURCE, rate=115200, identity=0x123456,
             led_port='D', led_bit=3, active_level=1, led_enabled=True):
    names, symbols, instructions, size = parse_source(path, rate, identity, led_port, led_bit, active_level, led_enabled)
    assert 0 < size <= 250, ('code plus six metadata bytes exceeds 256; no binary emitted', size + 6)
    binary = bytearray(b'\xff' * 256)
    binary[250:] = bytes.fromhex('04 00 08 95 00 40')
    code = {}
    for pc, op, args in instructions:
        word = base.encode(pc, op, args, names)
        binary[pc-BOOT:pc-BOOT+2] = word.to_bytes(2, 'little')
        decoded = base.decode(pc, word)
        assert decoded[0] == op, (pc, op, decoded)
        if decoded[2] is not None:
            assert decoded[2] == base.expression(args[0], names)
        else:
            assert base.encode(pc, decoded[0], decoded[1], {}) == word
        code[pc] = decoded
    assert max(code) + 2 == BOOT + size <= META
    return bytes(binary), symbols, code, size


def profile_name(led_port='D', led_bit=3, active_level=1, led_enabled=True):
    if not led_enabled:
        return 'led_none'
    return f'led_P{led_port}{led_bit}_' + ('high' if active_level else 'low')


def image_from_binary(folder, binary, symbols, size=250):
    """Decode raw words independently; do not assume reset entry clears r1.

    Historical SlowImage.load explicitly requires first instruction EOR r1,r1.
    This candidate-specific loader replaces only image validation, never the
    instruction executor. It verifies all control-flow targets and ID bytes.
    """
    if str(ROOT / 'tests') not in sys.path:
        sys.path.insert(0, str(ROOT / 'tests'))
    from discovery_model import DiscoveryImage
    assert len(binary) == 256 and binary[250:] == bytes.fromhex('04 00 08 95 00 40')
    assert 0 < size <= 250 and symbols['main'] == BOOT and symbols['urboot_version'] == META
    assert binary[size:250] == bytes([255]) * (250-size)
    code = {pc: base.decode(pc, int.from_bytes(binary[pc-BOOT:pc-BOOT+2], 'little'))
            for pc in range(BOOT, BOOT+size, 2)}
    assert code[BOOT][:2] == ('sbi', ['0x12', '0'])
    for pc, (op, args, target) in code.items():
        assert op not in ('sei', 'reti')
        if op in ('rjmp', 'rcall') or op.startswith('br'):
            assert target is not None and target & 0x1FFF in set(code) | {0}
        else:
            assert base.encode(pc, op, args, {}) == int.from_bytes(binary[pc-BOOT:pc-BOOT+2], 'little')
    addresses = tuple(symbols[label] for label in
                      ('select_id0', 'select_id1', 'select_id2', 'select_crc'))
    token = []
    for index, pc in enumerate(addresses):
        op, args, _ = code[pc]
        assert op == ('subi' if index == 0 else 'sbci')
        register = int(args[0][1:])
        word = int.from_bytes(binary[pc-BOOT:pc-BOOT+2], 'little')
        assert word & 0xF0F0 == (0x5000 if index == 0 else 0x4000) | ((register-16) << 4)
        immediate = (word & 15) | ((word >> 4) & 240)
        assert int(args[1], 0) == immediate
        token.append(immediate)
    assert crc8(bytes(token[:3])) == token[3]
    assert symbols['getselect_tail'] == symbols['getaddrlength']+2
    return DiscoveryImage(Path(folder), bytes(binary), {BOOT+i: b for i, b in enumerate(binary)},
                          code, dict(symbols), {pc: 2 for pc in code}, None, bytes(token), addresses)


def load(rate=115200, led_port='D', led_bit=3, active_level=1, folder=None, led_enabled=True):
    folder = Path(folder) if folder is not None else HERE/'build_local'/profile_name(led_port, led_bit, active_level, led_enabled)/f'baud_{rate}'
    record = json.loads((folder/'build.json').read_text())
    binary = (folder/'program.bin').read_bytes()
    assert record['source_sha256'] == sha(SOURCE)
    assert record['binary_sha256'] == hashlib.sha256(binary).hexdigest()
    symbols = json.loads((folder/'symbol_addresses.json').read_text())
    return image_from_binary(folder, binary, symbols, record['code_bytes'])


def emit(rate, identity=0x123456, led_port='D', led_bit=3, active_level=1, calibration=None, led_enabled=True):
    binary, symbols, code, size = assemble(SOURCE, rate, identity, led_port, led_bit, active_level, led_enabled)
    out = HERE/'build_local'/profile_name(led_port, led_bit, active_level, led_enabled)/f'baud_{rate}'
    out.mkdir(parents=True, exist_ok=True)
    (out/'program.bin').write_bytes(binary)
    (out/'program.hex').write_text('\n'.join(base.hex_record(BOOT+i, binary[i:i+16]) for i in range(0,256,16))+'\n:00000001FF\n')
    labels = {}
    for name, address in symbols.items():
        labels.setdefault(address, []).append(name)
    lines = ['LOCAL LIMITED BINARY DECODER, NOT GNU OBJDUMP; see build.json', '']
    for pc, (op, args, target) in code.items():
        for label in labels.get(pc, []):
            lines.append(f'{pc:08x} <{label}>:')
        suffix = '' if target is None else f' ; 0x{target:x}'
        lines.append(f'    {pc:x}:\t{binary[pc-BOOT:pc-BOOT+2].hex(" ")}      \t{op}\t{", ".join(args)}{suffix}')
    (out/'disassembly.txt').write_text('\n'.join(lines)+'\n')
    (out/'symbols.txt').write_text('\n'.join(f'{address:08x} T {name}' for name,address in sorted(symbols.items(), key=lambda x:(x[1],x[0])))+'\n')
    (out/'symbol_addresses.json').write_text(json.dumps(symbols, indent=2)+'\n')
    (out/'sections.txt').write_text(f'.text {size} {BOOT}\n.version 6 {META}\n')
    report = {'profile': 'EXPERIMENT_DISCOVERY01_24BIT_HARD_GUARD_INFO_LED_EEWE_NOT_RELEASE',
              'generation': 'local_limited_AVR_encoder_and_binary_decoder_NOT_GNU',
              'gnu_toolchain_assembled': False, 'hardware_access': False, 'hardware_qualified': False,
              'source_sha256': sha(SOURCE), 'encoder_sha256': sha(Path(__file__)),
              'base_encoder_sha256': sha(Path(base.__file__)), 'calibration': calibration,
              'code_bytes': size, 'metadata_bytes': 6, 'occupied_bytes': size+6, 'free_bytes': 250-size,
              'baud': rate, 'identity': f'{identity:06X}', 'identity_bits':24, 'binary_sha256': hashlib.sha256(binary).hexdigest(),
              'led_port': led_port, 'led_bit': led_bit, 'active_level': active_level, 'led_enabled': led_enabled,
              'eeprom_entry': 'firmware polls EEWE=0 AND RX high before any SPMCR/EEAR/EERE',
              'new_internal_ABI': ['consumed mailbox high04', 'MCUCSR retains prior BORF',
                                   'r1 unspecified on direct application handoff'],
              'wire_profile': '24-bit IDs and thresholds; 5-byte frames modes00/01 presence01; hard guard; host bound CRC xor F8; NOT 32-bit compatible',
              'led_reset_contract': 'reset high-Z is off for direct resistor+LED or board-provided inactive bias'}
    (out/'build.json').write_text(json.dumps(report, indent=2)+'\n')
    loaded = load(folder=out)
    assert loaded.binary == binary and loaded.code == code and loaded.symbols == symbols
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rates', default=','.join(map(str, RATES)))
    parser.add_argument('--id', type=lambda value: int(value, 0), default=0x123456)
    parser.add_argument('--led-port', choices=('B', 'C', 'D'), default='D')
    parser.add_argument('--led-bit', type=int, default=3)
    parser.add_argument('--polarity', choices=('high', 'low', 'both'), default='both')
    parser.add_argument('--no-led', action='store_true')
    parser.add_argument('--size-only', action='store_true', help='Count code including over-budget experiments; emit no image')
    args = parser.parse_args()
    calibration = calibrate()
    levels = (1,) if args.no_led else ((0, 1) if args.polarity == 'both' else (int(args.polarity == 'high'),))
    for level in levels:
        for rate in tuple(map(int, args.rates.split(','))):
            if args.size_only:
                size = parse_source(SOURCE, rate, args.id, args.led_port, args.led_bit, level, not args.no_led)[3]
                print(json.dumps({'baud': rate, 'active_level': level, 'led_enabled': not args.no_led,
                                  'code_bytes': size, 'metadata_bytes': 6, 'occupied_bytes': size+6,
                                  'fits': size <= 250}), flush=True)
                continue
            row = emit(rate, args.id, args.led_port, args.led_bit, level, calibration, not args.no_led)
            print(json.dumps({key: row[key] for key in ('baud', 'active_level', 'occupied_bytes', 'binary_sha256')}), flush=True)
