from support_modern import geometry as g
"""Modern AVR bounded model derivative of the pinned ATmega16 executor.

Geometry (Flash, SRAM, page size, NRWW and EEPROM) comes from geometry.py.
Modern hardware reset initializes SP=RAMEND and WDTON enables the watchdog.
Peripheral addresses are translated by ../modern_model.py at executed accesses.
No real hardware, analog behavior, power-loss or silicon errata are qualified.
"""
from collections import deque
import argparse
import json
from pathlib import Path
import re
import random
import hashlib
import subprocess

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TOOLCHAIN = Path('avr-gcc')


F_CPU = 7372800

class WatchdogReset(Exception):
    """Nominal model watchdog elapsed; hardware would enter reset."""

def load_hex(path):
    memory = {}
    upper = 0
    for line in Path(path).read_text().splitlines():
        record = bytes.fromhex(line[1:])
        assert sum(record) & 255 == 0
        size, kind = record[0], record[3]
        address = int.from_bytes(record[1:3], 'big')
        payload = record[4:4+size]
        if kind == 0:
            for offset, byte in enumerate(payload):
                assert upper+address+offset not in memory
                memory[upper+address+offset] = byte
        elif kind == 4:
            upper = int.from_bytes(payload, 'big') << 16
        elif kind == 2:
            upper = int.from_bytes(payload, 'big') << 4
    return memory

class MCU:
    def __init__(self, instructions, flash, flags=2, seed=None, uart_phase=0):
        self.instructions = instructions
        self.flash = bytearray([255])*g.FLASH_BYTES
        for address, byte in flash.items(): self.flash[address] = byte
        # AVR hardware reset does NOT promise zero GPRs or SRAM.
        rng = random.Random(seed) if seed is not None else None
        self.r = [rng.randrange(1,256) if rng else (i*37+53)&255 for i in range(32)]
        self.io = [0]*64
        self.io[0x3d],self.io[0x3e]=g.RAMEND&255,g.RAMEND>>8
        self.ram = bytearray(rng.randrange(1,256) for _ in range(g.RAMEND+1)) if rng else bytearray([0xa5])*(g.RAMEND+1)
        self.pc = g.BOOT
        self.stack = []
        self.cycles = 0
        self.z = False
        self.c = False
        self.n = self.v = self.s = self.h = False
        self.txc = False      # Modern hardware UART reset TXC=0
        self.tx_done = None
        self.tx_complete_delivered = True
        self.udre = True
        self.udre_at = None
        self.uart_phase = uart_phase
        self.txc_clear_count = 0
        self.ubrrh = 0
        self.ucsrc = 0x86
        self.tx = []
        self.rx = deque()
        self.scheduled_rx = deque()
        self.trace = []
        self.spm_page = bytearray([255])*g.PAGE_BYTES
        self.spm_end = 0
        self.spm_actions = []
        self.spm_events = []
        self.spm_window = -1
        self.rww_blocked = False
        self.last_wdr = 0
        self.wd_period = int(F_CPU*.016)  # WDTON programmed: hardware reset watchdog
        self.wd_window = -1
        self.wd_reset = False
        self.io[0x34] = flags
        self.io[0x21] = 8   # WDTON fuse
        self.rx_overruns = 0
        self.discarded_rx = 0
        self.max_stack_depth = 0

    def value(self, arg):
        return self.r[int(arg[1:])] if arg.startswith('r') else int(arg, 0)

    def pointer(self, pair):
        low = 26 if pair == 'X' else 30
        return self.r[low] | self.r[low+1]<<8

    def set_pointer(self, pair, value):
        low = 26 if pair == 'X' else 30
        self.r[low], self.r[low+1] = value & 255, (value>>8)&255

    def read_io(self, address):
        if address == 0x0B:
            return (self.io[address]&3) | (0x20 if self.udre else 0) | (0x40 if self.txc else 0) | (0x80 if self.rx else 0)
        if address == 0x0C:
            assert self.rx
            return self.rx.popleft()
        if address == 0x37 and self.cycles >= self.spm_end:
            self.io[address] &= ~1
        return self.io[address]

    def write_io(self, address, value):
        self.trace.append((self.cycles, address, value))
        if address == 0x0B:
            if value & 0x40:
                self.txc = False
                self.txc_clear_count += 1
            self.io[address] = value & 3
            return
        if address == 0x0C:
            assert self.udre, 'UDR written with transmit buffer full'
            assert self.io[0x12]&4, 'UDR written without DE'
            assert not self.io[0x0A]&0x10, 'RX left enabled while sending'
            assert not self.txc, 'Old TXC not cleared'
            assert self.tx_done is None or self.cycles >= self.tx_done
            # Conservative baud-clock phase: buffer transfers at next bit tick.
            self.udre = False
            self.udre_at = self.cycles + 1 + ((self.uart_phase-self.cycles-1)%16)
            self.tx_done = self.udre_at + 160
            self.tx_complete_delivered = False
            self.tx.append(value)
            return
        if address == 0x12 and (self.io[address]&4) and not (value&4):
            assert self.tx_done is None or self.cycles >= self.tx_done, 'DE fell before stop bit finished'
        if address == 0x0A and not value&0x10:
            self.rx.clear()  # AVR RX disable flushes its receive FIFO
        if address == 0x0A and value&0x10:
            assert not self.io[0x12]&4, 'RX enabled before DE fell'
        if address == 0x20:
            if value&0x80: self.ucsrc=value
            else: self.ubrrh=value&15
        if address in (0x17,0x14,0x11):
            port={0x17:0x18,0x14:0x15,0x11:0x12}[address]
            assert any(a==port for _,a,_ in self.trace[:-1]), 'DDR written before port latch'
            assert self.io[port] == (1 if port==0x12 else 0), 'Unsafe output latch at DDR enable'
        if address == 0x37:
            assert self.cycles >= self.spm_end, 'SPM control changed while flash busy'
            self.spm_window=self.cycles+4
        if address == 0x21:
            if value & 0x10:
                self.wd_window = self.cycles+4
            else:
                assert self.cycles <= self.wd_window, 'Watchdog timed sequence violated'
                assert value & 8, 'MAT build attempted to disable watchdog'
                self.wd_period = int(F_CPU*(1 if value&7 == 6 else .016))
        self.io[address] = value

    def advance(self, cycles):
        self.cycles += cycles
        if self.udre_at is not None and self.cycles >= self.udre_at:
            self.udre=True
        if self.tx_done is not None and self.cycles >= self.tx_done and not self.tx_complete_delivered:
            self.txc = True
            self.tx_complete_delivered = True
        while self.scheduled_rx and self.scheduled_rx[0][0] <= self.cycles:
            _, byte = self.scheduled_rx.popleft()
            if self.io[0x0A]&0x10:
                if len(self.rx) == 2: self.rx_overruns += 1
                else: self.rx.append(byte)
            else: self.discarded_rx += 1
        if self.cycles-self.last_wdr >= self.wd_period:
            self.wd_reset=True
            raise WatchdogReset()

    def logic_flags(self, value):
        self.z=value==0; self.n=bool(value&128); self.v=False; self.s=self.n

    def subtract_flags(self, a, b, value):
        self.z=value==0; self.n=bool(value&128); self.c=a<b
        self.v=bool(((a&~b&~value)|(~a&b&value))&128)
        self.h=bool(((~a&b)|(b&value)|(value&~a))&8)
        self.s=self.n!=self.v

    def feed(self, data):
        assert not self.scheduled_rx and not self.rx
        self.scheduled_rx = deque((self.cycles+(i+1)*160, b) for i,b in enumerate(data))

    def step(self):
        address = self.pc
        opcode, args, target = self.instructions[address]
        self.pc = (address+2)&(g.FLASH_BYTES-1)
        duration = 1
        if opcode == 'ldi': self.r[int(args[0][1:])] = self.value(args[1])
        elif opcode == 'mov': self.r[int(args[0][1:])] = self.value(args[1])
        elif opcode == 'eor':
            d = int(args[0][1:]); self.r[d] ^= self.value(args[1]); self.logic_flags(self.r[d])
        elif opcode == 'out': self.write_io(self.value(args[0]),self.value(args[1]))
        elif opcode == 'in': self.r[int(args[0][1:])] = self.read_io(self.value(args[1]))
        elif opcode in ('sbi','cbi'):
            a,b = map(self.value,args); v = self.read_io(a)
            self.write_io(a, (v|(1<<b)) if opcode=='sbi' else (v&~(1<<b)))
            duration = 2
        elif opcode in ('sbis','sbic','sbrs','sbrc'):
            a,b = args
            value = self.read_io(self.value(a)) if opcode.startswith('sbi') else self.value(a)
            bit = bool(value & (1<<self.value(b)))
            skip = bit if opcode in ('sbis','sbrs') else not bit
            if skip: self.pc=(self.pc+2)&(g.FLASH_BYTES-1); duration=2
        elif opcode == 'rjmp': self.pc=target&(g.FLASH_BYTES-1); duration=2
        elif opcode == 'rcall':
            self.stack.append(self.pc); self.max_stack_depth=max(self.max_stack_depth,len(self.stack))
            self.pc=target&(g.FLASH_BYTES-1); duration=3
        elif opcode == 'ret': self.pc=self.stack.pop(); duration=4
        elif opcode in ('brne','brcs','brcc'):
            take = not self.z if opcode=='brne' else (self.c if opcode=='brcs' else not self.c)
            if take: self.pc=target&(g.FLASH_BYTES-1); duration=2
        elif opcode == 'cpi':
            a,b=map(self.value,args); self.subtract_flags(a,b,(a-b)&255)
        elif opcode == 'cpse':
            if self.value(args[0])==self.value(args[1]): self.pc=(self.pc+2)&(g.FLASH_BYTES-1); duration=2
        elif opcode in ('subi','andi'):
            d=int(args[0][1:]); value=self.value(args[1]); old=self.r[d]
            self.r[d]=((old-value) if opcode=='subi' else (old&value))&255
            if opcode=='subi': self.subtract_flags(old,value,self.r[d])
            else: self.logic_flags(self.r[d])
        elif opcode in ('adiw','sbiw'):
            d=int(args[0][1:]); old=self.r[d]|self.r[d+1]<<8
            value=old+self.value(args[1])*(1 if opcode=='adiw' else -1)
            self.r[d],self.r[d+1]=value&255,(value>>8)&255
            self.z=(value&65535)==0; self.n=bool(value&32768); self.c=not 0<=value<=65535
            self.v=bool((~old&value if opcode=='adiw' else old&~value)&32768)
            self.s=self.n!=self.v; duration=2
        elif opcode == 'st':
            assert args[0]=='X+'
            pointer=self.pointer('X'); self.ram[pointer]=self.value(args[1]); self.set_pointer('X',pointer+1); duration=2
        elif opcode == 'ld':
            assert args[1]=='X+'
            pointer=self.pointer('X'); self.r[int(args[0][1:])]=self.ram[pointer]; self.set_pointer('X',pointer+1); duration=2
        elif opcode == 'lpm':
            assert args[1]=='Z+'
            pointer=self.pointer('Z')
            assert not self.rww_blocked or pointer&(g.FLASH_BYTES-1)>=g.NRWW_START, 'Readback while RWW blocked'
            self.r[int(args[0][1:])]=self.flash[pointer&(g.FLASH_BYTES-1)]; self.set_pointer('Z',pointer+1); duration=3
        elif opcode == 'wdr': self.last_wdr=self.cycles
        elif opcode == 'spm':
            assert self.cycles <= self.spm_window, 'SPM timed sequence violated'
            command=self.io[0x37]; pointer=self.pointer('Z'); page=pointer&~(g.PAGE_BYTES-1)
            self.spm_events.append((self.cycles,command,pointer))
            if command in (3,5):
                assert page<g.BOOT, 'Bootloader SPM write attempted'
                self.spm_actions.append((command,page))
                if command==3: self.flash[page:page+g.PAGE_BYTES]=bytes([255])*g.PAGE_BYTES
                else:
                    self.flash[page:page+g.PAGE_BYTES]=bytes(a&b for a,b in zip(self.flash[page:page+g.PAGE_BYTES],self.spm_page))
                    self.spm_page[:]=bytes([255])*g.PAGE_BYTES
                self.spm_end=self.cycles+int(F_CPU*.0045)
                if page < g.NRWW_START: self.rww_blocked=True
                if page >= g.NRWW_START: duration=self.spm_end-self.cycles
            elif command==1:
                offset=pointer&(g.PAGE_BYTES-1); self.spm_page[offset:offset+2]=bytes(self.r[:2]); self.spm_end=self.cycles+4
            elif command==17:
                self.spm_end=self.cycles+4; self.rww_blocked=False
            else: raise AssertionError(command)
            duration=max(duration,4)
        else: raise AssertionError(f'Unsupported actual opcode {opcode} at {address:#x}')
        self.advance(duration)

    def run_until(self, predicate, limit=1000000):
        for _ in range(limit):
            if predicate(): return
            self.step()
        raise AssertionError(f'Instruction limit, pc={self.pc:#x}')
