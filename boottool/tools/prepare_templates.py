#!/usr/bin/env python3
"""Reproduce pinned historical inputs and the current guard24 r3 source.

The unmodified limited encoder first reproduces seven preserved GNU SW248
binaries and all 21 historical guard24 r1 images. It then assembles the authored
firmware/guard24_hold.S, independently decodes every instruction, verifies the
exact two-instruction source delta, and checks all 21 r3 fixtures, both complete
C templates/descriptors and their provenance. This is NOT a GNU AVR build,
Windows execution, silicon qualification, or a complete AVR preprocessor.

Default/--check and --emit-* are read-only. --write-generated explicitly writes
only refs/nometa_r3 fixtures, src/templates.h and firmware-provenance.json;
it never changes refs/original, the frozen encoder, models, or current source.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys

if not __debug__:
    raise SystemExit("Refusing optimized Python: template verification requires assertions (-O is unsafe).")

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "refs/original"
GUARD = FROZEN / "experiments/guard24_combined"
CURRENT = ROOT / "refs/nometa_r3"
CURRENT_SOURCE = ROOT / "firmware/guard24_hold.S"
BOOT_VERSION = "mat-guard24-discovery01-id24-256-r3-nometa"
SOURCE_SHA = "f46af566ff4102b97a67fd3b41c1a1197fd59856c264607f33cfd6bf865caa9e"
ORIGINAL_SOURCE_SHA = "3fe5dcf53d611cfcbe27b275fafc5587d778ed53812481d7177535f4e5a85910"
PROFILES = ((True, 1, "led_PD3_high"), (True, 0, "led_PD3_low"), (False, 1, "led_none"))
RATES = (9600, 19200, 38400, 57600, 115200, 230400, 460800)
PINNED = {
    "refs/original/experiments/guard24_combined/bus256_info_led.S": ORIGINAL_SOURCE_SHA,
    "refs/original/experiments/guard24_combined/assemble_local.py": "c423f6836e301efb52501d14008c7739a0cc2e0b7702241acb3875c20c03370a",
    "refs/original/experiments/info256_combined/assemble_local.py": "7c6c6d2c1a661beb85f2be6a36d653ef9cd0f734d7f5f611e2b8c853a610cb2b",
    "refs/original/experiments/discovery_ultra_audit/rolling_rx248.S": "402d9d1ae8479f1f4a9167463827cf18d8e66273400002422470a88b9a385698",
    "tests/support/model_base.py": "d4f0ebda6efaf42a797afd044e4168a9c99bda959d3d89a4624eed3761c52fea",
    "tests/support/model_strict.py": "fa76ad8c8fd435fad2fa0978a5f9819b9b24007b41533ae661b66ab0b95db67e",
    "tests/support/model_bus.py": "350a0b76b1934e07e00baad4f4fcf0c9cb16c35e505f259b0f1c77d6d5443b27",
    "tests/support/slow_model.py": "265af17f4b3744fb75b8dab76d58c06cdac9a88ba2092831aa4f47e0a3d23bd4",
    "tests/support/discovery_model.py": "024ee67ca58c4e73d81bc03a977845b21e012c9ee40b03f08ef076fe3e825630",
    "tests/support/eeprom_model.py": "3b287e4c4826433a01997e78f84189b627b496f42dcc57c4acbda25d234096e7",
    "tests/support/polarity_model.py": "a7a1aecc6c196fa11e65700ee03be4f822ffcf30ffbe81eb763443ff59b2419a",
}
ORIGINAL_BASES = {
    "led": {"profile": "led_PD3_high", "code_bytes": 250, "boot_enable": 7992,
            "sha256": "b0e2f9dfdb624d430318f71f249d36c1a6559da362d2b13a1d518cf2463d59d5",
            "baud_offset": 58, "id_offsets": [84, 86, 88, 104],
            "de_offsets": [2, 212, 222], "led_offsets": [40, 110, 112]},
    "none": {"profile": "led_none", "code_bytes": 244, "boot_enable": 7990,
             "sha256": "f3092aa6f21bb8e5b13f7e76cc110a07edbf29c0069e902e62644a9c4c1ca407",
             "baud_offset": 56, "id_offsets": [82, 84, 86, 102],
             "de_offsets": [2, 206, 216], "led_offsets": []},
}
BASES = {
    "led": {"profile": "led_PD3_high", "code_bytes": 250, "boot_enable": 7990,
            "sha256": "63082ea9971f61461f71f0b7f83d07b06bac38c871c2127600c59decbb490490",
            "baud_offset": 56, "id_offsets": [84, 86, 88, 104],
            "de_offsets": [2, 212, 222], "led_offsets": [38, 110, 112]},
    "none": {"profile": "led_none", "code_bytes": 244, "boot_enable": 7988,
             "sha256": "19f5c6579256dd672cf59431af3518858152491c441f7eadd8b0477d79778f2b",
             "baud_offset": 54, "id_offsets": [82, 84, 86, 102],
             "de_offsets": [2, 206, 216], "led_offsets": []},
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load_encoder():
    for path, expected in PINNED.items():
        actual = sha((ROOT / path).read_bytes())
        if actual != expected:
            raise ValueError(f"frozen source/model hash mismatch: {path}")
    if sha(CURRENT_SOURCE.read_bytes()) != SOURCE_SHA:
        raise ValueError("current firmware source hash mismatch: firmware/guard24_hold.S")
    spec = importlib.util.spec_from_file_location("mat_frozen_guard24_encoder", GUARD / "assemble_local.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def current_encoder():
    """Adapt only the data tail and linker wrap symbol; frozen encoder stays intact."""
    encoder = load_encoder()
    parse = encoder.parse_source
    def parse_current(*args, **kwargs):
        names, symbols, instructions, size = parse(*args, **kwargs)
        names["mat_application_wrap"] = symbols["mat_application_wrap"] = 0x2000
        return names, symbols, instructions, size
    encoder.parse_source = parse_current
    assemble = encoder.assemble
    def assemble_current(*args, **kwargs):
        binary, symbols, code, size = assemble(*args, **kwargs)
        symbols.pop("urboot_version", None)
        return binary[:250] + b"\xff" * 6, symbols, code, size
    encoder.assemble = assemble_current
    return encoder


def verify_originals(encoder, calibration):
    """Calibration is historical evidence, not a claim of a new GNU build."""
    assert tuple(encoder.RATES) == RATES
    artifacts = []
    for enabled, active, profile in PROFILES:
        for rate in encoder.RATES:
            binary, symbols, _code, size = encoder.assemble(rate=rate, led_enabled=enabled, active_level=active)
            folder = GUARD / "build_local" / profile / f"baud_{rate}"
            record = json.loads((folder / "build.json").read_text(encoding="utf-8"))
            assert binary == (folder / "program.bin").read_bytes(), (profile, rate, "binary")
            assert symbols == json.loads((folder / "symbol_addresses.json").read_text(encoding="utf-8")), (profile, rate, "symbols")
            assert record["source_sha256"] == ORIGINAL_SOURCE_SHA
            assert record["encoder_sha256"] == PINNED["refs/original/experiments/guard24_combined/assemble_local.py"]
            assert record["base_encoder_sha256"] == PINNED["refs/original/experiments/info256_combined/assemble_local.py"]
            assert record["calibration"] == calibration
            assert record["baud"] == rate and record["led_enabled"] == enabled and record["active_level"] == active
            assert record["gnu_toolchain_assembled"] is False and record["hardware_access"] is False
            assert record["binary_sha256"] == sha(binary)
            assert record["code_bytes"] == size == (250 if enabled else 244)
            assert len(binary) == 256 and binary[250:] == bytes.fromhex("04 00 08 95 00 40")
            artifacts.append({"profile": profile, "baud": rate, "sha256": sha(binary)})
    for name, descriptor in ORIGINAL_BASES.items():
        folder = GUARD / "build_local" / descriptor["profile"] / "baud_115200"
        binary = (folder / "program.bin").read_bytes()
        symbols = json.loads((folder / "symbol_addresses.json").read_text(encoding="utf-8"))
        assert sha(binary) == descriptor["sha256"], name
        assert symbols["boot_enable"] == descriptor["boot_enable"]
        assert symbols["uart_baud_value"] - 0x1f00 == descriptor["baud_offset"]
        assert [symbols[label] - 0x1f00 for label in ("select_id0", "select_id1", "select_id2", "select_crc")] == descriptor["id_offsets"]
        assert [2, symbols["putch"] + 2 - 0x1f00, symbols["tx_wait"] + 4 - 0x1f00] == descriptor["de_offsets"]
    return artifacts


def verify_current_contract(encoder, binary, symbols, code, size, rate, enabled, active):
    """Constrain the authored revision to the two approved instruction edits."""
    _names, old_symbols, old_instructions, old_size = encoder.parse_source(
        encoder.SOURCE, rate, active_level=active, led_enabled=enabled)
    _names, new_symbols, new_instructions, new_size = encoder.parse_source(
        CURRENT_SOURCE, rate, active_level=active, led_enabled=enabled)
    expected = []
    removed, added = 0, 0
    for pc, op, args in old_instructions:
        if pc == old_symbols["mailbox_done"]:
            assert (op, args) == ("sbrc", ["r2", "PORF"])
            removed += 1
            continue
        if pc == old_symbols["break_wait_release"]:
            assert (op, args) == ("sbis", ["IO(EECR)", "EEWE"])
            expected.append(("wdr", []))
            added += 1
        expected.append((op, args))
    assert removed == added == 1
    expected = [(op, ["mat_application_wrap"] if op=="rjmp" and args==["urboot_version+6"] else args) for op,args in expected]
    assert expected == [(op, args) for _pc, op, args in new_instructions]
    new_symbols.pop("urboot_version", None)
    assert new_symbols == symbols and size == new_size == old_size == (250 if enabled else 244)
    assert len(binary) == 256 and binary[size:250] == b"\xff" * (250 - size)
    assert binary[250:] == b"\xff" * 6
    assert symbols["mat_application_wrap"] == 0x2000
    assert symbols["boot_enable"] == (0x1f36 if enabled else 0x1f34)
    assert symbols["uart_baud_value"] == old_symbols["uart_baud_value"] - 2
    assert symbols["select_start"] == old_symbols["select_start"]
    assert symbols["led_selected_off"] == old_symbols["led_selected_off"] - 2
    assert code[symbols["mailbox_done"]][0] == "rjmp"
    assert code[symbols["mailbox_done"]][2] == symbols["park_high"]
    assert code[symbols["break_wait_release"]][:2] == ("wdr", [])
    assert code[symbols["park_low"] + 4][:2] == ("wdr", [])
    assert code[symbols["frame_error_abort"] + 2][:2] == ("wdr", [])
    assert sum(op == "wdr" for op, _args, _target in code.values()) == 3
    # The decoder sees binary words, not symbolic source operands. Verify every
    # target after ATmega8's 12-bit WORD-PC wrap; address zero is the app entry.
    for pc, (op, args, target) in code.items():
        assert op not in ("sei", "reti", "jmp", "call", "lds", "sts")
        if op in ("rjmp", "rcall") or op.startswith("br"):
            assert target is not None and not target & 1
            assert target & 0x1fff in set(code) | {0}, (pc, op, target)
        else:
            assert encoder.base.encode(pc, op, args, {}) == int.from_bytes(binary[pc - 0x1f00:pc - 0x1f00 + 2], "little")


def build_current(encoder, calibration):
    builds = []
    for enabled, active, profile in PROFILES:
        for rate in encoder.RATES:
            binary, symbols, code, size = encoder.assemble(
                path=CURRENT_SOURCE, rate=rate, led_enabled=enabled, active_level=active)
            verify_current_contract(encoder, binary, symbols, code, size, rate, enabled, active)
            record = {
                "profile": profile, "bootloader_version": BOOT_VERSION,
                "generation": "local_limited_AVR_encoder_and_binary_decoder_NOT_GNU",
                "gnu_toolchain_assembled": False, "hardware_access": False, "hardware_qualified": False,
                "source_path": "firmware/guard24_hold.S", "source_sha256": SOURCE_SHA,
                "original_source_sha256": ORIGINAL_SOURCE_SHA,
                "encoder_sha256": PINNED["refs/original/experiments/guard24_combined/assemble_local.py"],
                "base_encoder_sha256": PINNED["refs/original/experiments/info256_combined/assemble_local.py"],
                "calibration": calibration,
                "code_bytes": size, "metadata_bytes": 0, "occupied_bytes": size, "free_bytes": 256 - size,
                "baud": rate, "identity": "123456", "identity_bits": 24, "binary_sha256": sha(binary),
                "led_port": "D", "led_bit": 3, "active_level": active, "led_enabled": enabled,
                "boot_enable": symbols["boot_enable"],
                "factory_stub_word": "CF9A" if enabled else "CF99",
                "eeprom_entry": "EEWE=0 AND RX high before any SPMCR/EEAR/EERE; WDR makes this wait unbounded",
                "reset_policy": "EXTRF or valid WDRF/mailbox accepts directly; every remaining reset samples BREAK; HIGH hands off immediately",
                "break_policy": "22000-cycle continuous LOW qualification; WDR retained in park_low and added at break_wait_release; no hold deadline",
                "command_watchdog": "Unchanged nominal one-second watchdog after release/readiness; valid RX feeds it, idle/high PARK does not",
                "new_internal_ABI": ["consumed mailbox high04", "MCUCSR retains prior BORF", "r1 unspecified on direct application handoff"],
                "wire_profile": "24-bit IDs and thresholds; 5-byte frames modes00/01 presence01; hard guard; host bound CRC xor F8; NOT 32-bit compatible",
                "led_reset_contract": "reset high-Z is off for direct resistor+LED or board-provided inactive bias",
            }
            builds.append({"folder": CURRENT / profile / f"baud_{rate}", "binary": binary,
                           "symbols": symbols, "record": record,
                           "artifact": {"profile": profile, "baud": rate, "sha256": sha(binary)}})
    for name, descriptor in BASES.items():
        build = next(row for row in builds if row["record"]["profile"] == descriptor["profile"] and row["record"]["baud"] == 115200)
        symbols = build["symbols"]
        assert sha(build["binary"]) == descriptor["sha256"], name
        assert build["record"]["code_bytes"] == descriptor["code_bytes"]
        assert symbols["boot_enable"] == descriptor["boot_enable"]
        assert symbols["uart_baud_value"] - 0x1f00 == descriptor["baud_offset"]
        assert [symbols[label] - 0x1f00 for label in ("select_id0", "select_id1", "select_id2", "select_crc")] == descriptor["id_offsets"]
        assert [2, symbols["putch"] + 2 - 0x1f00, symbols["tx_wait"] + 4 - 0x1f00] == descriptor["de_offsets"]
        if name == "led":
            assert [symbols[label] - 0x1f00 for label in ("led_selected_off", "led_selected_on", "led_ddr_enable")] == descriptor["led_offsets"]
    # Compare complete installed boot blocks, not just symbol offsets: only
    # the six non-executable trailer bytes may differ from archived r2.
    for build in builds:
        old = ROOT / "refs/holdbreak_r2" / build["record"]["profile"] / f'baud_{build["record"]["baud"]}' / "program.bin"
        assert build["binary"][:250] == old.read_bytes()[:250]
        assert build["binary"][250:] == b"\xff" * 6
    return builds


def prepare():
    encoder = load_encoder()
    calibration = encoder.calibrate()
    verify_originals(encoder, calibration)
    return calibration, build_current(current_encoder(), calibration)


def check_fixtures(builds):
    for build in builds:
        folder = build["folder"]
        assert (folder / "program.bin").read_bytes() == build["binary"], (folder, "binary")
        assert json.loads((folder / "symbol_addresses.json").read_text(encoding="utf-8")) == build["symbols"], (folder, "symbols")
        assert json.loads((folder / "build.json").read_text(encoding="utf-8")) == build["record"], (folder, "build record")


def verify_inputs():
    calibration, builds = prepare()
    check_fixtures(builds)
    return calibration, [build["artifact"] for build in builds]


def manifest(calibration, artifacts):
    originals = []
    for _enabled, _active, profile in PROFILES:
        for rate in RATES:
            record = json.loads((GUARD / "build_local" / profile / f"baud_{rate}" / "build.json").read_text(encoding="utf-8"))
            originals.append({"profile": profile, "baud": rate, "sha256": record["binary_sha256"]})
    return {
        "bootloader_version": BOOT_VERSION,
        "source_sha256": SOURCE_SHA,
        "source_path": "firmware/guard24_hold.S",
        "new_gnu_avr_build": False,
        "hardware_access": False,
        "hardware_qualified": False,
        "baseline_origin": "r3 preserves every r2 executable word; its former six-byte urclock tail is erased padding. Frozen limited encoder plus explicit data/symbol adapter; independent GNU verification is separate.",
        "r3_tail_delta": {"from": "040008950040", "to": "ffffffffffff", "range": "1FFA..1FFF", "executable_words_changed": 0, "legacy_source": "firmware/guard24_hold_m8_r2.S"},
        "original_source_sha256": ORIGINAL_SOURCE_SHA,
        "immutable_inputs": PINNED,
        "historical_templates": ORIGINAL_BASES,
        "templates": BASES,
        "gnu_calibration": calibration,
        "reproduced_guard24_images": originals,
        "current_guard24_r3_images": artifacts,
        "r2_instruction_delta": {
            "removed": "sbrc r2,PORF at mailbox_done; remaining resets now unconditionally enter park_high",
            "added": "wdr as the first instruction at break_wait_release",
            "verified": "For all 21 profiles, the full parsed instruction stream equals r1 with exactly these two edits; every decoded branch target is validated.",
            "size": "Dedicated LED: 250 code + 6 FF padding. No LED: 244 code + 12 FF padding. Both images exactly 256 bytes; no urclock metadata.",
            "unchanged": "park_low WDR, 22000-cycle continuous-LOW qualification, getch WDR, selected-session timeouts, Discovery01/SELECT separation, Flash guards, EEPROM access ordering",
            "tradeoffs": "BREAK admission also applies after non-mailbox WDT and BOR resets; a hypothetical permanently busy EEWE now waits indefinitely instead of timing out.",
        },
        "patch_policy": {
            "id": "Three little-endian SUBI/SBCI immediates and canonical CRC8 poly07 init00 immediate; IDs 000000/FFFFFF forbidden.",
            "baud": "One LDI immediate, normal 8N1 UART, F_CPU7372800 and seven exact divisors only.",
            "de": "Three SBI/CBI I/O-address/bit operands only; one instruction each; hardware reset latch LOW is retained.",
            "led": "Three dedicated GPIO instructions: off/on opcode polarity plus GPIO operands, DDR enable GPIO operands.",
            "integrity": "Pinned r3 full-image SHA256 before patch; exact expected opcode words/masks; per-bit change whitelist and normalized full-image SHA256 after patch.",
            "factory_stub": "ATmega8 12-bit WORD-PC RJMP at byte0 to the exact r2 boot_enable; CF9A with dedicated LED (1F36), CF99 without (1F34). Not a general running-application API.",
        },
        "memory_contract": {
            "flash_bytes": 8192, "boot_start": 7936, "boot_bytes": 256,
            "application": "Only factory RJMP bytes 0000/0001; all 0002..1EFF are FF.",
            "eeprom": "512 bytes, only address000 contains configured bus-address byte; all001..1FF are FF.",
            "lock_byte": 239, "effective_lock_mask": 63, "effective_lock_value": 47,
        },
        "fuse_policy": {
            "primary_source": "https://ww1.microchip.com/downloads/en/DeviceDoc/Atmel-2486-8-bit-AVR-microcontroller-ATmega8_L_datasheet.pdf",
            "tables": [4, 5, 12, 15, 82, 85, 86, 87, 88],
            "external_crystal": "7372800 Hz; CKSEL1111, SUT11, preset16k_65ms; CKOPT controlled by explicit full_swing.",
            "external_clock": "7372800 Hz; CKSEL0000, SUT10, preset6ck_65ms; CKOPT unprogrammed, full_swing must be false.",
            "mandatory_high_fuse": "RSTDISBL1 WDTON0 SPIEN0 BOOTSZ11 BOOTRST0; EESAVE follows explicit future chip-erase policy.",
            "bod_margin_policy": "Nominal supply2700..5500mV; BOD2700 requires>=3000mV, BOD4000>=4600mV: table15 maximum threshold plus100mV software policy, not an electrical guarantee.",
        },
        "limitations": [
            "No GNU AVR compiler, Windows execution, hardware, analog bus or supply-tolerance qualification is claimed.",
            "The immutable limited encoder is not a full AVR assembler/preprocessor. Historical GNU calibration and independent word decoding reduce, but do not eliminate, common-mode tool errors.",
            "While RX remains LOW or EEWE remains busy, the accepted-entry wait feeds WDT indefinitely; there is no automatic stuck-LOW or stuck-EEWE escape.",
            "There is no new post-reset grace window. Without EXTRF or valid WDRF/mailbox, BREAK must already be LOW when reset code first samples RX; otherwise it hands off immediately.",
            "BOR/non-mailbox WDT resets can now admit a qualified BREAK. This is intentional and does not authenticate a host on the physical bus.",
            "Shared ISP GPIO PB3/PB4/PB5 requires operator acknowledgment before programming; no voltage or load is measured.",
            "Reset-only private entry assumptions are retained. The two-byte factory trampoline relies on the exact bundled boot version and BOOTRST.",
            "Page-zero-last reduces update exposure but does not make erase/write atomic or guarantee recovery from page-zero power loss.",
            "Native software models use declared ideal GPIO/UART/Flash assumptions and do not qualify silicon errata or power loss.",
        ],
    }


def template_binaries():
    binaries = {}
    for name, descriptor in BASES.items():
        binary = (CURRENT / descriptor["profile"] / "baud_115200/program.bin").read_bytes()
        assert len(binary) == 256 and sha(binary) == descriptor["sha256"], (name, "fixture hash")
        binaries[name] = binary
    return binaries


def render_arrays(binaries):
    lines = []
    for name in BASES:
        binary = binaries[name]
        lines.append(f"static const uint8_t mat_template_{name}_bytes[256] = {{")
        for offset in range(0, 256, 16):
            lines.append("    " + ",".join(f"0x{byte:02x}" for byte in binary[offset:offset + 16]) + ("," if offset < 240 else ""))
        lines.extend(["};", ""])
    return "\n".join(lines)


def render_header(binaries):
    prefix = """/* Current guard24 r3 no-metadata images, generated by tools/prepare_templates.py.
 * Source: firmware/guard24_hold.S; frozen r1 evidence remains untouched.
 * GPL-3.0; derived from the preserved MAT/Stefan Rueger urboot sources.
 * Locally encoded research images, NOT GNU- or hardware-qualified.
 * No instruction may change except the listed operand/polarity patch sites.
 */
#ifndef MAT_FIRMWARE_TEMPLATES_H
#define MAT_FIRMWARE_TEMPLATES_H

#include <stdint.h>

"""
    structure = """
typedef struct {
    const uint8_t *bytes;
    const char *sha256;
    unsigned code_bytes;
    uint16_t boot_enable;
    uint16_t baud_offset;
    uint16_t id_offsets[4];
    uint16_t de_offsets[3];             /* DDR init, TX on, TX off */
    uint16_t led_offsets[3];            /* off, on, DDR enable */
} mat_firmware_template;

"""
    lines = []
    for name, descriptor in BASES.items():
        groups = []
        for field in ("id_offsets", "de_offsets", "led_offsets"):
            offsets = descriptor[field] or [0xffff] * 3
            groups.append("{" + ",".join(f"0x{offset:02x}u" for offset in offsets) + "}")
        lines.extend([
            f"static const mat_firmware_template mat_template_{name} = {{",
            f"    mat_template_{name}_bytes,",
            f'    "{descriptor["sha256"]}",',
            f'    {descriptor["code_bytes"]}u, 0x{descriptor["boot_enable"]:04x}u, 0x{descriptor["baud_offset"]:02x}u,',
            "    " + ", ".join(groups),
            "};", "",
        ])
    return prefix + render_arrays(binaries) + structure + "\n".join(lines) + "\n#endif\n"


def check_header():
    actual = (ROOT / "src/templates.h").read_text(encoding="utf-8")
    assert actual == render_header(template_binaries()), "C template arrays/descriptors differ from current source-derived fixtures"


def write_generated(calibration, builds):
    """Explicit mechanical generation only; authored/frozen files are read-only."""
    for build in builds:
        folder = build["folder"]
        assert folder.parent.parent == CURRENT
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "program.bin").write_bytes(build["binary"])
        (folder / "symbol_addresses.json").write_text(json.dumps(build["symbols"], indent=2) + "\n", encoding="utf-8")
        (folder / "build.json").write_text(json.dumps(build["record"], indent=2) + "\n", encoding="utf-8")
    (ROOT / "src/templates.h").write_text(render_header(template_binaries()), encoding="utf-8")
    provenance = manifest(calibration, [build["artifact"] for build in builds])
    (ROOT / "refs/firmware-provenance.json").write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true")
    group.add_argument("--emit-provenance", action="store_true")
    group.add_argument("--emit-template-data", action="store_true")
    group.add_argument("--write-generated", action="store_true", help="Regenerate only current r3 fixtures, C templates and provenance; preserve all historical inputs.")
    args = parser.parse_args()
    calibration, builds = prepare()
    if args.write_generated:
        write_generated(calibration, builds)
    check_fixtures(builds)
    artifacts = [build["artifact"] for build in builds]
    expected = manifest(calibration, artifacts)
    if args.emit_provenance:
        print(json.dumps(expected, ensure_ascii=False, indent=2))
        return
    if args.emit_template_data:
        print(render_arrays(template_binaries()))
        return
    check_header()
    actual = json.loads((ROOT / "refs/firmware-provenance.json").read_text(encoding="utf-8"))
    assert actual == expected, "provenance manifest differs; inspect before regenerating"
    action = "Regenerated current r3 artifacts only; historical inputs untouched." if args.write_generated else "No files written."
    print("PASS templates: 11 immutable source/model hashes + current source pin; 7 preserved GNU calibrations; 21 unchanged r1 images; 21 current-source r3 images; exact two-instruction delta; both complete C templates; provenance. " + action + " No hardware access.")


if __name__ == "__main__":
    main()
