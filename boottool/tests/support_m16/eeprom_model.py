# ATmega16 test-model derivative: 16-KB Flash/13-bit word PC, 128-byte pages,
# NRWW starts3800, watchdog disabled at reset. Original support/ files untouched.
"""Read-only EEPROM peripheral for separately assembled candidate tests.

Imports the frozen CPU/SREG/SP/UART/SPM executor without editing it. This
extension changes peripheral semantics, explicitly: EEARH/L are initialized
to a caller-chosen UNKNOWN reset address, EERE latches EEPROM into EEDR,
and each read adds the documented four CPU-stall cycles. No executing CPU
register, PC, stack or Flash state is repaired.

This bounded model intentionally asserts the inherited EEWE=0 boot-entry
precondition. It does NOT simulate completion of writes from an application,
nor claim that hardware reset aborts/completes those writes. A busy-start
case is a negative contract test, not a firmware-recovery test.
"""
from pathlib import Path
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT / 'tests') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tests'))
from .discovery_model import DiscoveryMCU


class EEPROMMCU(DiscoveryMCU):
    def __init__(self, *args, eeprom=None, eear_initial=0x1A5,
                 eewe_busy=False, **kwargs):
        assert 0 <= eear_initial <= 0x1FF
        self.eeprom = bytes([0xFF] * 512) if eeprom is None else bytes(eeprom)
        assert len(self.eeprom) == 512
        self.eewe_busy = bool(eewe_busy)
        self.eear_writes = []
        self.eeprom_reads = []
        self.eeprom_write_attempts = []
        self.eeprom_stall_cycles = 0
        self._eear_written_mask = 0
        self._eeprom_pending_stall = 0
        super().__init__(*args, **kwargs)
        # Initial reset fixture only, before the first firmware instruction.
        # EEAR is intentionally not assumed to be zero after reset.
        self.io[0x1F] = eear_initial >> 8
        self.io[0x1E] = eear_initial & 255
        self.io[0x1D] = 0  # EEDR reset value is specified, unlike EEAR.
        self.io[0x1C] = 2 if self.eewe_busy else 0

    @property
    def eear(self):
        return (self.io[0x1F] & 1) << 8 | self.io[0x1E]

    def read_io(self, address):
        if address == 0x1F:
            return self.io[address] & 1
        if address == 0x1C:
            return (self.io[address] & 0x0C) | (2 if self.eewe_busy else 0)
        return super().read_io(address)

    def write_io(self, address, value):
        value &= 255
        if address == 0x37:
            assert not self.eewe_busy, (
                'EEWE=0 entry precondition violated: SPMCR write while EEPROM busy')
        if address in (0x1F, 0x1E):
            assert not self.eewe_busy, 'EEAR cannot change while EEPROM write is busy'
            self.eear_writes.append((self.cycles, self.pc, address, value))
            self._eear_written_mask |= 2 if address == 0x1F else 1
            if address == 0x1F:
                value &= 1
        elif address == 0x1D:
            self.eeprom_write_attempts.append((self.cycles, self.pc, address, value))
            raise AssertionError('Read-only candidate unexpectedly writes EEDR')
        elif address == 0x1C:
            if value & 6:
                self.eeprom_write_attempts.append((self.cycles, self.pc, address, value))
                raise AssertionError('Read-only candidate enables EEPROM writing')
            assert not value & 8, 'EEPROM Ready IRQ unexpectedly enabled'
            self.trace.append((self.cycles, address, value))
            self.io[address] = 0  # EERE is a self-clearing read strobe.
            if value & 1:
                assert not self.eewe_busy, 'EEPROM read attempted while write is busy'
                assert self._eear_written_mask == 3, 'Undefined reset EEAR relied upon'
                data = self.eeprom[self.eear]
                self.io[0x1D] = data
                self.eeprom_reads.append((self.cycles, self.pc, self.eear, data))
                self._eeprom_pending_stall += 4
            return
        super().write_io(address, value)

    def step(self):
        super().step()
        if self._eeprom_pending_stall:
            stalled = self._eeprom_pending_stall
            self._eeprom_pending_stall = 0
            self.eeprom_stall_cycles += stalled
            self.advance(stalled)
