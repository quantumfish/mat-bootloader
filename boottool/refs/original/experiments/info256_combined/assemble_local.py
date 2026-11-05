"""Limited AVR encoder/decoder for the isolated INFO+LED research profile.

NOT GNU avr-as/avr-gcc, NOT an ELF/linker replacement, NOT hardware proof.
All 121 instructions of all seven preserved GNU SW248 binaries must be
reproduced exactly before a candidate is emitted. The binary is independently
decoded to the model instruction listing; it is not a source-only mock.
Only the explicitly supported, single-word AVR subset is accepted.
"""
import ast
import hashlib
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BOOT, META = 0x1F00, 0x1FFA
RATES = (9600, 19200, 38400, 57600, 115200, 230400, 460800)
FROZEN = ROOT / 'experiments/discovery_ultra_audit/rolling_rx248.S'
SOURCE = HERE / 'bus256_info_led.S'
FROZEN_SHA = '402d9d1ae8479f1f4a9167463827cf18d8e66273400002422470a88b9a385698'
IO = dict(PIND=0x10, DDRD=0x11, PORTD=0x12, DDRC=0x14, PORTC=0x15,
          DDRB=0x17, PORTB=0x18, UCSRA=0x0B, UCSRB=0x0A, UDR=0x0C,
          UBRRL=0x09, MCUCSR=0x34, SPH=0x3E, SPL=0x3D, WDTCR=0x21,
          SPMCR=0x37, EEARH=0x1F, EEARL=0x1E, EEDR=0x1D, EECR=0x1C)
BITS = dict(PD0=0, PD1=1, PD2=2, PD3=3, EXTRF=1, WDRF=3, PORF=0,
            TXEN=3, RXEN=4, RXC=7, FE=4, TXC=6, EERE=0)
IMM = {'ldi': 0xE000, 'cpi': 0x3000, 'subi': 0x5000,
       'sbci': 0x4000, 'andi': 0x7000}
RR = {'eor': 0x2400, 'mov': 0x2C00, 'and': 0x2000, 'cpse': 0x1000}
IOBIT = {'cbi': 0x9800, 'sbic': 0x9900, 'sbi': 0x9A00, 'sbis': 0x9B00}
BR = {'breq': 0xF001, 'brne': 0xF401, 'brcs': 0xF000, 'brcc': 0xF400}
FIXED = {'ret': 0x9508, 'spm': 0x95E8, 'wdr': 0x95A8}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def crc8(data):
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = ((value << 1) ^ (7 if value & 128 else 0)) & 255
    return value


def expression(text, names):
    text = re.sub(r'(?<=[0-9a-fA-F])(?:UL|U|L)\b', '', text)
    def visit(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, int):
            return node.value
        if isinstance(node, ast.Name):
            return names[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -visit(node.operand)
        if isinstance(node, ast.BinOp):
            a, b = visit(node.left), visit(node.right)
            operations = {ast.Add: lambda: a+b, ast.Sub: lambda: a-b,
                          ast.Mult: lambda: a*b, ast.Div: lambda: a//b,
                          ast.FloorDiv: lambda: a//b, ast.BitAnd: lambda: a&b,
                          ast.BitOr: lambda: a|b, ast.RShift: lambda: a>>b,
                          ast.LShift: lambda: a<<b}
            if type(node.op) in operations:
                return operations[type(node.op)]()
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and len(node.args) == 1:
            x = visit(node.args[0])
            if node.func.id == 'IO': return x
            if node.func.id == 'lo8': return x & 255
            if node.func.id == 'hi8': return (x >> 8) & 255
        raise ValueError(('unsupported constant expression', text, ast.dump(node)))
    return visit(ast.parse(text, mode='eval').body)


def parse_source(path, rate, identity=0x6A123456):
    text = re.sub(r'/\*.*?\*/', '', path.read_text(), flags=re.S)
    names = {**IO, **BITS, 'RAMEND': 0x45F, 'START': BOOT,
             'BAUD_RATE': rate, 'F_CPU': 7372800, 'MAT_DEVICE_ID': identity,
             'MAT_DEVICE_CRC': crc8(identity.to_bytes(4, 'little'))}
    for name, value in re.findall(r'^#define\s+(\w+)\s+([^\n]+)$', text, re.M):
        if name in names: continue
        try: names[name] = expression(value.strip(), names)
        except (KeyError, ValueError, SyntaxError): pass
    assert names.get('MAT_SOFTWARE_RX_GATING') == 1
    body = text.split('.section .init9', 1)[1].split('\n', 1)[1].split('.section .version', 1)[0]
    symbols, instructions, pc = {'urboot_version': META}, [], BOOT
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith('.'): continue
        if line.startswith('#'):
            assert line in ('#if MAT_SOFTWARE_RX_GATING', '#endif'), line
            continue
        if line.endswith(':'):
            symbols[line[:-1]] = pc
            continue
        op, *tail = line.split(None, 1)
        args = [] if not tail else [x.strip() for x in tail[0].split(',')]
        instructions.append((pc, op, args))
        pc += 2
    names.update(symbols)
    return names, symbols, instructions, pc - BOOT


def reg(text):
    assert re.fullmatch(r'r(?:[0-9]|[12][0-9]|3[01])', text), text
    return int(text[1:])


def encode(pc, op, args, names):
    val = lambda x: expression(x, names)
    if op in FIXED:
        assert not args
        return FIXED[op]
    if op in IMM:
        d, k = reg(args[0]), val(args[1]) & 255
        assert 16 <= d <= 31
        return IMM[op] | ((k & 240) << 4) | ((d-16) << 4) | (k & 15)
    if op in RR:
        d, r = map(reg, args)
        return RR[op] | (d << 4) | (r & 15) | ((r & 16) << 5)
    if op == 'movw':
        d, r = map(reg, args)
        assert not (d & 1 or r & 1)
        return 0x0100 | ((d//2) << 4) | r//2
    if op == 'in':
        d, a = reg(args[0]), val(args[1])
        assert 0 <= a < 64
        return 0xB000 | (d << 4) | (a & 15) | ((a & 48) << 5)
    if op == 'out':
        a, r = val(args[0]), reg(args[1])
        assert 0 <= a < 64
        return 0xB800 | (r << 4) | (a & 15) | ((a & 48) << 5)
    if op in IOBIT:
        a, b = map(val, args)
        assert 0 <= a < 32 and 0 <= b < 8
        return IOBIT[op] | (a << 3) | b
    if op in ('sbrc', 'sbrs'):
        r, b = reg(args[0]), val(args[1])
        assert 0 <= b < 8
        return (0xFC00 if op == 'sbrc' else 0xFE00) | (r << 4) | b
    if op in ('adiw', 'sbiw'):
        d, k = reg(args[0]), val(args[1])
        assert d in (24, 26, 28, 30) and 0 <= k < 64
        return (0x9600 if op == 'adiw' else 0x9700) | (((d-24)//2) << 4) | (k & 15) | ((k & 48) << 2)
    if op == 'lsr': return 0x9406 | (reg(args[0]) << 4)
    if op == 'ld':
        assert args[1] in ('Z', 'Z+')
        return (0x8000 if args[1] == 'Z' else 0x9001) | (reg(args[0]) << 4)
    if op == 'st':
        assert args[0] == 'Z'
        return 0x8200 | (reg(args[1]) << 4)
    if op == 'lpm':
        assert args[1] == 'Z+'
        return 0x9005 | (reg(args[0]) << 4)
    if op in ('rjmp', 'rcall') or op in BR:
        target = val(args[0])
        assert not (target - pc - 2) & 1
        delta = (target - pc - 2)//2
        if op in BR:
            assert -64 <= delta < 64, (hex(pc), op, args, delta)
            return BR[op] | ((delta & 127) << 3)
        assert -2048 <= delta < 2048
        return (0xC000 if op == 'rjmp' else 0xD000) | (delta & 4095)
    raise ValueError(('unsupported instruction', op, args))


def decode(pc, word):
    """Decode bytes, without source labels or operands, for the model."""
    for op, fixed in FIXED.items():
        if word == fixed: return op, [], None
    for op, base in IMM.items():
        if word & 0xF000 == base:
            return op, ['r'+str(16+((word >> 4)&15)), hex((word&15)|((word>>4)&240))], None
    for op, base in RR.items():
        if word & 0xFC00 == base:
            return op, ['r'+str((word>>4)&31), 'r'+str((word&15)|((word>>5)&16))], None
    if word & 0xFF00 == 0x0100:
        return 'movw', ['r'+str(((word>>4)&15)*2), 'r'+str((word&15)*2)], None
    if word & 0xF800 in (0xB000, 0xB800):
        r, a = 'r'+str((word>>4)&31), hex((word&15)|((word>>5)&48))
        return ('in', [r, a], None) if word & 0xF800 == 0xB000 else ('out', [a, r], None)
    for op, base in IOBIT.items():
        if word & 0xFF00 == base: return op, [hex((word>>3)&31), str(word&7)], None
    if word & 0xFE08 in (0xFC00, 0xFE00):
        return ('sbrc' if word & 0xFE08 == 0xFC00 else 'sbrs'), ['r'+str((word>>4)&31), str(word&7)], None
    if word & 0xFF00 in (0x9600, 0x9700):
        return ('adiw' if word & 0xFF00 == 0x9600 else 'sbiw'), ['r'+str(24+2*((word>>4)&3)), str((word&15)|((word>>2)&48))], None
    if word & 0xFE0F == 0x9406: return 'lsr', ['r'+str((word>>4)&31)], None
    if word & 0xFE0F in (0x8000, 0x9001, 0x9005):
        base = word & 0xFE0F
        return ('lpm' if base == 0x9005 else 'ld'), ['r'+str((word>>4)&31), 'Z' if base == 0x8000 else 'Z+'], None
    if word & 0xFE0F == 0x8200: return 'st', ['Z', 'r'+str((word>>4)&31)], None
    if word & 0xF000 in (0xC000, 0xD000):
        delta = word & 4095
        if delta & 2048: delta -= 4096
        return ('rjmp' if word & 0xF000 == 0xC000 else 'rcall'), [f'.{2*delta:+d}'], pc+2+2*delta
    for op, base in BR.items():
        if word & 0xFC07 == base:
            delta = (word >> 3) & 127
            if delta & 64: delta -= 128
            return op, [f'.{2*delta:+d}'], pc+2+2*delta
    raise ValueError(('unsupported binary word', hex(pc), hex(word)))


def assemble(path, rate, identity=0x6A123456):
    names, symbols, source, size = parse_source(path, rate, identity)
    assert size <= 250, ('metadata overlap', size)
    binary = bytearray(b'\xff' * 256)
    binary[250:] = bytes.fromhex('04 00 08 95 00 40')
    code = {}
    for pc, op, args in source:
        word = encode(pc, op, args, names)
        binary[pc-BOOT:pc-BOOT+2] = word.to_bytes(2, 'little')
        decoded = decode(pc, word)
        assert decoded[0] == op, (pc, op, decoded)
        if decoded[2] is not None:
            assert decoded[2] == expression(args[0], names)
        else:
            # Re-encoding decoded operands must reproduce the raw word.
            assert encode(pc, decoded[0], decoded[1], {}) == word
        code[pc] = decoded
    return bytes(binary), symbols, code, size


def calibrate():
    assert sha(FROZEN) == FROZEN_SHA
    rows = []
    for rate in RATES:
        binary, symbols, code, size = assemble(FROZEN, rate)
        folder = FROZEN.parent / 'build' / f'baud_{rate}'
        actual = (folder / 'program.bin').read_bytes()
        assert size == 242 and binary == actual, ('frozen GNU mismatch', rate)
        rows.append({'baud': rate, 'instructions': len(code),
                     'binary_sha256': hashlib.sha256(binary).hexdigest()})
    return rows


def hex_record(address, payload, kind=0):
    raw = bytes([len(payload), address>>8, address&255, kind]) + payload
    return ':' + (raw+bytes([-sum(raw)&255])).hex().upper()


def emit(rate, identity=0x6A123456, calibration=None):
    binary, symbols, code, size = assemble(SOURCE, rate, identity)
    assert size == 250 and len(code) == 125
    assert symbols['urboot_version'] == META and max(code)+2 == META
    out = HERE/'build_local'/f'baud_{rate}'
    out.mkdir(parents=True, exist_ok=True)
    (out/'program.bin').write_bytes(binary)
    (out/'program.hex').write_text('\n'.join(hex_record(BOOT+i, binary[i:i+16]) for i in range(0,256,16))+'\n:00000001FF\n')
    labels = {}
    for name, address in symbols.items(): labels.setdefault(address, []).append(name)
    lines = ['LOCAL LIMITED BINARY DECODER, NOT GNU OBJDUMP; see build.json', '']
    for pc, (op, args, target) in code.items():
        for label in labels.get(pc, []): lines.append(f'{pc:08x} <{label}>:')
        raw = binary[pc-BOOT:pc-BOOT+2]
        suffix = '' if target is None else f' ; 0x{target:x}'
        lines.append(f'    {pc:x}:\t{raw.hex(" ")}      \t{op}\t{", ".join(args)}{suffix}')
    (out/'disassembly.txt').write_text('\n'.join(lines)+'\n')
    (out/'symbols.txt').write_text('\n'.join(f'{address:08x} T {name}' for name,address in sorted(symbols.items(),key=lambda x:(x[1],x[0])))+'\n')
    (out/'sections.txt').write_text(f'.text {size} {BOOT}\n.version 6 {META}\n')
    report = {'profile':'EXPERIMENT_DISC2_INFO_LED_PD3_256_NOT_RELEASE',
              'generation':'local_limited_AVR_encoder_and_binary_decoder_NOT_GNU',
              'gnu_toolchain_assembled':False, 'local_source_to_binary_verified':True,
              'hardware_access':False, 'hardware_qualified':False,
              'source_sha256':sha(SOURCE), 'encoder_sha256':sha(Path(__file__)),
              'frozen_source_sha256':FROZEN_SHA, 'calibration':calibration,
              'code_bytes':size, 'metadata_bytes':6, 'occupied_bytes':size+6,
              'free_bytes':250-size, 'boot_section_bytes':256, 'baud':rate,
              'identity':f'{identity:08X}', 'binary_sha256':hashlib.sha256(binary).hexdigest(),
              'discovery_mode':0x8E, 'discovery_crc_xor':0xF8,
              'info_address':0x4000, 'eeprom_cell':0,
              'stack_top':0x8E, 'minimum_sp':0x88,
              'led':'PD3 sink/high-Z, host-driven visible pattern',
              'contract_changes':['DISC2 replaces Discovery01',
                                  'selected00/01 generic ACK aliases',
                                  'range CRC is host-domain-separated, not checked',
                                  'virtual READ4000 length1 returns EEPROM snapshot',
                                  'fixed ATmega8/L reserved WDT bit and low SRAM stack'],
              'entry_precondition':'EEWE=0 before accepted entry, including first SPM'}
    (out/'build.json').write_text(json.dumps(report,indent=2)+'\n')
    return report


if __name__ == '__main__':
    calibration = calibrate()
    for rate in (tuple(map(int,sys.argv[1:])) or RATES):
        assert rate in RATES
        result = emit(rate, calibration=calibration)
        print(json.dumps({k:result[k] for k in ('baud','code_bytes','occupied_bytes','binary_sha256','gnu_toolchain_assembled')}),flush=True)
