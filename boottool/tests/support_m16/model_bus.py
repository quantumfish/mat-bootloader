# ATmega16 test-model derivative: 16-KB Flash/13-bit word PC, 128-byte pages,
# NRWW starts3800, watchdog disabled at reset. Original support/ files untouched.
"""Instruction-level UART/RS-485 extension for the MAT compact-loader tests.

Execution uses avr-objdump's decoded instructions, checked against the actual
BIN.  This is a deliberately bounded software model, not silicon qualification.
Unlike the historical model, receive errors travel with their FIFO byte and
RXD is driven independently, with 16 CPU cycles per UART bit.  A FRAME ERROR is
therefore not automatically treated as BREAK by the fixture.

The original limited instruction executor is retained in model_base.py and
model_strict.py for provenance.  No source-level bootloader algorithm is used
to decide which device should accept a packet.
"""

from collections import deque
from dataclasses import dataclass
from pathlib import Path
import heapq
import re

from . import model_strict as strict

BOOT = 0x3F00
RAMEND = 0x045F
F_CPU = 7_372_800
FE, DOR, PE = 0x10, 0x08, 0x04
WatchdogReset = strict.base.WatchdogReset


@dataclass
class Image:
    folder: Path
    binary: bytes
    flash: dict
    code: dict
    symbols: dict
    widths: dict
    token_address: int | None
    token: bytes
    token_instructions: tuple = ()


def crc8(data, polynomial=0x07):
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = ((value << 1) ^ (polynomial if value & 0x80 else 0)) & 0xFF
    return value


def uart_lows(byte, start, framing_error=False):
    """Exact 8N1 input waveform. A bad stop bit is LOW, not a long BREAK."""
    bits = [0] + [(byte >> i) & 1 for i in range(8)] + [0 if framing_error else 1]
    return [(start + 16*i, start + 16*(i+1)) for i, bit in enumerate(bits) if not bit]


class BusMCU(strict.StrictMCU):
    def __init__(self, image, flags=2, seed=None, uart_phase=0, lows=()):
        self.image = image
        self.bus = None
        self.bus_name = None
        self.wire_lows = []
        self.wire_events = []
        self.wire_low_count = 0
        self.add_lows(lows)
        self.status_reads = []
        self.data_reads = []
        self.stack_resets = []
        self.discarded_stack_frames = 0
        self.de_edges = []
        self.register_changes = []
        self.received_frames = 0
        self.flushed_frames = 0
        super().__init__(image.code, image.flash, flags=flags, seed=seed,
                         uart_phase=uart_phase, lows=(), widths=image.widths)

    def read_io(self, address):
        if address == 0x10:
            self.update_wire()
            return 0 if self.wire_low_count else 1
        if address == 0x0B:
            error = self.rx[0][1] if self.rx else 0
            value = ((self.io[address] & 3) | (0x20 if self.udre else 0) |
                     (0x40 if self.txc else 0) | (0x80 if self.rx else 0) | error)
            self.status_reads.append((self.cycles, value))
            return value
        if address == 0x0C:
            assert self.rx, 'UDR read with empty receive FIFO'
            byte, error = self.rx.popleft()
            self.data_reads.append((self.cycles, byte, error))
            return byte
        return super().read_io(address)

    def write_io(self, address, value):
        old = self.io[address]
        if address == 0x0A and not value & 0x10:
            self.flushed_frames += len(self.rx)
        super().write_io(address, value)
        if address in (0x3D, 0x3E):
            # Only an EXECUTED hardware SP write may discard call metadata.
            # Actual return addresses remain in SRAM; they cease being active
            # precisely when firmware moves SP back above them.
            if self.get_sp() == RAMEND:
                self.stack_resets.append((self.cycles, address, value, len(self.stack)))
                self.discarded_stack_frames += len(self.stack)
                self.stack.clear()
        if address == 0x12 and bool(old & 4) != bool(value & 4):
            self.de_edges.append((self.cycles, bool(value & 4)))
            if self.bus:
                self.bus.de_changed(self, bool(value & 4))
        if address == 0x0C and self.bus:
            self.bus.transmit(self, value, self.udre_at, self.tx_done)

    def queue_frame(self, byte, start, error=0, physical=True):
        if physical:
            self.add_lows(uart_lows(byte, start, bool(error & FE)))
        self.scheduled_rx.append((start + 160, byte & 255, error & 0x1C))
        self.scheduled_rx = deque(sorted(self.scheduled_rx))

    def feed(self, data, *, errors=None, start=None, gap=0, physical=True):
        assert not self.scheduled_rx and not self.rx, 'Previous input not fully consumed'
        start = self.cycles if start is None else start
        errors = [0] * len(data) if errors is None else errors
        assert len(errors) == len(data)
        for i, (byte, error) in enumerate(zip(data, errors)):
            self.queue_frame(byte, start+i*(160+gap), error, physical)

    def break_signal(self, start=None, duration=4000, inject_fe=True):
        start = self.cycles + 32 if start is None else start
        self.add_lows([(start, start + duration)])
        if inject_fe:
            self.queue_frame(0, start, FE, physical=False)
        return start + duration

    def add_lows(self, intervals):
        for start, end in intervals:
            assert end >= start
            self.wire_lows.append((start, end))
            heapq.heappush(self.wire_events, (start, 1))
            heapq.heappush(self.wire_events, (end, -1))

    def update_wire(self):
        while self.wire_events and self.wire_events[0][0] <= self.cycles:
            _, change = heapq.heappop(self.wire_events)
            self.wire_low_count += change
        assert self.wire_low_count >= 0

    def advance(self, cycles):
        self.cycles += cycles
        self.update_wire()
        if self.udre_at is not None and self.cycles >= self.udre_at:
            self.udre = True
        if self.tx_done is not None and self.cycles >= self.tx_done and not self.tx_complete_delivered:
            self.txc = True
            self.tx_complete_delivered = True
        while self.scheduled_rx and self.scheduled_rx[0][0] <= self.cycles:
            _, byte, error = self.scheduled_rx.popleft()
            if self.io[0x0A] & 0x10:
                if len(self.rx) >= 2:
                    self.rx_overruns += 1
                    # Simplified overrun indication; detailed AVR three-stage
                    # shift-register/FIFO timing remains a simulator/board test.
                    previous, flags = self.rx[-1]
                    self.rx[-1] = (previous, flags | DOR)
                else:
                    self.rx.append((byte, error))
                    self.received_frames += 1
            else:
                self.discarded_rx += 1
        if self.cycles - self.last_wdr >= self.wd_period:
            self.wd_reset = True
            raise WatchdogReset()

    def step(self):
        address = self.pc
        op, args, target = self.instructions[address]
        if op in ('cp', 'cpc'):
            a, b = map(self.value, args)
            old_z, carry = self.z, int(self.c) if op == 'cpc' else 0
            value = (a-b-carry) & 255
            self.c = a < b+carry
            self.h = (a & 15) < (b & 15)+carry
            self.n, self.v = bool(value & 128), bool(((a ^ b) & (a ^ value)) & 128)
            self.s = self.n != self.v
            self.z = value == 0 and (old_z if op == 'cpc' else True)
            self.pc = (address+self.widths[address]) & 0x3FFF
            self.advance(1)
        elif op == 'inc':
            register = int(args[0][1:])
            old = self.r[register]
            self.r[register] = value = (old+1) & 255
            self.z, self.n, self.v = value == 0, bool(value & 128), old == 0x7F
            self.s = self.n != self.v
            self.pc = (address+self.widths[address]) & 0x3FFF
            self.advance(1)
        elif op == 'lpm' and len(args) == 2 and args[1] == 'Z':
            pointer = self.pointer('Z') & 16383
            assert not self.rww_blocked or pointer >= 0x3800
            self.r[int(args[0][1:])] = self.flash[pointer]
            self.pc = (address+self.widths[address]) & 0x3FFF
            self.advance(3)
        else:
            super().step()


class Bus:
    """Several actual instruction streams share requests AND device replies."""
    def __init__(self, nodes):
        self.nodes = nodes
        self.outputs = []
        self.collisions = []
        self.active_drivers = set()
        for i, m in enumerate(nodes):
            m.bus, m.bus_name = self, i

    def de_changed(self, node, enabled):
        if enabled:
            others = self.active_drivers - {node.bus_name}
            if others:
                self.collisions.append((node.cycles, node.bus_name, tuple(sorted(others))))
            self.active_drivers.add(node.bus_name)
        else:
            self.active_drivers.discard(node.bus_name)

    def transmit(self, source, byte, start, end):
        self.outputs.append((end, source.bus_name, byte))
        for node in self.nodes:
            node.queue_frame(byte, start)

    def send(self, data, delay=32):
        start = max(m.cycles for m in self.nodes) + delay
        for node in self.nodes:
            assert not node.scheduled_rx and not node.rx
            node.feed(data, start=start)
        return start + 160*len(data)

    def send_break(self, duration=4000, delay=32):
        assert not self.active_drivers, 'Host BREAK while a device drives RS-485'
        start = max(m.cycles for m in self.nodes) + delay
        for node in self.nodes:
            node.break_signal(start, duration)
        return start + duration

    def run_until(self, predicate, limit=8_000_000):
        for _ in range(limit):
            if predicate():
                return
            active = [m for m in self.nodes if m.pc != 0]
            assert active, 'All nodes reached application unexpectedly'
            node = min(active, key=lambda m: m.cycles)
            node.step()
        raise AssertionError('Bus instruction limit; PCs=' + repr([hex(m.pc) for m in self.nodes]))

    def run_to(self, cycle):
        self.run_until(lambda: all(m.pc == 0 or m.cycles >= cycle for m in self.nodes))
