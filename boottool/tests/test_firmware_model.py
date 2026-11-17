#!/usr/bin/env python3
"""Execute generated AVR words in the frozen bounded CPU model, offline only.

This is not a GNU build, Windows test, silicon test, or analog/power-loss proof.
The decoder reads the C generator's actual bytes, not source-level operations.
All seven historical CPU/SPM/UART model files remain byte-for-byte unchanged.

ConfiguredMCU explicitly generalizes only peripheral GPIO routing: the original
models assumed DE=PD2. The configured DE bit now controls the receiver gate,
TX assertions and DE timing; another GPIO (including PD2) may be the LED. UART
timing, FIFO, physical-frame delivery and CPU/SREG/SP/Flash execution remain
inherited. No executing register, PC, stack, flag or Flash value is repaired.
MCUCSR write-zero-clear and LED high-impedance reset behavior are explicit
peripheral assumptions, as in the frozen PolarityMCU. EEPROM-busy tests use
that frozen model's explicit fixed-cycle peripheral completion fixture.
"""
from __future__ import annotations

import argparse
import ctypes as C
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time

if not __debug__:
    raise SystemExit("Refusing optimized Python: instruction verification requires assertions (-O is unsafe).")

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SUPPORT = ROOT / "tests/support"
sys.path.insert(0, str(SUPPORT))

# These imports are immutable source snapshots. Their SHA-256 is verified
# before the test constructs an MCU or reads a generated instruction.
from discovery_model import DiscoveryImage
from eeprom_model import EEPROMMCU
from model_bus import BOOT, F_CPU, RAMEND, FE, BusMCU, crc8
from polarity_model import PolarityMCU

RATES = (9600, 19200, 38400, 57600, 115200, 230400, 460800)
PINS = tuple((port, bit) for port, bits in (("B", range(6)), ("C", range(6)), ("D", range(2, 8))) for bit in bits)
PORTS = {"B": (0x17, 0x18), "C": (0x14, 0x15), "D": (0x11, 0x12)}
IDENTITY = 0x123456


class Pin(C.Structure):
    _fields_ = [("port", C.c_char), ("bit", C.c_uint)]


class Config(C.Structure):
    _fields_ = [
        ("schema_version", C.c_uint), ("profile_name", C.c_char * 128),
        ("mcu", C.c_char * 16), ("bootloader_version", C.c_char * 80),
        ("template_source_sha256", C.c_char * 65), ("clock_type", C.c_char * 24),
        ("cpu_hz", C.c_uint32), ("clock_startup", C.c_char * 24),
        ("crystal_full_swing", C.c_int), ("supply_mv", C.c_uint), ("bod_mv", C.c_uint),
        ("rs485_baud", C.c_uint), ("de_enabled", C.c_int), ("de", Pin), ("led_enabled", C.c_int), ("led", Pin),
        ("led_active_level", C.c_uint), ("bus_address", C.c_uint), ("eesave", C.c_int),
        ("lfuse", C.c_uint), ("hfuse", C.c_uint), ("efuse", C.c_uint), ("lock", C.c_uint),
        ("board_confirmed", C.c_int), ("shared_isp_pins_confirmed", C.c_int),
        ("programmer", C.c_char * 24), ("programmer_port", C.c_char * 128),
        ("programmer_baud", C.c_uint), ("isp_sck_hz", C.c_uint),
        ("arduino_variant", C.c_char * 24), ("arduino_autoreset_disabled", C.c_int),
        ("usbasp_sck_mode", C.c_char * 16), ("clock_divider", C.c_uint),
    ]


class Error(C.Structure):
    _fields_ = [("message", C.c_char * 512)]


class Generated(C.Structure):
    _fields_ = [
        ("_flash_storage", C.c_uint8 * 32768), ("_eeprom_storage", C.c_uint8 * 1024),
        ("lfuse", C.c_uint8), ("hfuse", C.c_uint8), ("efuse", C.c_uint8), ("lock", C.c_uint8),
        ("device_id", C.c_uint32), ("identity_crc", C.c_uint8),
        ("boot_enable_address", C.c_uint16), ("factory_stub_word", C.c_uint16),
        ("code_bytes", C.c_uint), ("flash_sha256", C.c_char * 65),
        ("eeprom_sha256", C.c_char * 65),
        ("flash_bytes", C.c_uint), ("eeprom_bytes", C.c_uint),
        ("boot_start", C.c_uint), ("page_bytes", C.c_uint),
        ("info_address", C.c_uint), ("factory_stub_bytes", C.c_uint), ("boot_bytes", C.c_uint),
    ]

    @property
    def eeprom(self):
        return self._eeprom_storage[:self.eeprom_bytes]

    @property
    def flash(self):
        return self._flash_storage[:self.flash_bytes]


class Generator:
    def __init__(self, library):
        self.dll = C.CDLL(str(library.resolve()))
        self.dll.mat_config_defaults.argtypes = [C.POINTER(Config)]
        self.dll.mat_config_defaults.restype = None
        self.dll.mat_generate_image.argtypes = [C.POINTER(Config), C.c_uint32,
                                               C.POINTER(Generated), C.POINTER(Error)]
        self.dll.mat_generate_image.restype = C.c_int
        self.count = 0

    def make(self, *, rate=115200, de=("D", 2), led=("D", 3), active=1,
             identity=IDENTITY, bus_address=37):
        config, generated, error = Config(), Generated(), Error()
        self.dll.mat_config_defaults(C.byref(config))
        assert config.cpu_hz == F_CPU and config.mcu == b"atmega8l"
        config.rs485_baud = rate
        config.de = Pin(de[0].encode("ascii"), de[1])
        config.led_enabled = int(led is not None)
        if led is not None:
            config.led = Pin(led[0].encode("ascii"), led[1])
        config.led_active_level = active
        config.bus_address = bus_address
        ok = self.dll.mat_generate_image(C.byref(config), identity, C.byref(generated), C.byref(error))
        assert ok, error.message.decode("utf-8", "replace")
        assert generated.device_id == identity
        assert generated.identity_crc == crc8(identity.to_bytes(3, "little"))
        assert bytes(generated.flash_sha256).decode() == hashlib.sha256(bytes(generated.flash)).hexdigest()
        assert bytes(generated.eeprom_sha256).decode() == hashlib.sha256(bytes(generated.eeprom)).hexdigest()
        assert bytes(generated.flash[2:BOOT]) == b"\xff" * (BOOT - 2)
        assert bytes(generated.eeprom) == bytes([bus_address]) + b"\xff" * 511
        assert generated.code_bytes == (250 if led else 244)
        assert bytes(generated.flash[0x1ffa:]) == b"\xff" * 6
        if led is None:
            assert bytes(generated.flash[BOOT + 244:BOOT + 250]) == b"\xff" * 6
        self.count += 1
        return generated


def load_frozen_tools():
    spec = importlib.util.spec_from_file_location("mat_template_verifier", ROOT / "tools/prepare_templates.py")
    verifier = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(verifier)
    calibration, artifacts = verifier.verify_inputs()
    verifier.check_header()
    assert json.loads((ROOT / "refs/firmware-provenance.json").read_text(encoding="utf-8")) == verifier.manifest(calibration, artifacts)
    return verifier.load_encoder()


def decode_image(generated, encoder):
    """The source-independent binary decoder sees only PC and the raw word."""
    binary = bytes(generated.flash[BOOT:])
    profile = "led_PD3_high" if generated.code_bytes == 250 else "led_none"
    folder = ROOT / "refs/nometa_r3" / profile / "baud_115200"
    symbols = json.loads((folder / "symbol_addresses.json").read_text(encoding="utf-8"))
    code = {}
    for pc in (0, *range(BOOT, BOOT + generated.code_bytes, 2)):
        word = generated.flash[pc] | (generated.flash[pc + 1] << 8)
        code[pc] = encoder.base.decode(pc, word)
    assert code[0][0] == "rjmp" and (code[0][2] & 0x1fff) == symbols["boot_enable"]
    assert generated.boot_enable_address == symbols["boot_enable"]
    assert generated.factory_stub_word == int.from_bytes(bytes(generated.flash[:2]), "little")
    for pc, (op, _args, target) in code.items():
        if op in ("rjmp", "rcall") or op.startswith("br"):
            assert target is not None and (target & 0x1fff) in code, (pc, op, target)
        assert op not in ("sei", "reti", "jmp", "call", "lds", "sts")
    labels = ("select_id0", "select_id1", "select_id2", "select_crc")
    addresses = tuple(symbols[name] for name in labels)
    token = bytes(int(code[address][1][1], 0) for address in addresses)
    assert token == generated.device_id.to_bytes(3, "little") + bytes([generated.identity_crc])
    return DiscoveryImage(folder, binary, dict(enumerate(bytes(generated.flash))), code,
                          symbols, {pc: 2 for pc in code}, None, token, addresses)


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
        assert self.cycles == 0 and self.pc == BOOT
        self.r[1] = reset_r1

    @property
    def de_on(self):
        return bool(self.io[self.de_ddr_address] & self.de_mask and
                    self.io[self.de_port_address] & self.de_mask)

    @property
    def led_on(self):
        return bool(self.led_pin is not None and self.io[self.led_ddr_address] & self.led_mask
                    and bool(self.io[self.led_port_address] & self.led_mask) == bool(self.active_level))

    def read_io(self, address):
        if address == 0x10:
            if self.tied_receiver and self.de_on:
                assert self.io[0x12] & 1 and not self.io[0x11] & 1
                return 1
            # Physical wire read, without the frozen PD2-specific RO gate.
            return BusMCU.read_io(self, address)
        return super().read_io(address)

    def write_io(self, address, value):
        value &= 255
        old = self.io[address]
        if address == 0x34:
            self.trace.append((self.cycles, address, value))
            self.io[address] = old & value & 0x0f
            self.reset_flag_writes.append((self.cycles, self.current_pc, old, value, self.io[address]))
            return
        if address in (0x11, 0x12, 0x14, 0x15, 0x17, 0x18):
            before_de, before_led = self.de_on, self.led_on
            op, args, _ = self.instructions[self.current_pc]
            assert op in ("sbi", "cbi")
            decoded_address, bit = (int(item, 0) for item in args)
            assert decoded_address == address and 0 <= bit < 8
            assert value == (old | (1 << bit) if op == "sbi" else old & ~(1 << bit))
            if address in (0x11, 0x14, 0x17):
                if self.current_pc == BOOT + 2:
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
            assert value & ~0x18 == 0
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

    def step(self):
        self.current_pc = self.pc  # Diagnostic only; inherited core executes.
        super().step()


def initial_fixture(mcu, mailbox=0, reset_r1=0xa5):
    assert mcu.cycles == 0 and mcu.pc == BOOT
    mcu.ram[RAMEND - 1:RAMEND + 1] = mailbox.to_bytes(2, "little")
    assert mcu.r[1] == reset_r1


def accepted(mcu, *, rate, bus_address, flags):
    assert mcu.pc == mcu.image.symbols["select_start"]
    assert mcu.r[1] == 0 and mcu.r[18:20] == [0x8e, 0x18] and mcu.r[2] == flags
    assert not mcu.i and mcu.get_sp() == 0x8e and not mcu.stack
    assert mcu.io[0x34] == flags & 4 and mcu.ram[RAMEND] == 4
    assert mcu.uart_baud == rate and mcu.ucsrc == 0x86 and mcu.ubrrh == 0
    assert mcu.io[0x0a] == 0x18 and mcu.wd_period == F_CPU
    assert mcu.eeprom_reads[-1][2:] == (0, bus_address)
    assert not mcu.eeprom_write_attempts and not mcu.pending_spm
    assert not mcu.dirty_words and not mcu.rww_blocked and mcu.r[1] == 0
    assert not mcu.led_on and not mcu.tx


def ready(image, generated, *, rate, de=("D", 2), led=("D", 3), active=1,
          flags=2, seed=1, model=ConfiguredMCU):
    arguments = dict(flags=flags, seed=seed, stack_top=0x8e,
                     eeprom=bytes(generated.eeprom), eear_initial=0x1a5, reset_r1=0xa5)
    if model is ConfiguredMCU:
        arguments.update(de=de, led=led, active=active)
    else:
        assert de == ("D", 2)
        arguments.update(led_enabled=led is not None, led_port=led[0] if led else "D",
                         led_bit=led[1] if led else 3, active_level=active)
    mcu = model(image, **arguments)
    initial_fixture(mcu)
    mcu.run_until(lambda: mcu.pc == image.symbols["select_start"])
    accepted(mcu, rate=rate, bus_address=generated.eeprom[0], flags=flags)
    return mcu


def de_state(mcu):
    return mcu.de_on if isinstance(mcu, ConfiguredMCU) else bool(mcu.io[0x12] & 4)


def exchange(mcu, packet, response):
    before = len(mcu.tx)
    mcu.feed(bytes(packet))
    mcu.run_until(lambda: len(mcu.tx) >= before + len(response)
                  and mcu.pc == mcu.image.symbols["getch"] and not mcu.rx
                  and not mcu.scheduled_rx and not de_state(mcu))
    assert bytes(mcu.tx[before:]) == bytes(response)
    assert mcu.io[0x0a] == 0x18 and mcu.r[1] == 0 and mcu.r[18:20] == [0x8e, 0x18]
    assert not mcu.i and not mcu.rx_overruns and not mcu.partial_gate_frames
    assert not mcu.self_echo_received and mcu.self_echo_suppressed >= len(response)
    assert not mcu.pending_spm and not mcu.dirty_words


def select_sync(mcu):
    exchange(mcu, mcu.image.token + b"\x30\x20", b"\x20\x2e")


def park_packet(mcu, packet, expected=b"", errors=None):
    before = len(mcu.tx)
    parked_pcs = {mcu.image.symbols[name] for name in ("park_high", "park_low", "high_dispatch")}
    mcu.feed(bytes(packet), errors=errors)
    mcu.run_until(lambda: mcu.pc in parked_pcs and not mcu.io[0x0a] & 0x10 and not mcu.scheduled_rx
                  and not mcu.rx and not de_state(mcu) and not mcu.led_on)
    assert bytes(mcu.tx[before:]) == expected, (bytes(mcu.tx[before:]), expected, hex(mcu.pc), bytes(packet).hex())
    assert not mcu.spm_actions and not mcu.eeprom_write_attempts


def repeated_break(mcu):
    snapshots = len(mcu.eeprom_reads)
    until = mcu.break_signal()
    mcu.run_until(lambda: mcu.pc == mcu.image.symbols["select_start"]
                  and len(mcu.eeprom_reads) == snapshots + 1 and mcu.cycles >= until)
    assert not mcu.led_on and not de_state(mcu) and mcu.io[0x0a] == 0x18
    assert not mcu.pending_spm and not mcu.dirty_words and mcu.r[1] == 0
    assert mcu.get_sp() == 0x8e and not mcu.stack and not mcu.rx


def factory_tests(generator, encoder):
    count = handoffs = 0
    for rate in RATES:
        for active, enabled in ((0, True), (1, True), (1, False)):
            generated = generator.make(rate=rate, active=active, led=("D", 3) if enabled else None)
            image = decode_image(generated, encoder)
            for flags in range(16):
                for mailbox in (0x0000, 0xffd3, 0xffff):
                    for reset_r1 in (0, 0xa5):
                        mcu = PolarityMCU(image, flags=flags, seed=count, stack_top=0x8e,
                                          eeprom=bytes(generated.eeprom), eear_initial=count & 511,
                                          reset_r1=reset_r1, active_level=active, led_enabled=enabled)
                        initial_fixture(mcu, mailbox, reset_r1)
                        while mcu.pc != image.symbols["select_start"]:
                            if mcu.pc == 0:
                                handoffs += 1
                                assert mcu.r[18:20] == [0x8e, 0x18] and not mcu.i
                                assert mcu.io[0x3e] == 0 and mcu.io[0x0a] == 0
                                assert mcu.ubrrh == mcu.io[0x09] == 0 and mcu.ucsrc == 0x86
                                assert mcu.r[1] == reset_r1
                            mcu.step()
                            assert mcu.cycles < 300, "Unexpected blocking factory entry"
                        accepted(mcu, rate=rate, bus_address=37, flags=flags)
                        assert bytes(mcu.flash) == bytes(generated.flash)
                        assert mcu.minimum_sp >= 0x8c
                        count += 1
    assert count == 2016 and handoffs > 0
    print(f"PASS factory: {count} reset/mailbox/r1 cases; {handoffs} actual PC=0 trampoline executions in unchanged PolarityMCU.", flush=True)
    return count


def gpio_tests(generator, encoder):
    count = pd2_led = 0
    for de in PINS:
        choices = [(None, 1)] + [(led, active) for led in PINS if led != de for active in (0, 1)]
        for led, active in choices:
            bus_address = (count * 23) & 255
            generated = generator.make(de=de, led=led, active=active, bus_address=bus_address)
            image = decode_image(generated, encoder)
            mcu = ready(image, generated, rate=115200, de=de, led=led, active=active, seed=count)
            select_sync(mcu)
            assert mcu.led_on == (led is not None)
            exchange(mcu, b"\x03\x00\x40\x01\x20", bytes([0x20, bus_address, 0x2e]))
            assert bytes(mcu.flash) == bytes(generated.flash)
            assert len(mcu.eeprom_reads) == 1 and mcu.eeprom == bytes(generated.eeprom)
            assert mcu.minimum_sp >= 0x88
            park_packet(mcu, b"\x00")
            assert not mcu.led_on
            count += 1
            pd2_led += led == ("D", 2)
    assert count == 630 and pd2_led == 34
    print(f"PASS GPIO: {count} DE/LED/polarity executions on all 18 GPIOs; {pd2_led} LED=PD2 with DE elsewhere. SELECT, INFO, guard00, LED and TX/DE/FIFO timing.", flush=True)
    return count


def canonical_protocol_tests(generator, encoder):
    count = 0
    for rate in RATES:
        for active, led in ((0, ("D", 3)), (1, ("D", 3)), (1, None)):
            generated = generator.make(rate=rate, led=led, active=active, bus_address=(rate // 100) & 255)
            image = decode_image(generated, encoder)
            configured = ready(image, generated, rate=rate, led=led, active=active)
            frozen = ready(image, generated, rate=rate, led=led, active=active, model=PolarityMCU)
            for mcu in (configured, frozen):
                select_sync(mcu)
                exchange(mcu, b"\x03\x00\x40\x01\x20", bytes([0x20, generated.eeprom[0], 0x2e]))
                repeated_break(mcu)
                assert not mcu.led_on
                select_sync(mcu)
            assert (configured.cycles, configured.r, configured.io, configured.flash,
                    configured.tx, configured.ram, configured.get_sp()) == (
                        frozen.cycles, frozen.r, frozen.io, frozen.flash,
                        frozen.tx, frozen.ram, frozen.get_sp())
            assert configured.de_edges == frozen.de_edges
            assert configured.spm_events == frozen.spm_events
            count += 1
    assert count == 21
    print(f"PASS all baud/polarity profiles: {count} configured-vs-frozen complete state comparisons after SELECT, INFO, repeated BREAK and SELECT.", flush=True)
    return count


def discovery_packet(lower, upper, crc_xor=0xf8):
    def frame(identity, mode):
        raw = identity.to_bytes(3, "little")
        return raw + bytes([crc8(raw) ^ crc_xor, mode])
    return frame(upper, 0) + frame(lower, 1)


def protocol_guard_tests(generator, encoder):
    count = 0
    # Include PD2 as LED; old fixed-DE peripherals would misinterpret it.
    for rate in RATES:
        for led, active in ((None, 1), (("D", 2), 0), (("D", 2), 1)):
            generated = generator.make(rate=rate, de=("B", 0), led=led, active=active)
            image = decode_image(generated, encoder)
            cases = [(0, 0xffffff, 0xf8, b"\x01"),
                     (IDENTITY - 1, IDENTITY, 0, b"\x01"),
                     (IDENTITY, 0xffffff, 0xf8, b""),
                     (0, IDENTITY - 1, 0xf8, b"")]
            for lower, upper, xor, expected in cases:
                mcu = ready(image, generated, rate=rate, de=("B", 0), led=led, active=active)
                park_packet(mcu, discovery_packet(lower, upper, xor), expected)
                assert bytes(mcu.flash) == bytes(generated.flash) and not mcu.led_on
                count += 1
            for tail in (b"\x00", b"\x01", b"\x02\x00\x00\x3f", b"\x30\x21"):
                mcu = ready(image, generated, rate=rate, de=("B", 0), led=led, active=active)
                # Command00 is a hard guard in a selected command session.
                # A *first* threshold token followed by mode00 is instead
                # the upper Discovery frame, which correctly awaits lower.
                select_sync(mcu)
                park_packet(mcu, tail)
                assert bytes(mcu.flash) == bytes(generated.flash)
                count += 1
            bad_crc = image.token[:-1] + bytes([image.token[-1] ^ 1])
            mcu = ready(image, generated, rate=rate, de=("B", 0), led=led, active=active)
            park_packet(mcu, bad_crc + b"\x30")
            count += 1
            mcu = ready(image, generated, rate=rate, de=("B", 0), led=led, active=active)
            park_packet(mcu, image.token[:1], errors=[FE])
            count += 1
    assert count == 210
    print(f"PASS protocol guards: {count} generated-image cases across 7 baud x LED low/high/none: Discovery bounds/canonical CRC containment, commands00/01, short page, bad EOP/CRC and FE.", flush=True)
    return count


def flash_tests(generator, encoder):
    count = 0
    for de in (("B", 0), ("C", 5), ("D", 7)):
        for led, active in ((None, 1), (("D", 2), 0), (("D", 2), 1)):
            generated = generator.make(de=de, led=led, active=active)
            image = decode_image(generated, encoder)
            mcu = ready(image, generated, rate=115200, de=de, led=led, active=active)
            select_sync(mcu)
            boot_before = bytes(mcu.flash[BOOT:])
            for address in (0x0040, 0x17c0, 0x1800, 0x1ec0, 0x1f00, 0xffc0):
                payload = bytes((i * 29 + address // 64) & 255 for i in range(64))
                actions = len(mcu.spm_actions)
                exchange(mcu, bytes([2, address & 255, address >> 8, 64]) + payload + b"\x20", b"\x20\x2e")
                if address < BOOT:
                    assert bytes(mcu.flash[address:address + 64]) == payload
                    assert mcu.spm_actions[actions:] == [(3, address), (5, address)]
                    exchange(mcu, bytes([3, address & 255, address >> 8, 64, 0x20]), b"\x20" + payload + b"\x2e")
                else:
                    assert len(mcu.spm_actions) == actions, "Boot/out-of-range erase or write issued"
                assert bytes(mcu.flash[BOOT:]) == boot_before
                assert bytes(mcu.flash[:2]) == bytes(generated.flash[:2])
                assert not mcu.rww_blocked and mcu.r[1] == 0 and mcu.minimum_sp >= 0x88
                count += 1
            # The factory trampoline is ordinary application Flash. Replace
            # it only after other pages, then READ it from the Flash array.
            # Do not reset/jump to that newly written app: this executor's
            # instruction map is intentionally static, not a runtime decoder.
            first_page = bytes((i * 71 + 0x2f) & 255 for i in range(64))
            exchange(mcu, b"\x02\x00\x00\x40" + first_page + b"\x20", b"\x20\x2e")
            exchange(mcu, b"\x03\x00\x00\x40\x20", b"\x20" + first_page + b"\x2e")
            assert bytes(mcu.flash[:64]) == first_page
            assert bytes(mcu.flash[:2]) != bytes(generated.flash[:2])
            assert bytes(mcu.flash[BOOT:]) == boot_before and mcu.pc >= BOOT
            assert mcu.spm_actions[-2:] == [(3, 0), (5, 0)]
            count += 1
    assert count == 63
    print(f"PASS Flash: {count} page writes/guarded attempts on arbitrary DE ports and LED polarities; RWW/NRWW/readback/boot guard/stub integrity with unchanged strict SPM execution.", flush=True)
    return count


def readiness_tests(generator, encoder):
    count = 0
    for enabled, active in ((True, 0), (True, 1), (False, 1)):
        generated = generator.make(led=("D", 3) if enabled else None, active=active)
        image = decode_image(generated, encoder)
        for completion in (1, 500, 30000):
            mcu = PolarityMCU(image, flags=1, seed=count, stack_top=0x8e,
                              eeprom=bytes(generated.eeprom), reset_r1=0xa5,
                              led_enabled=enabled, active_level=active,
                              eewe_busy=True, eewe_clear_cycle=completion,
                              pending_eeprom_address=0, pending_eeprom_value=99)
            initial_fixture(mcu)
            mcu.run_until(lambda: mcu.pc == image.symbols["select_start"])
            assert mcu.eeprom_reads[-1][2:] == (0, 99)
            assert all(cycle >= completion for cycle, *_ in mcu.spm_events)
            assert all(cycle >= completion for cycle, *_ in mcu.eear_writes)
            assert not mcu.eewe_busy and len(mcu.eewe_completion_events) == 1
            assert not mcu.led_on and not mcu.i
            count += 1
    print(f"PASS readiness: {count} POR-to-factory entries wait for modeled EEPROM completion before SPM/EEAR and snapshot the committed byte.", flush=True)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, default=ROOT / "build/native/libmatboottool.so")
    args = parser.parse_args()
    started = time.monotonic()
    encoder = load_frozen_tools()
    generator = Generator(args.library)
    total = factory_tests(generator, encoder)
    total += gpio_tests(generator, encoder)
    total += canonical_protocol_tests(generator, encoder)
    total += protocol_guard_tests(generator, encoder)
    total += flash_tests(generator, encoder)
    total += readiness_tests(generator, encoder)
    from holdbreak_model import run_holdbreak_tests
    total += run_holdbreak_tests(sys.modules[__name__], generator, encoder)
    print(f"PASS bounded firmware model: {total} cases, {generator.count} independently decoded C images, {time.monotonic() - started:.2f}s. No hardware/file writes; not GNU/silicon/analog/power-loss qualification.")


if __name__ == "__main__":
    main()
