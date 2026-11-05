"""Historical strict instruction executor, retained for model provenance.

The addressed loader imports the StrictMCU executor through model_bus.py.
Run test_bus_model.py to qualify the new SELECT/repeated-BREAK firmware.
The historical run_tests function below documents the previous single-node
test suite; it is NOT the addressed-loader verification entry point.

Usage: python3 test_strict.py --build-dir build/candidate [--quick]
       python3 test_strict.py --build-dir build/record218 --mailbox-key 0xffd3

The build directory supplies program.bin (256-byte span, FF-filled holes),
program.hex and disassembly.txt produced by avr-objdump -d. The earlier
urboot_break256.hex/.lst filenames are also accepted for the toolchain baseline.
Instruction bytes are checked against the actual HEX/BIN; decoding is delegated
to avr-objdump, NOT to relocate_reference.py. Execution is still a limited
software model, not a substitute for an independent emulator or real hardware.

The strict subclass adds SRAM-backed return addresses, true SP updates,
32-bit-instruction-aware skips, the new addressing modes, and AVR flag semantics.
SPMCR models auto-cleared command bits plus the separate RWWSB status bit.
EEPROM overlap, lock bits, oscillator tolerance, FE/DOR/PE, analogue signals,
power loss, and silicon errata are NOT qualified by these checks.
"""

import argparse
from collections import deque
import hashlib
import importlib.util
import json
from pathlib import Path
import re
from time import perf_counter

ROOT = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location('strict_base_model', ROOT / 'model_base.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

BOOT = 0x1f00
RAMEND = 0x45f
DEFAULT_MAILBOX_KEY = 0x5aa5


def read_image(folder):
    def locate(names):
        return next((folder / name for name in names if (folder / name).is_file()), None)

    listing_path = locate(('disassembly.txt', 'urboot_break256.lst'))
    hex_path = locate(('program.hex', 'urboot_break256.hex'))
    binary_path = locate(('program.bin', 'urboot_break256.bin'))
    assert listing_path and (binary_path or hex_path), 'Missing compiler image/disassembly'
    flash = base.load_hex(hex_path) if hex_path else {}
    if binary_path:
        binary = binary_path.read_bytes()
        assert len(binary) == 256, 'Expected full 256-byte address span including FF holes'
        if flash:
            assert all(BOOT <= a < 0x2000 and binary[a - BOOT] == value for a, value in flash.items())
            assert all(binary[a - BOOT] == 0xff for a in range(BOOT, 0x2000) if a not in flash)
    else:
        assert min(flash) == BOOT and max(flash) == 0x1fff
        binary = bytes(flash.get(a, 0xff) for a in range(BOOT, 0x2000))
    flash = {BOOT + i: b for i, b in enumerate(binary)}
    assert binary[-6:] == bytes.fromhex('040008950040'), 'urboot metadata changed'

    code, symbols, widths = {}, {}, {}
    for line in listing_path.read_text().splitlines():
        label = re.match(r'^([0-9a-fA-F]+) <([^>]+)>:', line)
        if label:
            symbols[label[2]] = int(label[1], 16)
        match = re.match(r'^\s*([0-9a-fA-F]+):\s*((?:[0-9a-fA-F]{2}\s+)+)\s*([a-z][a-z0-9]*)\s*(.*)', line)
        if not match:
            continue
        address = int(match[1], 16)
        raw = bytes.fromhex(match[2])
        if not BOOT <= address < 0x1ffa:
            continue
        assert len(raw) in (2, 4)
        assert raw == binary[address - BOOT: address - BOOT + len(raw)], (address, raw)
        tail = match[4]
        target = re.search(r';\s*0x([0-9a-fA-F]+)', tail)
        operands = tail.split(';')[0].strip()
        assert address not in code
        code[address] = (match[3], [x.strip() for x in operands.split(',')] if operands else [],
                         int(target[1], 16) if target else None)
        widths[address] = len(raw)
    assert code[BOOT][:2] == ('eor', ['r1', 'r1'])
    assert sum(widths.values()) <= 250
    for needed in ('main', 'command_loop', 'getch', 'getaddrlength', 'putch', 'writebufferX', 'break_wait_release'):
        assert needed in symbols, f'Missing audit label {needed}'
    assert not any(op in ('sei', 'reti') for op, _, _ in code.values())
    for address, (opcode, _, target) in code.items():
        if opcode in ('rjmp', 'rcall') or opcode.startswith('br'):
            assert target is not None and (target & 0x1fff) in (set(code) | {0}), (address, target)
        if opcode == 'spm':
            assert address >= BOOT
    return binary, flash, code, symbols, widths, listing_path


class StrictMCU(base.MCU):
    def __init__(self, instructions, flash, flags=2, seed=None, uart_phase=0, lows=(), widths=None):
        self.low_intervals = tuple(lows)
        self.widths = widths or {a: (4 if op in ('lds', 'sts') else 2) for a, (op, _, _) in instructions.items()}
        super().__init__(instructions, flash, flags, seed, uart_phase)
        # These are hardware reset states, not invented executed OUTs.
        self.trace.extend((0, a, 0) for a in (0x18, 0x15, 0x12))
        self.i = self.t = False
        self.stack_writes = []
        self.explicit_ram_writes = []
        self.minimum_sp = RAMEND

    def get_sp(self):
        return self.io[0x3d] | self.io[0x3e] << 8

    def set_sp(self, value):
        self.io[0x3d], self.io[0x3e] = value & 255, (value >> 8) & 255
        self.minimum_sp = min(self.minimum_sp, value)

    def push_byte(self, value):
        sp = self.get_sp()
        assert 0x60 <= sp <= RAMEND, f'Invalid stack push {sp:#x}'
        self.ram[sp] = value & 255
        self.stack_writes.append((self.pc, sp, value & 255))
        self.set_sp(sp - 1)

    def pop_byte(self):
        sp = self.get_sp() + 1
        assert 0x60 <= sp <= RAMEND, f'Invalid stack pop {sp:#x}'
        self.set_sp(sp)
        return self.ram[sp]

    def direct_call(self, address):
        # Real caller return address zero. Keep abstract stack only as a
        # cross-check against the SRAM implementation, never as its authority.
        self.set_sp(RAMEND)
        self.push_byte(0)
        self.push_byte(0)
        self.stack = [0]
        self.pc = address

    def sreg(self):
        return sum(int(getattr(self, name)) << bit for bit, name in enumerate(('c', 'z', 'n', 'v', 's', 'h', 't', 'i')))

    def set_sreg(self, value):
        for bit, name in enumerate(('c', 'z', 'n', 'v', 's', 'h', 't', 'i')):
            setattr(self, name, bool(value & (1 << bit)))

    def read_io(self, address):
        if address == 0x10:
            return 0 if any(a <= self.cycles < b for a, b in self.low_intervals) else 1
        if address == 0x3f:
            return self.sreg()
        if address == 0x37:
            # PGERS, PGWRT, RWWSRE, BLBSET and SPMEN auto-clear when done;
            # RWWSB is separate read-only status and can remain set afterwards.
            if self.cycles >= self.spm_end:
                self.io[address] &= 0x80
            return (self.io[address] & 0x9f) | (0x40 if self.rww_blocked else 0)
        return super().read_io(address)

    def write_io(self, address, value):
        if address == 0x3f:
            self.set_sreg(value)
        super().write_io(address, value)

    def read_data(self, address):
        assert 0 <= address <= RAMEND
        if address < 0x20:
            return self.r[address]
        if address < 0x60:
            return self.read_io(address - 0x20)
        return self.ram[address]

    def write_data(self, address, value):
        assert 0 <= address <= RAMEND
        if address < 0x20:
            self.r[address] = value
        elif address < 0x60:
            self.write_io(address - 0x20, value)
        else:
            self.ram[address] = value
            self.explicit_ram_writes.append((self.pc, address, value))

    def pointer(self, pair):
        low = {'X': 26, 'Y': 28, 'Z': 30}[pair]
        return self.r[low] | self.r[low + 1] << 8

    def set_pointer(self, pair, value):
        low = {'X': 26, 'Y': 28, 'Z': 30}[pair]
        self.r[low], self.r[low + 1] = value & 255, (value >> 8) & 255

    def indirect(self, operand):
        pair = next(c for c in operand if c in 'XYZ')
        pointer = self.pointer(pair)
        if operand.startswith('-'):
            pointer = (pointer - 1) & 65535
            self.set_pointer(pair, pointer)
        displacement = re.search(r'\+(\d+)$', operand)
        address = pointer + (int(displacement[1]) if displacement else 0)
        if operand.endswith('+'):
            self.set_pointer(pair, pointer + 1)
        return address

    def step(self):
        address = self.pc
        opcode, args, target = self.instructions[address]
        width = self.widths[address]
        duration = 1
        handled = True
        self.pc = (address + width) & 0x1fff
        if opcode in ('sbis', 'sbic', 'sbrs', 'sbrc', 'cpse'):
            if opcode == 'cpse':
                skip = self.value(args[0]) == self.value(args[1])
            else:
                value = self.read_io(self.value(args[0])) if opcode.startswith('sbi') else self.value(args[0])
                bit = bool(value & (1 << self.value(args[1])))
                skip = bit if opcode in ('sbis', 'sbrs') else not bit
            if skip:
                skipped = self.widths[self.pc]
                self.pc = (self.pc + skipped) & 0x1fff
                duration = 1 + skipped // 2
        elif opcode == 'rcall':
            next_pc = self.pc
            word_pc = next_pc >> 1
            self.push_byte(word_pc & 255)
            self.push_byte(word_pc >> 8)
            self.stack.append(next_pc)
            self.max_stack_depth = max(self.max_stack_depth, len(self.stack))
            self.pc = target & 0x1fff
            duration = 3
        elif opcode == 'ret':
            word_pc = self.pop_byte() << 8 | self.pop_byte()
            self.pc = (word_pc << 1) & 0x1fff
            assert self.stack and self.pc == self.stack.pop(), 'Physical/abstract return address mismatch'
            duration = 4
        elif opcode in ('push', 'pop'):
            if opcode == 'push':
                self.push_byte(self.value(args[0]))
            else:
                self.r[int(args[0][1:])] = self.pop_byte()
            duration = 2
        elif opcode in ('lds', 'sts'):
            if opcode == 'lds':
                self.r[int(args[0][1:])] = self.read_data(int(args[1], 0))
            else:
                self.write_data(int(args[0], 0), self.value(args[1]))
            duration = 2
        elif opcode in ('ld', 'ldd', 'st', 'std'):
            if opcode in ('ld', 'ldd'):
                self.r[int(args[0][1:])] = self.read_data(self.indirect(args[1]))
            else:
                self.write_data(self.indirect(args[0]), self.value(args[1]))
            duration = 2
        elif opcode == 'movw':
            dest, src = int(args[0][1:]), int(args[1][1:])
            self.r[dest:dest + 2] = self.r[src:src + 2]
        elif opcode == 'adiw':
            dest, increment = int(args[0][1:]), self.value(args[1])
            assert dest in (24, 26, 28, 30) and 0 <= increment <= 63
            old = self.r[dest] | self.r[dest + 1] << 8
            result = old + increment
            value = result & 65535
            self.r[dest], self.r[dest + 1] = value & 255, value >> 8
            self.z, self.n, self.c = value == 0, bool(value & 0x8000), result > 0xffff
            self.v = not bool(old & 0x8000) and self.n
            self.s = self.n != self.v
            duration = 2
        elif opcode == 'dec':
            dest = int(args[0][1:]); old = self.r[dest]
            self.r[dest] = value = (old - 1) & 255
            self.z, self.n, self.v = value == 0, bool(value & 128), old == 0x80
            self.s = self.n != self.v
        elif opcode in ('ori', 'or', 'and'):
            dest = int(args[0][1:]); value = self.value(args[1])
            self.r[dest] = self.r[dest] & value if opcode == 'and' else self.r[dest] | value
            self.logic_flags(self.r[dest])
        elif opcode in ('sbci', 'sbc'):
            dest = int(args[0][1:]); a, b, carry, old_z = self.r[dest], self.value(args[1]), int(self.c), self.z
            self.r[dest] = value = (a - b - carry) & 255
            self.c = a < b + carry
            self.h = (a & 15) < (b & 15) + carry
            self.n, self.v = bool(value & 128), bool(((a ^ b) & (a ^ value)) & 128)
            self.s, self.z = self.n != self.v, old_z and value == 0
        elif opcode == 'lsr':
            dest = int(args[0][1:]); old = self.r[dest]
            self.r[dest] = value = old >> 1
            self.c, self.n, self.z = bool(old & 1), False, value == 0
            self.v = self.s = self.c
        elif opcode in ('breq', 'brsh', 'brlo', 'brmi', 'brpl', 'brts', 'brtc'):
            take = {'breq': self.z, 'brsh': not self.c, 'brlo': self.c, 'brmi': self.n,
                    'brpl': not self.n, 'brts': self.t, 'brtc': not self.t}[opcode]
            if take:
                self.pc, duration = target & 0x1fff, 2
        elif opcode in ('bst', 'bld'):
            dest, bit = int(args[0][1:]), self.value(args[1])
            if opcode == 'bst':
                self.t = bool(self.r[dest] & (1 << bit))
            else:
                self.r[dest] = (self.r[dest] & ~(1 << bit)) | (int(self.t) << bit)
        elif opcode == 'cli':
            self.i = False
        elif opcode == 'nop':
            pass
        else:
            handled = False
        if handled:
            self.advance(duration)
        else:
            self.pc = address
            super().step()


def run_tests(folder, quick=False, mailbox_key=DEFAULT_MAILBOX_KEY):
    assert 0 <= mailbox_key <= 65535, 'Mailbox key must be a 16-bit unsigned integer'
    key = mailbox_key.to_bytes(2, 'little')
    invalid_key = (mailbox_key ^ 0xffff).to_bytes(2, 'little')
    started = perf_counter()
    binary, flash, code, sym, widths, listing_path = read_image(folder)
    checks = []
    def new(flags=2, **kwargs):
        return StrictMCU(code, flash, flags=flags, widths=widths, **kwargs)
    def boot(flags=2, token=None, **kwargs):
        m = new(flags, **kwargs)
        m.ram[RAMEND - 1: RAMEND + 1] = invalid_key if token is None else token
        m.run_until(lambda: m.pc in (0, sym['command_loop']))
        return m
    def ready(**kwargs):
        m = boot(**kwargs)
        assert m.pc == sym['command_loop']
        m.run_until(lambda: m.pc == sym['getch'])
        return m
    def exchange(m, data, count):
        before = len(m.tx)
        m.feed(bytes(data))
        m.run_until(lambda: len(m.tx) == before + count and m.pc == sym['getch'])
        assert m.r[1] == 0 and m.r[2] == 2
        assert not m.io[0x12] & 4 and m.io[0x0a] & 0x10
        assert m.rx_overruns == 0 and m.get_sp() == RAMEND - 2
        return m.tx[before:]
    def expire(m):
        last = m.last_wdr
        for _ in range(1000):
            m.step()
        assert m.last_wdr == last, 'Unexpected watchdog service in stalled state'
        try:
            m.advance(m.wd_period - (m.cycles - m.last_wdr))
        except base.WatchdogReset:
            pass
        else:
            raise AssertionError('Watchdog did not expire')

    for seed in range(4 if quick else 32):
        for flags in range(16):
            m = boot(flags, seed=seed)
            assert (m.pc != 0) == bool(flags & 2)
            assert m.r[2] == flags and m.r[1] == 0 and m.io[0x34] == 0
            assert not m.i and m.get_sp() == RAMEND and not m.stack_writes
            assert [m.io[i] for i in (0x18, 0x15, 0x12, 0x17, 0x14, 0x11)] == [0, 0, 1, 7, 14, 0xe6]
            assert m.io[0x21] == (14 if flags & 2 else 8)
    checks.append('All 16 reset flag combinations, randomized GPR/SRAM, r1/r2/SP/GPIO/WDT/interrupt state')

    tokens = tuple(sorted({0, 1, mailbox_key & 255, mailbox_key & 0xff00,
                           mailbox_key ^ 1, mailbox_key, mailbox_key ^ 0x100,
                           0xffff})) if quick else range(65536)
    accepted = []
    for token in tokens:
        m = boot(8, bytes((token & 255, token >> 8)))
        if m.pc:
            accepted.append(token)
        assert m.r[2] == 8 and m.r[1] == 0 and m.get_sp() == RAMEND
        assert not m.stack_writes, 'Mailbox read/invalidated after stack use'
        assert m.ram[RAMEND - 1: RAMEND + 1] == b'\x00\x00', 'Both mailbox bytes must be cleared'
        assert m.ram[RAMEND - 1: RAMEND + 1] != key, 'Mailbox not made one-shot'
    assert accepted == [mailbox_key]
    for flags in (0, 1, 4, 5):
        assert boot(flags, key).pc == 0
    checks.append(f'{len(tokens)} mailbox tokens: only {key.hex(" ").upper()} + WDRF accepted; both bytes cleared before any stack write')

    for phase in range(160):
        lows = tuple((n * 160 + phase, n * 160 + phase + 144) for n in range(-1, 8))
        assert boot(1, lows=lows).pc == 0, ('False BREAK on valid 8N1 zero-byte traffic', phase)
    decisions = []
    for release in range(700):
        decisions.append(boot(1, lows=((0, release),)).pc != 0)
    first_break = decisions.index(True)
    assert not any(decisions[:first_break]) and all(decisions[first_break:])
    for flags, token, expected in ((1, invalid_key, True), (2, invalid_key, True),
                                    (8, invalid_key, False), (8, key, True), (4, invalid_key, False)):
        m = boot(flags, token, lows=((0, 1400),))
        assert (m.pc != 0) == expected
        if expected:
            assert all(t >= 1400 for t, a, value in m.trace if a == 0x0a and value & 0x10)
    checks.append(f'160 phases of valid UART traffic; 700 low-duration cases, monotonic BREAK threshold at release cycle {first_break}; RX disabled until release')

    m = new(1, lows=((0, 100_000_000),))
    m.run_until(lambda: m.pc == sym['break_wait_release'])
    expire(m)
    reset = new(8, lows=((0, 100_000_000),))
    reset.ram[:] = m.ram
    reset.run_until(lambda: reset.pc in (0, sym['command_loop']))
    assert reset.pc == 0 and reset.io[0x21] == 8
    checks.append('Stuck LOW watchdog expiry followed by WDRF reset with preserved SRAM enters application')

    for flags in range(128):
        for label, payload in (('getch', b'\xa5'), ('getaddrlength', b'\x34\x12\x40')):
            m = new(); m.r[1] = 0; m.io[0x0a] = 0x18
            m.direct_call(sym[label]); m.set_sreg(flags); m.feed(payload)
            m.run_until(lambda: m.pc == 0)
            assert m.sreg() == flags, (label, flags, m.sreg())
            assert m.r[24] == payload[-1]
            if label == 'getaddrlength':
                assert m.pointer('Z') == 0x1234
    checks.append('All 128 interrupt-disabled SREG states preserved by getch/getaddrlength, including Carry dispatch dependency')

    for phase in range(16):
        for byte in ((0, 0x20, 0xa5, 255) if quick else range(256)):
            m = new(uart_phase=phase); m.direct_call(sym['putch'])
            m.r[24] = byte; m.io[0x0a] = 0x18; m.io[0x12] = 1
            preserved = {r: m.r[r] for r in (2, 26, 27, 28, 30, 31)}
            m.scheduled_rx = deque((n, byte ^ 255) for n in (16, 48, 96, 144))
            m.run_until(lambda: m.pc == 0)
            assert m.tx == [byte] and m.r[24] == byte and m.txc_clear_count == 1
            assert m.cycles >= m.tx_done and m.io[0x12] == 1 and m.io[0x0a] == 0x18
            assert m.discarded_rx == 4 and not m.rx and m.get_sp() == RAMEND
            assert all(m.r[r] == value for r, value in preserved.items())
    checks.append(f'{64 if quick else 4096} TXC/UDRE cases across all 16 baud phases; RX echo suppression; preserved pointer/length registers')

    addresses = (0, 1, 63, 64, 127, 128, 0x17ff, 0x1800, 0x1eff, 0x1f00, 0x1fff, 0x2000, 0xffff) if quick else range(65536)
    for address in addresses:
        m = new(); m.direct_call(sym['writebufferX']); m.r[1] = 0
        m.set_pointer('Z', address); m.set_pointer('X', 0x100)
        m.run_until(lambda: m.pc == 0 or bool(m.spm_events))
        if address >= BOOT:
            assert not m.spm_events and not m.spm_actions and m.r[1] == 0
        else:
            assert m.spm_events[0][1:] == (3, address & ~63)
    checks.append(f'{len(addresses)} write addresses: alignment within application, all boot/out-of-range requests rejected before SPM')

    m = ready()
    protected = bytes(m.flash[BOOT:])
    pages = (0, 0x40, 0x80, 0xc0, 0x17c0, 0x1800, 0x1ec0) if quick else range(0, BOOT, 64)
    for address in pages:
        payload = bytes(((address >> 6) * 31 + i * 53) & 255 for i in range(64))
        assert exchange(m, [2, address & 255, address >> 8, 64, *payload, 0x20], 2) == [0x20, 0x2e]
        assert bytes(m.flash[address:address + 64]) == payload
        assert bytes(m.flash[BOOT:]) == protected and not m.rww_blocked
        assert m.minimum_sp >= RAMEND - 6
    for address in (0, 0x17c0, 0x1800, 0x1ec0):
        for offset in ((1, 63) if quick else range(64)):
            payload = bytes(((i * 29 + offset * 73) ^ address) & 255 for i in range(64))
            at = address + offset
            assert exchange(m, [2, at & 255, at >> 8, 64, *payload, 0x20], 2) == [0x20, 0x2e]
            assert bytes(m.flash[address:address + 64]) == payload and not m.rww_blocked
            assert [p for _, cmd, p in m.spm_events[-35:] if cmd == 5] == [address]
    checks.append(f'{len(pages)} complete page writes plus unaligned boundary writes, SRAM-backed call stack, r1=0, RWW restored and boot bytes unchanged')

    m = ready()
    m.flash[:BOOT] = bytes((i * 17 + (i >> 8) * 31) & 255 for i in range(BOOT))
    lengths = (1, 2, 63, 64, 255, 256) if quick else range(1, 257)
    for length in lengths:
        assert exchange(m, [3, 0, 0, length & 255, 0x20], length + 2) == [0x20, *m.flash[:length], 0x2e]
    for address, length in ((0x17c0, 64), (0x1800, 64), (0x1ec0, 64), (0x1f00, 64),
                             (0x1ffa, 6), (0x1fff, 4), (0x2000, 1), (0xffff, 4)):
        expected = [m.flash[(address + i) & 8191] for i in range(length)]
        assert exchange(m, [3, address & 255, address >> 8, length, 0x20], length + 2) == [0x20, *expected, 0x2e]
    checks.append(f'{len(lengths)} read lengths including length-zero encoding; RWW/NRWW/metadata/end-of-Flash/address-wrap boundaries')

    for command in range(4, 256):
        m = ready()
        assert exchange(m, [command, 0x20], 2) == [0x20, 0x2e]
        assert not m.spm_events
    for command in (0, 1):
        m = ready(); m.feed(bytes((command, 0x20)))
        m.run_until(lambda: m.cycles > 1000)
        assert not m.tx and not m.spm_events
        expire(m)
    checks.append('All 256 command values: two valid data commands, 252 generic ACKs, two unsupported commands timeout')

    for eop in range(256):
        if eop == 0x20:
            continue
        m = ready(); m.feed(bytes([2, 0, 0, 64]) + bytes([eop]) * 65)
        m.run_until(lambda: not m.scheduled_rx and not m.rx)
        for _ in range(50):
            m.step()
        assert not m.spm_events and not m.tx
    for length in range(256):
        if length == 64:
            continue
        m = ready(); before = bytes(m.ram[0x60: RAMEND - 6])
        m.feed(bytes([2, 0, 0, length])); m.run_until(lambda: not m.scheduled_rx and not m.rx)
        for _ in range(50):
            m.step()
        assert not m.spm_events and not m.tx
        assert bytes(m.ram[0x60: RAMEND - 6]) == before
    checks.append('All 255 wrong EOPs and all 255 wrong write lengths rejected before Flash modification; wrong length before payload buffer write')

    packet = bytes([2, 0, 0, 64]) + bytes(range(64)) + b'\x20'
    for cut in range(len(packet)):
        m = ready()
        if cut:
            m.feed(packet[:cut])
            m.run_until(lambda: not m.scheduled_rx and not m.rx and m.pc == sym['getch'])
        assert not m.spm_events and not m.tx
        expire(m)
        reset = new(8); reset.ram[:] = m.ram
        reset.run_until(lambda: reset.pc in (0, sym['command_loop']))
        assert reset.pc == 0 and reset.r[1] == 0
    checks.append('All 69 truncated-write packet lengths timeout without SPM; WDT reset with preserved stack SRAM enters application')

    result = {
        'status': 'passed', 'quick': quick, 'code_bytes': sum(widths.values()), 'metadata_bytes': 6,
        'mailbox_key': f'0x{mailbox_key:04x}', 'mailbox_bytes': key.hex(' ').upper(),
        'boot_span_bytes': 256, 'sha256': hashlib.sha256(binary).hexdigest(),
        'listing': listing_path.name, 'checks': checks,
        'seconds': round(perf_counter() - started, 3),
        'limitations': 'Limited instruction/peripheral model, not silicon qualification. EEPROM overlap, lock bits, oscillator tolerance, FE/DOR/PE, analogue signals, power loss and silicon errata are not verified.',
    }
    (folder / ('strict_quick.json' if quick else 'strict_verification.json')).write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    raise SystemExit('Historical executor module: run tests/test_bus_model.py --build-dir BUILD instead.')
