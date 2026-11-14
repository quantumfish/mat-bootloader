# ATmega16 test-model derivative: 16-KB Flash/13-bit word PC, 128-byte pages,
# NRWW starts3800, watchdog disabled at reset. Original support/ files untouched.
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
spec = importlib.util.spec_from_file_location('strict_base_m16_model', ROOT / 'model_base.py')
base = importlib.util.module_from_spec(spec)
spec.loader.exec_module(base)

BOOT = 0x3f00
RAMEND = 0x45f
DEFAULT_MAILBOX_KEY = 0x5aa5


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
        self.pc = (address + width) & 0x3fff
        if opcode in ('sbis', 'sbic', 'sbrs', 'sbrc', 'cpse'):
            if opcode == 'cpse':
                skip = self.value(args[0]) == self.value(args[1])
            else:
                value = self.read_io(self.value(args[0])) if opcode.startswith('sbi') else self.value(args[0])
                bit = bool(value & (1 << self.value(args[1])))
                skip = bit if opcode in ('sbis', 'sbrs') else not bit
            if skip:
                skipped = self.widths[self.pc]
                self.pc = (self.pc + skipped) & 0x3fff
                duration = 1 + skipped // 2
        elif opcode == 'jmp':
            self.pc = target & 0x3fff
            duration = 3
        elif opcode == 'rcall':
            next_pc = self.pc
            word_pc = next_pc >> 1
            self.push_byte(word_pc & 255)
            self.push_byte(word_pc >> 8)
            self.stack.append(next_pc)
            self.max_stack_depth = max(self.max_stack_depth, len(self.stack))
            self.pc = target & 0x3fff
            duration = 3
        elif opcode == 'ret':
            word_pc = self.pop_byte() << 8 | self.pop_byte()
            self.pc = (word_pc << 1) & 0x3fff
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
                self.pc, duration = target & 0x3fff, 2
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

