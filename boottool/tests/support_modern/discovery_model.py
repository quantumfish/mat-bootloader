from support_modern import geometry as g
"""Modern AVR bounded model derivative of the pinned ATmega16 executor.

Geometry (Flash, SRAM, page size, NRWW and EEPROM) comes from geometry.py.
Modern hardware reset initializes SP=RAMEND and WDTON enables the watchdog.
Peripheral addresses are translated by ../modern_model.py at executed accesses.
No real hardware, analog behavior, power-loss or silicon errata are qualified.
"""
"""ATmega16 temporary-page-buffer peripheral for real-instruction tests.

This module does not repair CPU registers, flags, stack, UART or Flash to make
a firmware path succeed. It replaces only the deliberately simplified SPM
peripheral in tests/model_base.py. The parameterized peripheral enforces these self-programming rules:

* Each temporary word may be filled only once until a buffer erase.
* Page erase preserves the buffer; page write, RWWSRE and reset erase it.
* Erase/write affect Flash at completion, not at command issue.
* SPMEN and PGERS/PGWRT remain asserted during erase/write.
* A short fill/RWW-enable completes with its SPM instruction; long RWW
  erase/write lets the CPU poll, whereas NRWW erase/write halts the CPU.
* Page loading also clears RWWSB. All instruction timing/flags/stack/UART
  execution are inherited, with SRAM-backed return addresses unchanged.

The source does not explicitly guarantee auto-clear of RWWSRE itself. The
default therefore conservatively leaves bit4 set after RWW-enable. A helper
which polls bit4 depends on an extra hardware assumption and can hang here.
`sticky_rwwsre=False` reproduces the prior model's optimistic assumption.

Only diagnostic shadow-call-stack bookkeeping is parameterized by stack_top:
it is discarded after an EXECUTED SP write restores that exact value. Actual
SRAM return addresses and hardware SP remain authoritative.

This is not silicon, analog, power-loss, EEPROM-overlap, lock-bit or errata
qualification. Delays are explicit synthetic test parameters, not a timing
specification. The actual application protection is tested without relying
on a lock-bit model: any issued boot-range erase/write is rejected.
"""
from bisect import bisect_left, bisect_right
from collections import deque
from dataclasses import dataclass
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'tests') not in sys.path:
    sys.path.insert(0, str(ROOT / 'tests'))

from .slow_model import SlowImage, SlowMCU, SlowBus, serial_lows
from .model_bus import F_CPU, FE, DOR, WatchdogReset




class DiscoveryImage(SlowImage):
    pass


@dataclass(frozen=True)
class PendingSPM:
    command: int
    address: int
    end: int
    data: bytes
    dirty_words: int


class StrictSPMCore(SlowMCU):
    def __init__(self, *args, stack_top=None, sticky_rwwsre=True,
                 erase_cycles=None, write_cycles=None, short_cycles=4, **kwargs):
        stack_top=g.RAMEND if stack_top is None else stack_top
        assert 0x100 <= stack_top <= g.RAMEND
        self.stack_top = stack_top
        self.sticky_rwwsre = sticky_rwwsre
        self.operation_cycles = {
            1: int(short_cycles), 17: int(short_cycles),
            3: int(F_CPU*.0045) if erase_cycles is None else int(erase_cycles),
            5: int(F_CPU*.0045) if write_cycles is None else int(write_cycles),
        }
        assert all(value >= 4 for value in self.operation_cycles.values())
        self.pending_spm = None
        self.spm_armed = False
        self.dirty_words = set()
        self.spm_completions = []
        self.spm_status_reads = []
        self.spm_buffer_erasures = []
        self.spm_helper_entries = 0
        self.spm_helper_returns = 0
        self.spm_busy_reads = 0
        self.spm_busy_return_attempts = 0
        self.last_helper_flags = None
        super().__init__(*args, **kwargs)
        self._ub_spm_pc = self.image.symbols.get('ub_spm')
        self._ub_ret_pc = self.image.symbols.get('ub_ret')
        self._zero_boundaries = {self.image.symbols.get(name) for name in
                                 ('getch','command_loop','park','select_start','putch')}
        # The inherited constructor initializes these to reset state. Assert
        # that contract; do not substitute a more convenient firmware state.
        assert self.get_sp() == g.RAMEND and not self.dirty_words
        assert self.spm_page == bytes([255])*g.PAGE_BYTES and self.io[0x37] == 0

    def _erase_buffer(self, reason, cycle):
        self.spm_buffer_erasures.append((cycle, reason, len(self.dirty_words)))
        self.spm_page[:] = bytes([255])*g.PAGE_BYTES
        self.dirty_words.clear()

    def _update_spm(self):
        pending = self.pending_spm
        if pending is not None and self.cycles >= pending.end:
            command, address = pending.command, pending.address
            page = address & ~(g.PAGE_BYTES-1)
            if command == 1:
                word = (address >> 1) & (g.PAGE_BYTES//2-1)
                assert word not in self.dirty_words, 'Temporary word filled twice without buffer erase'
                offset = word*2
                self.spm_page[offset:offset+2] = pending.data
                self.dirty_words.add(word)
            elif command == 3:
                self.flash[page:page+g.PAGE_BYTES] = bytes([255])*g.PAGE_BYTES
            elif command == 5:
                self.flash[page:page+g.PAGE_BYTES] = bytes(a & b for a,b in zip(self.flash[page:page+g.PAGE_BYTES], pending.data))
                self._erase_buffer('page_write', pending.end)
            elif command == 17:
                self.rww_blocked = False
                self._erase_buffer('rww_enable', pending.end)
            else:
                raise AssertionError(command)
            self.spm_completions.append((pending.end, command, address, pending.dirty_words))
            self.io[0x37] &= 0x80
            if command == 17 and self.sticky_rwwsre:
                self.io[0x37] |= 0x10
            self.pending_spm = None
        # This is the peripheral's four-clock command arming timeout, not a
        # firmware fixup. All qualified firmware uses adjacent OUT/SPM.
        if self.spm_armed and self.cycles > self.spm_window:
            self.io[0x37] &= 0x80
            self.spm_armed = False

    def advance(self, cycles):
        super().advance(cycles)
        self._update_spm()

    def read_io(self, address):
        if address != 0x37:
            return super().read_io(address)
        self._update_spm()
        value = (self.io[0x37] & 0x9f) | (0x40 if self.rww_blocked else 0)
        self.spm_status_reads.append((self.cycles, value))
        if self.pending_spm is not None:
            assert value & 1
            if self.pending_spm.command in (3,5):
                assert value & self.pending_spm.command == self.pending_spm.command
            self.spm_busy_reads += 1
        return value

    def write_io(self, address, value):
        self._update_spm()
        if address == 0x37:
            assert self.pending_spm is None, 'SPMCR rewritten before previous operation completed'
            assert value & 0x1f in self.operation_cycles, 'Unexpected SPM command/lock operation'
        super().write_io(address, value)
        if address == 0x37:
            self.io[address] &= 0x9f
            self.spm_armed = True
        if self.stack_top != g.RAMEND and address in (0x3d,0x3e) and self.get_sp() == self.stack_top:
            # Diagnostic metadata only. Physical return addresses are still
            # read from unchanged SRAM by StrictMCU RET.
            self.stack_resets.append((self.cycles,address,value,len(self.stack)))
            self.discarded_stack_frames += len(self.stack)
            self.stack.clear()

    def _spm_instruction(self):
        self._update_spm()
        assert self.pc >= g.BOOT, 'SPM execution outside boot section'
        assert not self.i, 'SPM timed sequence unexpectedly interruptible'
        assert self.pending_spm is None
        assert self.spm_armed and self.cycles <= self.spm_window, 'SPM four-cycle enable window violated'
        command = self.io[0x37] & 0x1f
        assert command in self.operation_cycles
        address = self.pointer('Z')
        page = address & ~(g.PAGE_BYTES-1)
        if command in (3,5):
            assert 0 <= page < g.BOOT, 'Boot/out-of-range Flash erase/write attempted'
            if command == 5:
                assert address & (g.PAGE_BYTES-1) == 0, 'Page-write low address bits must be zero'
            self.spm_actions.append((command,page))
            if page < g.NRWW_START:
                self.rww_blocked = True
        elif command == 1:
            assert ((address >> 1) & (g.PAGE_BYTES//2-1)) not in self.dirty_words, 'Temporary word filled twice without buffer erase'
            self.rww_blocked = False  # Explicit AVR page-load side effect.
        self.spm_events.append((self.cycles,command,address))
        data = bytes(self.r[:2]) if command == 1 else bytes(self.spm_page) if command == 5 else b''
        delay = self.operation_cycles[command]
        self.spm_end = self.cycles + delay
        self.pending_spm = PendingSPM(command,address,self.spm_end,data,len(self.dirty_words))
        self.spm_armed = False
        self.pc = (self.pc+self.widths[self.pc]) & (g.FLASH_BYTES-1)
        # Short commands finish with SPM. NRWW erase/write also stalls the
        # core; only RWW erase/write exposes an asynchronous polling interval.
        self.advance(delay if command in (1,17) or page >= g.NRWW_START else 4)

    def step(self):
        self._update_spm()
        if self.pc == self._ub_spm_pc:
            assert self.r[24] in self.operation_cycles
            self.spm_helper_entries += 1
            self.last_helper_flags = (self.c,self.t)
        if self.pc == self._ub_ret_pc:
            if self.pending_spm is not None:
                self.spm_busy_return_attempts += 1
            assert self.pending_spm is None, 'SPM helper returned while hardware operation was busy'
            assert self.r[1] == 0, 'SPM return violates the zero-register contract'
            if self.last_helper_flags is not None:
                assert (self.c,self.t) == self.last_helper_flags, 'SPM helper changed Carry or T'
            self.spm_helper_returns += 1
            self.last_helper_flags = None
        if self.pc in self._zero_boundaries:
            assert self.r[1] == 0, 'Nonzero r1 escaped into a receive/control/transmit boundary'
        if self.instructions[self.pc][0] == 'spm':
            self._spm_instruction()
        else:
            super().step()


@dataclass(frozen=True)
class IncomingFrame:
    end: int
    sequence: int
    byte: int
    error: int
    start: int
    bit_cycles: int
    source: str
    self_echo: bool

    def __getitem__(self, index):
        # Retain the old tests' event[0] deadline and first three fields.
        return (self.end,self.byte,self.error,self.start,self.bit_cycles,self.sequence)[index]


class DiscoveryMCU(StrictSPMCore):
    """Actual UART RXEN plus an independent physical DE-/RE receiver gate.

    Start-disabled frames cannot become the original byte merely because
    DE falls before their nominal end. If re-enable exposes a LOW tail that
    could start a new misaligned UART frame, the default model stops with an
    explicit unsupported-partial-gating assertion. It does not silently bless
    that stimulus. For a frame whose start was observed, DE can force later
    known data/stop samples HIGH; this is modeled, not replaced by the original
    supplied byte. Sampling is ideal mid-bit 8N1, not AVR oversampling/analog
    qualification. Arbitration of electrically contending drivers is excluded.
    """
    def __init__(self, *args, tied_receiver=True, strict_partial_gating=True,
                 self_echo=True, **kwargs):
        self.tied_receiver = bool(tied_receiver)
        self.strict_partial_gating = bool(strict_partial_gating)
        self.self_echo = bool(self_echo)
        self._rxen_history = [(0,False)]
        self._de_history = [(0,False)]
        self._rx_sequence = 0
        self.suppressed_rx_frames = 0
        self.software_suppressed_frames = 0
        self.physically_suppressed_frames = 0
        self.self_echo_suppressed = 0
        self.self_echo_received = 0
        self.partial_gate_frames = 0
        self.forced_high_frames = 0
        self.frame_gate_log = []
        self.mailbox_consume_events = []
        self.stack_write_events = []
        super().__init__(*args, **kwargs)

    @staticmethod
    def _history_at(history, cycle):
        return history[bisect_right(history,(cycle,2))-1][1]

    @staticmethod
    def _history_changes(history, start, end):
        first = bisect_right(history,(start,2))
        last = bisect_left(history,(end,-1))
        return history[first:last]

    def _record_gate(self, history, value):
        value = bool(value)
        if history[-1][1] == value:
            return
        if history[-1][0] == self.cycles:
            history[-1] = (self.cycles,value)
        else:
            history.append((self.cycles,value))

    def _physical_gate_at(self, cycle):
        return not self.tied_receiver or not self._history_at(self._de_history,cycle)

    def _enabled_at(self, cycle):
        return self._history_at(self._rxen_history,cycle) and self._physical_gate_at(cycle)

    def read_io(self, address):
        if address == 0x10 and self.tied_receiver and self.io[0x12]&4:
            # A disabled transceiver RO is high-impedance. This board contract
            # requires PD0 input + its pull-up, established by actual firmware.
            assert not self.io[0x11]&1 and self.io[0x12]&1, 'Disabled RO lacks the configured RXD pull-up'
            return 1
        return super().read_io(address)

    def write_data(self, address, value):
        if address == g.RAMEND and value == 0:
            self.mailbox_consume_events.append((self.cycles,self.pc,address,value))
        super().write_data(address,value)

    def push_byte(self, value):
        self.stack_write_events.append((self.cycles,self.pc,self.get_sp(),value&255))
        super().push_byte(value)

    def write_io(self, address, value):
        if address == 0x0c:
            # This is the modeled UDR write itself, not a temporary edit of
            # RXEN to get around the historical model's software-gate assert.
            self._update_spm()
            self.trace.append((self.cycles,address,value))
            assert self.udre, 'UDR written with transmit buffer full'
            assert self.io[0x0a]&8, 'UDR written while TXEN is disabled'
            assert self.io[0x12]&4, 'UDR written without DE'
            assert not self.txc, 'Stale TXC not cleared'
            assert self.tx_done is None or self.cycles >= self.tx_done
            if self.tied_receiver:
                assert self.io[0x12]&1 and not self.io[0x11]&1, 'High-impedance RO requires RXD pull-up'
            bit = self.uart_bit_cycles
            self.udre = False
            self.udre_at = self.cycles+1+((self.uart_phase-self.cycles-1)%bit)
            self.tx_done = self.udre_at+self.uart_frame_cycles
            self.tx_complete_delivered = False
            self.tx.append(value)
            self.tx_bit_periods.append(bit)
            if self.bus is not None:
                self.bus.transmit(self,value,self.udre_at,self.tx_done)
            elif self.self_echo:
                self.queue_frame(value,self.udre_at,source=self)
            return
        super().write_io(address,value)
        if address == 0x0a:
            self._record_gate(self._rxen_history,bool(value&0x10))
        elif address == 0x12:
            # External receiver disable changes RO only. Never clear FIFO,
            # scheduled frames, FE or DOR here.
            self._record_gate(self._de_history,bool(value&4))

    def queue_frame(self, byte, start, error=0, physical=True, source=None):
        bit = self.uart_bit_cycles
        if physical:
            self.add_lows(serial_lows(byte,start,bit,bad_stop=bool(error&FE)))
        self._rx_sequence += 1
        name = ('host' if source is None else
                'self' if source is self else f'node{getattr(source,"bus_name", "?")}')
        frame = IncomingFrame(start+10*bit,self._rx_sequence,byte&255,error&0x1c,
                              start,bit,name,source is self)
        self.scheduled_rx.append(frame)
        self.scheduled_rx = deque(sorted(self.scheduled_rx,key=lambda item:(item.end,item.sequence)))

    def _late_restart_possible(self, frame):
        # A frame whose original start was invisible/cancelled may expose a
        # LOW tail when RX re-enables. Such a new shifted frame is outside the
        # known-frame fixture; flag it rather than fabricate a clean byte.
        changes = self._history_changes(self._rxen_history,frame.start,frame.end)
        changes += self._history_changes(self._de_history,frame.start,frame.end) if self.tied_receiver else []
        enable_times = [cycle for cycle,_ in changes if self._enabled_at(cycle)]
        if not enable_times:
            return False
        for low, high in serial_lows(frame.byte,frame.start,frame.bit_cycles,
                                      bad_stop=bool(frame.error&FE)):
            boundaries = {low,high}
            boundaries.update(cycle for cycle,_ in changes if low < cycle < high)
            points = sorted(boundaries)
            for left,right in zip(points,points[1:]):
                if left < right and any(enable <= left for enable in enable_times) and self._enabled_at(left):
                    return True
        return False

    def _deliver_frame(self, frame):
        rx_at_start = self._history_at(self._rxen_history,frame.start)
        rx_changes = self._history_changes(self._rxen_history,frame.start,frame.end)
        software_cancel = not rx_at_start or any(not value for _,value in rx_changes)
        physical_start_blocked = not self._physical_gate_at(frame.start)
        if software_cancel or physical_start_blocked:
            if self._late_restart_possible(frame):
                self.partial_gate_frames += 1
                if self.strict_partial_gating:
                    raise AssertionError('Receiver re-enabled into LOW frame tail: bit-level restart is not qualified')
            self.suppressed_rx_frames += 1
            self.discarded_rx += 1
            self.software_suppressed_frames += int(software_cancel)
            self.physically_suppressed_frames += int(physical_start_blocked)
            self.self_echo_suppressed += int(frame.self_echo)
            self.frame_gate_log.append((frame.start,frame.end,frame.source,'suppressed'))
            return
        byte = 0
        forced = False
        for bit in range(8):
            sample = frame.start+((3+2*bit)*frame.bit_cycles)//2
            original = (frame.byte>>bit)&1
            sampled = original if self._physical_gate_at(sample) else 1
            forced |= sampled != original
            byte |= sampled<<bit
        stop = frame.start+(19*frame.bit_cycles)//2
        error = frame.error
        if not self._physical_gate_at(stop):
            forced |= bool(error&FE)
            error &= ~FE
        if forced:
            self.partial_gate_frames += 1
            self.forced_high_frames += 1
        if len(self.rx) >= 2:
            self.rx_overruns += 1
            previous,flags = self.rx[-1]
            self.rx[-1] = (previous,flags|DOR)
        else:
            self.rx.append((byte,error))
            self.received_frames += 1
            self.self_echo_received += int(frame.self_echo)
        self.frame_gate_log.append((frame.start,frame.end,frame.source,'forced_high' if forced else 'received'))

    def advance(self, cycles):
        # Intentionally do not call BusMCU.advance: it delivers decoded RX
        # solely from RXEN at the end of a frame and has no physical /RE gate.
        self.cycles += cycles
        self.update_wire()
        if self.udre_at is not None and self.cycles >= self.udre_at:
            self.udre = True
        if self.tx_done is not None and self.cycles >= self.tx_done and not self.tx_complete_delivered:
            self.txc = True
            self.tx_complete_delivered = True
        while self.scheduled_rx and self.scheduled_rx[0].end <= self.cycles:
            self._deliver_frame(self.scheduled_rx.popleft())
        if self.cycles-self.last_wdr >= self.wd_period:
            self.wd_reset = True
            raise WatchdogReset()
        self._update_spm()


class DiscoveryBus(SlowBus):
    def transmit(self, source, byte, start, end):
        self.outputs.append((end,source.bus_name,byte))
        for node in self.nodes:
            assert node.uart_bit_cycles == source.uart_bit_cycles, 'Mixed baud bus is not supported'
            node.queue_frame(byte,start,source=source)
