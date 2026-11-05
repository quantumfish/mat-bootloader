"""Historical limited AVR instruction executor, retained for model provenance.

The addressed loader is tested by test_bus_model.py through model_bus.py.
The old test functions below describe the earlier single-node baseline and
are not the addressed-loader verification entry point.

Checks real compiler output, not a second implementation of the bootloader.
UART TXC timing, RX enable, GPIO ordering and SPM page effects are modelled.
This is not a replacement for board/oscilloscope/power-interruption testing.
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

BOOT = 0x1F00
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
        self.flash = bytearray([255])*8192
        for address, byte in flash.items(): self.flash[address] = byte
        # AVR hardware reset does NOT promise zero GPRs or SRAM.
        rng = random.Random(seed) if seed is not None else None
        self.r = [rng.randrange(1,256) if rng else (i*37+53)&255 for i in range(32)]
        self.io = [0]*64
        self.ram = bytearray(rng.randrange(1,256) for _ in range(1120)) if rng else bytearray([0xa5])*1120
        self.pc = BOOT
        self.stack = []
        self.cycles = 0
        self.z = False
        self.c = False
        self.n = self.v = self.s = self.h = False
        self.txc = True       # Deliberately stale TXC must be cleared for every byte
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
        self.spm_page = bytearray([255])*64
        self.spm_end = 0
        self.spm_actions = []
        self.spm_events = []
        self.spm_window = -1
        self.rww_blocked = False
        self.last_wdr = 0
        self.wd_period = int(F_CPU*.016)
        self.wd_window = -1
        self.wd_reset = False
        self.io[0x34] = flags
        self.io[0x21] = 8   # WDTON enforces WDE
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
        self.pc = (address+2)&0x1FFF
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
            if skip: self.pc=(self.pc+2)&0x1FFF; duration=2
        elif opcode == 'rjmp': self.pc=target&0x1FFF; duration=2
        elif opcode == 'rcall':
            self.stack.append(self.pc); self.max_stack_depth=max(self.max_stack_depth,len(self.stack))
            self.pc=target&0x1FFF; duration=3
        elif opcode == 'ret': self.pc=self.stack.pop(); duration=4
        elif opcode in ('brne','brcs','brcc'):
            take = not self.z if opcode=='brne' else (self.c if opcode=='brcs' else not self.c)
            if take: self.pc=target&0x1FFF; duration=2
        elif opcode == 'cpi':
            a,b=map(self.value,args); self.subtract_flags(a,b,(a-b)&255)
        elif opcode == 'cpse':
            if self.value(args[0])==self.value(args[1]): self.pc=(self.pc+2)&0x1FFF; duration=2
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
            assert not self.rww_blocked or pointer&8191>=0x1800, 'Readback while RWW blocked'
            self.r[int(args[0][1:])]=self.flash[pointer&8191]; self.set_pointer('Z',pointer+1); duration=3
        elif opcode == 'wdr': self.last_wdr=self.cycles
        elif opcode == 'spm':
            assert self.cycles <= self.spm_window, 'SPM timed sequence violated'
            command=self.io[0x37]; pointer=self.pointer('Z'); page=pointer&~63
            self.spm_events.append((self.cycles,command,pointer))
            if command in (3,5):
                assert page<BOOT, 'Bootloader SPM write attempted'
                self.spm_actions.append((command,page))
                if command==3: self.flash[page:page+64]=bytes([255])*64
                else:
                    self.flash[page:page+64]=bytes(a&b for a,b in zip(self.flash[page:page+64],self.spm_page))
                    self.spm_page[:]=bytes([255])*64
                self.spm_end=self.cycles+int(F_CPU*.0045)
                if page < 0x1800: self.rww_blocked=True
                if page >= 0x1800: duration=self.spm_end-self.cycles
            elif command==1:
                offset=pointer&63; self.spm_page[offset:offset+2]=bytes(self.r[:2]); self.spm_end=self.cycles+4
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

def extended_checks(instructions,hexdata,symbols,checks):
    def boot(seed=0,phase=0,flags=2):
        m=MCU(instructions,hexdata,flags,seed,phase)
        m.run_until(lambda:m.pc==symbols['getch'] or m.pc==0)
        return m

    def exchange(m,data,response_length):
        before=len(m.tx); m.feed(bytes(data))
        m.run_until(lambda:len(m.tx)==before+response_length and m.pc==symbols['getch'])
        assert m.rx_overruns==0
        assert m.r[1]==0 and m.r[2]==2
        assert not m.io[0x12]&4 and m.io[0x0a]&0x10
        return m.tx[before:]

    for seed in range(32):
        for flags in range(16):
            m=boot(seed,flags=flags)
            assert (m.pc==symbols['getch'])==bool(flags&2)
            assert m.r[2]==flags and m.r[1]==0 and m.io[0x34]==0
            assert [m.io[i] for i in (0x18,0x15,0x12,0x17,0x14,0x11)]==[0,0,1,7,14,0xe6]
            assert m.io[0x21]==(14 if flags&2 else 8)
            assert (m.io[0x3e]<<8)|m.io[0x3d]==0x45f
            assert m.cycles < 100
    checks.append('512 reset cases: all 16 reset flags x 32 nonzero random GPR/SRAM states; SP, r2 and port-before-DDR order')

    for phase in range(16):
        for byte in range(256):
            m=MCU(instructions,hexdata,seed=phase*256+byte,uart_phase=phase)
            m.pc=symbols['putch']; m.r[24]=byte; m.io[0x0a]=0x18; m.io[0x12]=1; m.stack=[0]
            before={r:m.r[r] for r in (2,26,27,28,30,31)}
            m.scheduled_rx=deque((t,byte^0xff) for t in (16,48,96,144))
            m.run_until(lambda:m.pc==0)
            assert m.tx==[byte] and m.r[24]==byte and m.txc_clear_count==1
            assert m.udre and m.txc and m.cycles>=m.tx_done
            assert m.io[0x12]==1 and m.io[0x0a]==0x18
            assert m.discarded_rx==4 and not m.rx
            assert all(m.r[r]==v for r,v in before.items())
    checks.append('4096 TX cases: 256 byte values x 16 baud phases, nonzero registers, stale TXC, dynamic UDRE and suppressed echo')

    for address in range(65536):
        m=MCU(instructions,hexdata); m.pc=symbols['writebufferX']; m.stack=[0]
        m.set_pointer('Z',address); m.set_pointer('X',0x100)
        m.run_until(lambda:m.pc==0 or bool(m.spm_events))
        if address>=BOOT:
            assert not m.spm_events and not m.spm_actions and m.r[1]==0
        else:
            assert m.spm_events[0][1:]==(3,address&~63)
    checks.append('all 65536 write addresses: 7936 align within application; all 57600 boot/out-of-range values execute no SPM')

    m=boot(0xA57A)
    for address in (0,0x17c0,0x1800,0x1ec0):
        for offset in range(64):
            payload=bytes(((i*29+offset*73)^address)&255 for i in range(64))
            at=address+offset
            assert exchange(m,[2,at&255,at>>8,64,*payload,0x20],2)==[0x20,0x2e]
            assert bytes(m.flash[address:address+64])==payload
            assert not m.rww_blocked
            assert m.max_stack_depth<=3
            if 'fill_page' in symbols:
                # New low-byte-only increment restores exact aligned address.
                writes=[p for _,cmd,p in m.spm_events[-35:] if cmd==5]
                assert writes==[address]
    checks.append('256 complete unaligned page writes across first/RWW boundary/NRWW/last pages; exact payload and RWW recovery')

    m=boot(0x1234)
    m.flash[:BOOT]=bytes((i*17+(i>>8)*31)&255 for i in range(BOOT))
    for length in range(1,257):
        response=exchange(m,[3,0,0,length&255,0x20],length+2)
        assert response==[0x20,*m.flash[:length],0x2e]
    for address,length in ((0x17c0,64),(0x1800,64),(0x1ec0,64),(0x1f00,64),(0x1ffa,6)):
        assert exchange(m,[3,address&255,address>>8,length,0x20],length+2)==[0x20,*m.flash[address:address+length],0x2e]
    checks.append('all 256 read lengths plus RWW/NRWW/application/boot/metadata boundaries')

    for command in range(4,256):
        m=boot(command)
        assert exchange(m,[command,0x20],2)==[0x20,0x2e]
        assert not m.spm_events
    for command in (0,1):
        m=boot(command); m.feed(bytes([command,0x20]))
        m.run_until(lambda:m.cycles>1000)
        assert not m.tx and not m.spm_events
        last=m.last_wdr
        for _ in range(500): m.step()
        assert m.last_wdr==last
        try: m.advance(m.wd_period-(m.cycles-last))
        except WatchdogReset: pass
        else: raise AssertionError('Unsupported EEPROM command did not time out')
    checks.append('all 256 command discriminants covered: program/read, 252 generic ACKs, EEPROM 0/1 watchdog exit')

    for eop in range(256):
        if eop==0x20: continue
        m=boot(eop)
        m.feed(bytes([2,0,0,64])+bytes([eop])*64+bytes([eop]))
        m.run_until(lambda:not m.scheduled_rx and not m.rx)
        for _ in range(50): m.step()
        assert not m.spm_events and not m.tx
    checks.append('all 255 wrong EOP values reject a program packet before any SPM or response')

    if 'check_page_length' in symbols:
        for length in range(256):
            if length==64: continue
            m=boot(length); original_buffer=bytes(m.ram[0x100:0x140]); m.feed(bytes([2,0,0,length]))
            m.run_until(lambda:not m.scheduled_rx and not m.rx)
            for _ in range(50): m.step()
            assert not m.tx and not m.spm_events
            assert bytes(m.ram[0x100:0x140])==original_buffer
            assert m.pc==symbols['bad_eop']
        checks.append('separate strict-length option: all 255 invalid write lengths rejected before payload, ACK or SPM')

    m=boot(99)
    try: m.run_until(lambda:False,limit=6000000)
    except WatchdogReset: pass
    else: raise AssertionError('Empty external-reset window did not expire')
    assert m.wd_reset and F_CPU<=m.cycles<=F_CPU+3
    m=boot(99,flags=8)
    assert m.pc==0 and m.io[0x21]==8
    checks.append('nominal one-second empty upload window executes until watchdog reset; following WDRF reset enters app with short WDT')

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--toolchain',type=Path,default=DEFAULT_TOOLCHAIN)
    parser.add_argument('--name',default='urboot_mat')
    parser.add_argument('--artifact-dir',type=Path)
    parser.add_argument('--report',type=Path)
    options=parser.parse_args()
    out=options.artifact_dir or ROOT/'build'/options.name
    hexdata=load_hex(out/(options.name+'.hex'))
    assert min(hexdata)==BOOT and max(hexdata)==8191 and len(hexdata)<=256
    disassembly=subprocess.check_output([str(options.toolchain/'avr-objdump.exe'),'-d',str(out/(options.name+'.elf'))],text=True)
    instructions={}; symbols={}
    for line in disassembly.splitlines():
        label=re.match(r'^([0-9a-f]+) <(.+)>:',line)
        if label: symbols[label[2]]=int(label[1],16)
        match=re.match(r'\s*([0-9a-f]+):\s*((?:[0-9a-f]{2}\s+)+)\s*(\w+)\s*(.*)',line)
        if not match: continue
        address=int(match[1],16); raw=bytes.fromhex(match[2]); assert len(raw)==2
        assert bytes(hexdata[address+i] for i in range(2))==raw
        tail=match[4]; target=re.search(r';\s*0x([0-9a-f]+)',tail)
        operands=tail.split(';')[0].strip()
        instructions[address]=(match[3],[x.strip() for x in operands.split(',')] if operands else [],int(target[1],16) if target else None)
    checks=[]
    assert bytes(hexdata[i] for i in range(0x1ffa,0x2000))==bytes.fromhex('040008950040')
    assert instructions[BOOT][:2]==('eor',['r1','r1'])
    assert not any(op in ('sei','reti') for op,_,_ in instructions.values())
    for addr,(op,args,_) in instructions.items():
        if op=='spm': assert instructions[addr-2][:2]==('out',['0x37','r24'])
        if op=='out' and args==['0x21','r25']:
            assert instructions[addr+2][:2]==('out',['0x21','r24'])
    checks.append('static metadata identity, explicit r1 clear, interrupts disabled, adjacent WDT OUT/OUT and SPM OUT/SPM')
    for flags,boot_expected in [(1,False),(8,False),(4,False),(2,True),(10,True)]:
        m=MCU(instructions,hexdata,flags)
        m.run_until(lambda:m.pc==0 or m.pc==symbols['getch'])
        assert (m.pc==symbols['getch'])==boot_expected
        assert m.r[2]==flags and m.io[0x34]==0
        assert [m.io[i] for i in (0x18,0x15,0x12)]==[0,0,1]
        assert [m.io[i] for i in (0x17,0x14,0x11)]==[7,14,0xE6]
        assert m.io[0x21]==(14 if boot_expected else 8)
        if boot_expected:
            assert m.io[0x09]==0 and m.io[0x0B]&3==0 and m.io[0x20]==0x86
            assert m.ubrrh==0 and m.ucsrc==0x86
    checks.append('five reset-flag combinations, safe GPIO and WDTON handoff')
    for byte in range(256):
        m=MCU(instructions,hexdata); m.pc=symbols['putch']; m.r[24]=byte; m.io[0x0A]=0x18; m.stack=[0]
        m.run_until(lambda:m.pc==0)
        assert m.tx==[byte] and not m.io[0x12]&4 and m.io[0x0A]&0x10
        assert m.cycles>=160 and m.r[24]==byte
    checks.append('all 256 TX byte values: stale TXC cleared; RX disabled; DE held through complete stop bit')
    m=MCU(instructions,hexdata); m.pc=symbols['getch']; m.io[0x0A]=0x18
    m.feed(bytes([0xA5])); m.stack=[0]; m.run_until(lambda:m.pc==0); assert m.r[24]==0xA5
    checks.append('timed RX byte at 160 CPU cycles per 8N1 character')
    m=MCU(instructions,hexdata); m.run_until(lambda:m.pc==symbols['getch'])
    for address in range(0,BOOT,64):
        payload=bytes(((address//64)*13+i*37)&255 for i in range(64))
        before=len(m.tx); m.feed(bytes([2,address&255,address>>8,64])+payload+bytes([0x20]))
        m.run_until(lambda:len(m.tx)==before+2 and m.pc==symbols['getch'])
        assert m.tx[-2:]==[0x20,0x2E]
        assert m.flash[address:address+64]==payload
        assert m.rx_overruns==0
    checks.append('124 application pages written through actual command loop: RWW, NRWW and last application page')
    protected=bytes(m.flash[BOOT:]); before_actions=len(m.spm_actions)
    for address in [BOOT,0x1FFF,0x2000,0xFFC0]:
        before=len(m.tx); m.feed(bytes([2,address&255,address>>8,64])+bytes(64)+bytes([0x20]))
        m.run_until(lambda:len(m.tx)==before+2 and m.pc==symbols['getch'])
        assert bytes(m.flash[BOOT:])==protected and len(m.spm_actions)==before_actions
    checks.append('boot/out-of-range SPM protection at 0x1F00,0x1FFF,0x2000,0xFFC0')
    before=len(m.tx); m.feed(bytes([3,0,0,0,0x20]))
    m.run_until(lambda:len(m.tx)==before+258 and m.pc==symbols['getch'])
    assert m.tx[before+1:before+257]==list(m.flash[:256])
    checks.append('256-byte flash readback (length=0) and correct per-byte RS485 direction')
    m=MCU(instructions,hexdata); m.run_until(lambda:m.pc==symbols['getch'])
    m.feed(bytes([2,0,0,64])+bytes(64)+bytes([0x21]))
    m.run_until(lambda:not m.scheduled_rx and not m.rx)
    for _ in range(50): m.step()
    assert not m.spm_actions and not m.tx
    checks.append('bad end-of-frame rejected before any page erase/write')
    extended_checks(instructions,hexdata,symbols,checks)
    result={'status':'passed','image_bytes':len(hexdata),'boot_section_bytes':256,'checks':checks,
            'minimum_address':hex(min(hexdata)),'maximum_address':hex(max(hexdata)),
            'address_span':max(hexdata)-min(hexdata)+1,
            'hex_sha256':hashlib.sha256((out/(options.name+'.hex')).read_bytes()).hexdigest(),
            'limitations':'Limited instruction/peripheral model; no physical UART, ISP, oscillator, power-loss or silicon qualification.'}
    (options.report or out/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':
    raise SystemExit('Historical executor module: run tests/test_bus_model.py --build-dir BUILD instead.')
