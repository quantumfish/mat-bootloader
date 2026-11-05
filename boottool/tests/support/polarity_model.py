"""Explicit peripherals for the isolated polarity/readiness initializer profile.

CPU instructions, SREG, SP/stack, USART, Flash, and SPM execution are inherited
unchanged. Added peripheral semantics are deliberately visible here:

* MCUCSR reset-cause flags are write-zero-to-clear, not an ordinary byte RAM.
* The one configured LED DDR bit may be enabled with its active PORT latch.
  This executes a real modeled DDR write, never a temporary latch fixup.
* A caller-described pre-reset EEPROM write can finish at a fixed hardware
  cycle, optionally committing one byte. Firmware cannot start another write.

``reset_r1`` is an initial reset fixture only, applied before instruction one.
An undriven LED pin is classified OFF only under the direct LED / externally
biased-off board contract; this is not an analog external-driver simulation.
Diagnostic history pruning never changes event queues, GPIO state, gate
history, timer state, memory, or an executing CPU register.
"""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
for directory in (ROOT / "tests", ROOT / "experiments/info256_eeprom"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from eeprom_model import EEPROMMCU
from model_bus import RAMEND


class PolarityMCU(EEPROMMCU):
    PORTS = {"B": (0x17, 0x18), "C": (0x14, 0x15), "D": (0x11, 0x12)}

    def __init__(self, *args, led_port="D", led_bit=3, active_level=1,
                 led_enabled=True, reset_r1=None, eewe_busy=False,
                 eewe_clear_cycle=None, pending_eeprom_address=None,
                 pending_eeprom_value=None, **kwargs):
        assert led_port in self.PORTS
        assert isinstance(led_bit, int) and 0 <= led_bit < (7 if led_port == "C" else 8)
        assert active_level in (0, 1)
        assert not led_enabled or led_port != "D" or led_bit not in (0, 1, 2), "LED conflicts with serial bus"
        assert reset_r1 is None or 0 <= reset_r1 <= 255
        assert eewe_clear_cycle is None or isinstance(eewe_clear_cycle, int) and eewe_clear_cycle >= 0
        assert eewe_clear_cycle is None or eewe_busy, "Completion fixture requires an initially busy write"
        assert (pending_eeprom_address is None) == (pending_eeprom_value is None)
        if pending_eeprom_address is not None:
            assert eewe_busy
            assert 0 <= pending_eeprom_address < 512 and 0 <= pending_eeprom_value < 256
        self.led_port, self.led_bit = led_port, led_bit
        self.led_ddr_address, self.led_port_address = self.PORTS[led_port]
        self.led_mask = 1 << led_bit
        self.active_level, self.led_enabled = int(active_level), bool(led_enabled)
        self.led_changes = []
        self.led_gpio_writes = []
        self.led_gpio_write_count = self.led_gpio_rows_omitted = 0
        self.eewe_samples = []
        self.eewe_sample_count = 0
        self.eewe_completion_events = []
        self.eewe_clear_cycle = eewe_clear_cycle
        self.pending_eeprom_address = pending_eeprom_address
        self.pending_eeprom_value = pending_eeprom_value
        self.reset_flag_writes = []
        self.high_sample_gaps, self.low_sample_gaps = set(), set()
        self.last_sample = None
        self.current_pc = None
        self.trace_rows_omitted = self.status_rows_omitted = 0
        self.spm_status_rows_omitted = self.eewe_rows_omitted = 0
        self.status_read_count = 0
        self._de_ddr_initialized = False
        super().__init__(*args, eewe_busy=eewe_busy, **kwargs)
        if reset_r1 is not None:
            self.r[1] = reset_r1
        self.initial_r1 = self.r[1]
        if self.led_enabled:
            assert "led_ddr_enable" in self.image.symbols, "Dedicated LED DDR instruction must be labeled"
        self._update_eeprom_completion()

    @property
    def led_on(self):
        return (self.led_enabled and bool(self.io[self.led_ddr_address] & self.led_mask)
                and bool(self.io[self.led_port_address] & self.led_mask) == bool(self.active_level))

    @property
    def led_pin_state(self):
        """Digital output level, or None for an input/high-impedance pin."""
        if not self.led_enabled or not self.io[self.led_ddr_address] & self.led_mask:
            return None
        return int(bool(self.io[self.led_port_address] & self.led_mask))

    @property
    def instruction_pc(self):
        # Inherited instruction execution advances PC before peripheral I/O.
        # This is diagnostic attribution only, never a PC modification.
        return self.pc if self.current_pc is None else self.current_pc

    def _trim(self, name, counter, *, limit=512, head=16, tail=128):
        rows = getattr(self, name)
        if len(rows) > limit:
            omitted = len(rows) - head - tail
            del rows[head:-tail]
            setattr(self, counter, getattr(self, counter) + omitted)

    def _update_eeprom_completion(self):
        if (self.eewe_busy and self.eewe_clear_cycle is not None
                and self.cycles >= self.eewe_clear_cycle):
            address, value = self.pending_eeprom_address, self.pending_eeprom_value
            if address is not None:
                changed = bytearray(self.eeprom)
                changed[address] = value
                self.eeprom = bytes(changed)
            self.eewe_busy = False
            self.io[0x1C] &= ~2
            # Exact hardware deadline, commit address/value, observing CPU cycle.
            self.eewe_completion_events.append((self.eewe_clear_cycle, address, value, self.cycles))

    def advance(self, cycles):
        try:
            super().advance(cycles)
        finally:
            # Also finish the independent EEPROM peripheral if a watchdog
            # deadline is observed in the same inherited advance call.
            self._update_eeprom_completion()

    def read_io(self, address):
        self._update_eeprom_completion()
        value = super().read_io(address)
        if address == 0x1C:
            self.eewe_sample_count += 1
            self.eewe_samples.append((self.cycles, self.instruction_pc, bool(value & 2)))
            self._trim("eewe_samples", "eewe_rows_omitted")
        if address == 0x0B:
            self.status_read_count += 1
            self._trim("status_reads", "status_rows_omitted")
        if address == 0x37:
            self._trim("spm_status_reads", "spm_status_rows_omitted")
        if address == 0x10 and self.instruction_pc == self.image.symbols.get("park_low"):
            if self.last_sample is not None:
                previous_cycle, previous_high = self.last_sample
                (self.high_sample_gaps if previous_high else self.low_sample_gaps).add(
                    self.cycles - previous_cycle)
            self.last_sample = (self.cycles, bool(value & 1))
        return value

    def write_io(self, address, value):
        value &= 255
        self._update_eeprom_completion()
        self._trim("trace", "trace_rows_omitted")
        before = self.led_on
        old = self.io[address]
        if address == 0x34:
            self.trace.append((self.cycles, address, value))
            self.io[address] = old & value & 0x0F
            self.reset_flag_writes.append((self.cycles, self.instruction_pc, old, value, self.io[address]))
        elif address in (0x17, 0x14, 0x11):
            led_instruction = self.led_enabled and self.instruction_pc == self.image.symbols["led_ddr_enable"]
            if led_instruction:
                assert address == self.led_ddr_address
                op, args, _ = self.instructions[self.instruction_pc]
                assert op == "sbi" and list(map(lambda item: int(item, 0), args)) == [address, self.led_bit]
                assert value == old | self.led_mask, "LED DDR write changed unrelated bits or cleared output"
                assert bool(self.io[self.led_port_address] & self.led_mask) == bool(self.active_level), "LED DDR enabled with inactive latch"
                self.trace.append((self.cycles, address, value))
                self.io[address] = value
            else:
                # Preserve the inherited safety checks for the sole ordinary
                # boot GPIO initialization: DE=/RE on DDRD2, latch low.
                op, args, _ = self.instructions[self.instruction_pc]
                assert (address == 0x11 and old == 0 and value == 4
                        and not self._de_ddr_initialized
                        and op == "sbi" and list(map(lambda item: int(item, 0), args)) == [0x11, 2]), "Unexpected non-LED DDR write"
                super().write_io(address, value)
                self._de_ddr_initialized = True
        else:
            # EEPROM busy/address/read guards and every UART/SPM behavior
            # remain enforced by the unchanged inherited peripherals.
            super().write_io(address, value)
        after = self.led_on
        if self.led_enabled and address in (self.led_ddr_address, self.led_port_address):
            self.led_gpio_write_count += 1
            self.led_gpio_writes.append((self.cycles, self.instruction_pc, address, old, value))
            self._trim("led_gpio_writes", "led_gpio_rows_omitted")
        if before != after:
            self.led_changes.append((self.cycles, self.instruction_pc, after))
        if address == 0x3D:
            self.last_sample = None

    def write_data(self, address, value):
        if address == RAMEND and value == 4:
            self.mailbox_consume_events.append((self.cycles, self.instruction_pc, address, value))
        super().write_data(address, value)

    def step(self):
        self.current_pc = self.pc
        self._update_eeprom_completion()
        super().step()
