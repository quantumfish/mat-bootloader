"""Register-derived UART timing for long-BREAK instruction verification.

This is an extension of the limited instruction/peripheral model, not silicon
qualification. UART baud comes from the UBRR/U2X state actually established by
the executed firmware. Physical RXD stimuli can independently use another baud
while the receiver is disabled, so low-speed normal traffic is not relabelled
as a BREAK by a test fixture. WDTON remains an explicit model assumption.
"""

from collections import deque
from pathlib import Path
import re

from model_bus import BusMCU, Bus, FE, F_CPU, Image, BOOT


class SlowImage(Image):
    @classmethod
    def load(cls, folder):
        folder = Path(folder)
        binary = (folder/'program.bin').read_bytes()
        assert len(binary) == 256 and binary[-6:] == bytes.fromhex('04 00 08 95 00 40')
        code, symbols, widths = {}, {}, {}
        for line in (folder/'disassembly.txt').read_text().splitlines():
            label = re.match(r'^([0-9a-fA-F]+) <([^>]+)>:', line)
            if label:
                symbols[label[2]] = int(label[1],16)
            match = re.match(r'^\s*([0-9a-fA-F]+):\s*((?:[0-9a-fA-F]{2}\s+)+)\s*([a-z][a-z0-9]*)\s*(.*)', line)
            if not match:
                continue
            address = int(match[1],16)
            if not BOOT <= address < 0x1FFA:
                continue
            raw = bytes.fromhex(match[2])
            assert len(raw) in (2,4) and raw == binary[address-BOOT:address-BOOT+len(raw)]
            target = re.search(r';\s*0x([0-9a-fA-F]+)',match[4])
            operands = match[4].split(';')[0].strip()
            code[address] = (match[3], [x.strip() for x in operands.split(',')] if operands else [],
                             int(target[1],16) if target else None)
            widths[address] = len(raw)
        for line in (folder/'symbols.txt').read_text().splitlines():
            match = re.match(r'^([0-9a-fA-F]+)\s+\w\s+(\S+)$', line)
            if match:
                symbols[match[2]] = int(match[1],16)
        assert sum(widths.values()) <= 250 and code[BOOT][:2] == ('eor',['r1','r1'])
        for address,(opcode,_,target) in code.items():
            if opcode in ('rjmp','rcall') or opcode.startswith('br'):
                assert target is not None and target & 0x1FFF in set(code) | {0}
            assert opcode not in ('sei','reti')
        labels = ('select_id0','select_id1','select_id2','select_crc')
        addresses = tuple(symbols[label] for label in labels)
        token = []
        for index,address in enumerate(addresses):
            allowed = (('subi',),('sbci',),('sbci',),('cpi','sbci'))[index]
            assert code[address][0] in allowed
            word = int.from_bytes(binary[address-BOOT:address-BOOT+2],'little')
            value = (word & 15) | ((word >> 4) & 240)
            assert int(code[address][1][1],0) == value
            token.append(value)
        return cls(folder,binary,{BOOT+i:b for i,b in enumerate(binary)},code,symbols,widths,
                   None,bytes(token),addresses)


def serial_lows(byte, start, bit_cycles, parity=False, bad_stop=False):
    """Physical 8N1 or 8E1 frame; stop is HIGH unless explicitly malformed."""
    bits = [0] + [(byte >> bit) & 1 for bit in range(8)]
    if parity:
        bits.append(byte.bit_count() & 1)
    bits.append(0 if bad_stop else 1)
    return [(start + bit_cycles*i, start + bit_cycles*(i+1))
            for i, bit in enumerate(bits) if not bit]


class SlowMCU(BusMCU):
    def __init__(self, *args, **kwargs):
        self.capture_pin_intervals = False
        self.last_pin_sample = None
        self.last_pin_level = None
        self.maximum_pin_interval = 0
        self.maximum_low_sample_interval = 0
        self.pin_sample_count = 0
        self.tx_bit_periods = []
        super().__init__(*args, **kwargs)

    @property
    def uart_bit_cycles(self):
        divisor = (self.ubrrh << 8) | self.io[0x09]
        return (8 if self.io[0x0B] & 2 else 16) * (divisor + 1)

    @property
    def uart_frame_cycles(self):
        assert not self.io[0x0A] & 4 and self.ucsrc & 0x7F == 6, 'Only 8N1 is modelled for boot UART'
        return 10 * self.uart_bit_cycles

    @property
    def uart_baud(self):
        assert F_CPU % self.uart_bit_cycles == 0
        return F_CPU // self.uart_bit_cycles

    def read_io(self, address):
        value = super().read_io(address)
        if address == 0x10 and self.capture_pin_intervals:
            if self.last_pin_sample is not None:
                interval = self.cycles - self.last_pin_sample
                self.maximum_pin_interval = max(self.maximum_pin_interval, interval)
                if self.last_pin_level == 0:
                    self.maximum_low_sample_interval = max(self.maximum_low_sample_interval, interval)
            self.last_pin_sample = self.cycles
            self.last_pin_level = value & 1
            self.pin_sample_count += 1
        return value

    def write_io(self, address, value):
        if address != 0x0C:
            return super().write_io(address, value)
        # Same UART assertions as the inherited peripheral, but no hard-coded
        # 16-cycle bit / 160-cycle frame. No CPU or firmware state is repaired.
        self.trace.append((self.cycles, address, value))
        assert self.udre, 'UDR written with transmit buffer full'
        assert self.io[0x12] & 4, 'UDR written without DE'
        assert not self.io[0x0A] & 0x10, 'RX enabled while sending'
        assert not self.txc, 'Stale TXC not cleared'
        assert self.tx_done is None or self.cycles >= self.tx_done
        bit_cycles = self.uart_bit_cycles
        self.udre = False
        self.udre_at = self.cycles + 1 + ((self.uart_phase - self.cycles - 1) % bit_cycles)
        self.tx_done = self.udre_at + self.uart_frame_cycles
        self.tx_complete_delivered = False
        self.tx.append(value)
        self.tx_bit_periods.append(bit_cycles)
        if self.bus:
            self.bus.transmit(self, value, self.udre_at, self.tx_done)

    def queue_frame(self, byte, start, error=0, physical=True):
        if physical:
            self.add_lows(serial_lows(byte, start, self.uart_bit_cycles,
                                      bad_stop=bool(error & FE)))
        self.scheduled_rx.append((start + self.uart_frame_cycles,
                                  byte & 255, error & 0x1C))
        self.scheduled_rx = deque(sorted(self.scheduled_rx))

    def feed(self, data, *, errors=None, start=None, gap=0, physical=True):
        assert not self.scheduled_rx and not self.rx, 'Previous input not consumed'
        start = self.cycles if start is None else start
        errors = [0] * len(data) if errors is None else errors
        assert len(errors) == len(data)
        for i, (byte, error) in enumerate(zip(data, errors)):
            self.queue_frame(byte, start+i*(self.uart_frame_cycles+gap), error, physical)

    def add_serial_waveform(self, data, baud, start=None, parity=False):
        """Drive RXD only. Correct for POR/PARK, which have UART RX disabled.

        Deliberately does not invent decoded bytes at a mismatched receiver
        baud. ACTIVE mismatched-baud tests must supply a justified FE stimulus.
        """
        assert F_CPU % baud == 0
        bit_cycles = F_CPU // baud
        frame_cycles = bit_cycles * (11 if parity else 10)
        start = self.cycles if start is None else start
        for index, byte in enumerate(data):
            self.add_lows(serial_lows(byte, start+index*frame_cycles,
                                      bit_cycles, parity=parity))
        return start+len(data)*frame_cycles

    def break_signal(self, start=None, duration=None, inject_fe=True):
        if duration is None:
            duration = F_CPU // 100  # 10 ms at the specified CPU clock.
        return super().break_signal(start, duration, inject_fe)

    def run_until(self, predicate, limit=8_000_000):
        # A 256-byte 9600-baud READ legitimately executes over one million
        # UART polling instructions; the old 460800-only default was too low.
        return super().run_until(predicate, limit)


class SlowBus(Bus):
    def send(self, data, delay=32):
        periods = {node.uart_frame_cycles for node in self.nodes}
        assert len(periods) == 1, 'Mixed boot UART rates are not a supported bus'
        start = max(node.cycles for node in self.nodes)+delay
        for node in self.nodes:
            assert not node.scheduled_rx and not node.rx
            node.feed(data, start=start)
        return start+periods.pop()*len(data)

    def transmit(self, source, byte, start, end):
        self.outputs.append((end, source.bus_name, byte))
        for node in self.nodes:
            assert node.uart_bit_cycles == source.uart_bit_cycles
            node.queue_frame(byte, start)

    def send_break(self, duration=None, delay=32):
        if duration is None:
            duration = F_CPU // 100
        return super().send_break(duration, delay)
