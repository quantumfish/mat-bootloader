"""Modern AVR peripheral adapter.

CPU execution/flags/stack use actual AVR words. The inherited peripheral model
stores registers by canonical m8 semantic indices; IO_MAP/EXT_MAP translate
physical modern addresses at each executed access. No CPU state is repaired.
Geometry derivatives are explicit and SHA-pinned to their m16 sources.
"""
IO_MAP={4:0x17,5:0x18,7:0x14,8:0x15,9:0x10,10:0x11,11:0x12,31:0x1c,32:0x1d,33:0x1e,34:0x1f}
EXT_MAP={0x60:0x21,0xc0:0x0b,0xc1:0x0a,0xc4:9,0xc6:0x0c}
from support_modern.eeprom_model import EEPROMMCU
from support_modern.model_bus import F_CPU, FE, BusMCU, WatchdogReset
from support_modern import geometry as g
PINS = tuple((p,b) for p in 'BCD' for b in (range(2,8) if p=='D' else range(6)))
PORTS = {'A':(0x1a,0x1b),'B':(0x17,0x18),'C':(0x14,0x15),'D':(0x11,0x12)}
class ConfiguredMCU(EEPROMMCU):
    """Declared GPIO/transceiver adapter, never an instruction/core fixup."""
    def __init__(self, *args, de=("D", 2), led=("D", 3), active=1,
                 reset_r1=0xa5, **kwargs):
        assert de in PINS and (led is None or led in PINS and led != de)
        self.de_pin, self.led_pin, self.active_level = de, led, active
        self.de_ddr_address, self.de_port_address = PORTS[de[0]]
        self.de_mask = 1 << de[1]
        self.led_ddr_address, self.led_port_address = PORTS[led[0]] if led else (-1, -1)
        self.led_mask = (1 << led[1]) if led else 0
        self.current_pc = None
        self.led_changes, self.gpio_writes, self.reset_flag_writes = [], [], []
        self.initialized_de = False
        super().__init__(*args, **kwargs)
        # Explicit pre-instruction reset fixture, not a state change in flight.
        assert self.cycles == 0 and self.pc == g.BOOT
        self.r[1] = reset_r1

    @property
    def de_on(self):
        return bool(self.io[self.de_ddr_address] & self.de_mask and
                    self.io[self.de_port_address] & self.de_mask)

    @property
    def led_on(self):
        return bool(self.led_pin is not None and self.io[self.led_ddr_address] & self.led_mask
                    and bool(self.io[self.led_port_address] & self.led_mask) == bool(self.active_level))

    def read_peripheral(self, address):
        if address == 0x10:
            if self.tied_receiver and self.de_on:
                assert self.io[0x12] & 1 and not self.io[0x11] & 1
                return 1
            # Physical wire read, without the frozen PD2-specific RO gate.
            return BusMCU.read_io(self, address)
        return super().read_io(address)

    def write_peripheral(self, address, value):
        value &= 255
        old = self.io[address]
        if address == 0x34:
            self.trace.append((self.cycles, address, value))
            self.io[address] = old & value & 0x0f
            self.reset_flag_writes.append((self.cycles, self.current_pc, old, value, self.io[address]))
            return
        if address in (0x11, 0x12, 0x14, 0x15, 0x17, 0x18, 0x1a, 0x1b):
            before_de, before_led = self.de_on, self.led_on
            op, args, _ = self.instructions[self.current_pc]
            assert op in ("sbi", "cbi")
            decoded_address, bit = (int(item, 0) for item in args)
            assert IO_MAP.get(decoded_address,decoded_address) == address and 0 <= bit < 8
            assert value == (old | (1 << bit) if op == "sbi" else old & ~(1 << bit))
            if address in (0x11, 0x14, 0x17, 0x1a):
                if self.current_pc == g.BOOT + 2:
                    assert not self.initialized_de
                    assert (address, bit, op) == (self.de_ddr_address, self.de_pin[1], "sbi")
                    assert not self.io[self.de_port_address] & self.de_mask
                    self.initialized_de = True
                else:
                    assert self.led_pin is not None
                    assert self.current_pc == self.image.symbols["led_ddr_enable"]
                    assert (address, bit, op) == (self.led_ddr_address, self.led_pin[1], "sbi")
                    assert bool(self.io[self.led_port_address] & self.led_mask) == bool(self.active_level)
            else:
                allowed = {(0x12, 0), (self.de_port_address, self.de_pin[1])}
                if self.led_pin is not None:
                    allowed.add((self.led_port_address, self.led_pin[1]))
                assert (address, bit) in allowed, "Unrelated GPIO bit changed"
            self.trace.append((self.cycles, address, value))
            self.io[address] = value  # This IS the executed peripheral write.
            self.gpio_writes.append((self.cycles, self.current_pc, address, old, value))
            after_de, after_led = self.de_on, self.led_on
            if before_de != after_de:
                if not after_de:
                    assert self.tx_done is None or self.cycles >= self.tx_done, "DE fell before stop bit"
                self.de_edges.append((self.cycles, after_de))
                self._record_gate(self._de_history, after_de)
                if self.bus is not None:
                    self.bus.de_changed(self, after_de)
            if before_led != after_led:
                self.led_changes.append((self.cycles, self.current_pc, after_led))
            return
        if address == 0x0a:
            # Software RXEN FIFO semantics preserved, using the actual DE pin.
            assert value in (0x18,0x88) and not self.i
            assert not value & 4  # UCSZ02 remains 0: 8-bit frames
            if not value & 0x10:
                self.flushed_frames += len(self.rx)
                self.rx.clear()
            else:
                assert not self.de_on, "RX enabled before configured DE fell"
            self.trace.append((self.cycles, address, value))
            self.io[address] = value
            self._record_gate(self._rxen_history, bool(value & 0x10))
            return
        if address == 0x0c:
            # Identical register-derived transmit timing to DiscoveryMCU;
            # only its hardcoded PORTD2 assertion is parameterized.
            self._update_spm()
            self.trace.append((self.cycles, address, value))
            assert self.udre and self.io[0x0a] & 8 and self.de_on
            assert not self.io[0x0a] & 0x10 and not self.txc
            assert self.tx_done is None or self.cycles >= self.tx_done
            assert self.io[0x12] & 1 and not self.io[0x11] & 1
            bit = self.uart_bit_cycles
            self.udre = False
            self.udre_at = self.cycles + 1 + ((self.uart_phase - self.cycles - 1) % bit)
            self.tx_done = self.udre_at + self.uart_frame_cycles
            self.tx_complete_delivered = False
            self.tx.append(value)
            self.tx_bit_periods.append(bit)
            if self.bus is not None:
                self.bus.transmit(self, value, self.udre_at, self.tx_done)
            elif self.self_echo:
                self.queue_frame(value, self.udre_at, source=self)
            return
        # WDT windows, EEPROM readiness/address/read and SPM remain unchanged.
        super().write_io(address, value)

    def read_io(self,address):
        return self.read_peripheral(IO_MAP.get(address,address))

    def write_io(self,address,value):
        return self.write_peripheral(IO_MAP.get(address,address),value)

    def read_data(self,address):
        if address in EXT_MAP:return self.read_peripheral(EXT_MAP[address])
        return super().read_data(address)

    def write_data(self,address,value):
        if address in EXT_MAP:return self.write_peripheral(EXT_MAP[address],value)
        return super().write_data(address,value)

    def step(self):
        self.current_pc = self.pc  # Diagnostic only; inherited core executes.
        super().step()

