#!/usr/bin/env python3
"""Black-box offline CLI checks, using only disposable files and no devices."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / "build/native/mat_boottool_native"
checks = 0


def check(condition, message):
    global checks
    checks += 1
    if not condition:
        raise AssertionError(message)


def run(*arguments, expected=0):
    result = subprocess.run([str(EXE), *map(str, arguments)], capture_output=True,
                            text=True, timeout=20)
    check(result.returncode == expected,
          f"{arguments}: expected {expected}, got {result.returncode}: "
          f"{result.stdout}\n{result.stderr}")
    return result.stdout + result.stderr


def decode_hex(path):
    data = {}
    base = 0
    eof = False
    for line in path.read_text(encoding="ascii").splitlines():
        check(not eof and line.startswith(":"), "Intel HEX framing")
        raw = bytes.fromhex(line[1:])
        check(len(raw) == raw[0] + 5 and sum(raw) % 256 == 0,
              "Intel HEX length/checksum")
        address = int.from_bytes(raw[1:3], "big")
        payload = raw[4:-1]
        if raw[3] == 0:
            for offset, byte in enumerate(payload):
                absolute = base + address + offset
                check(absolute not in data, "Intel HEX duplicate address")
                data[absolute] = byte
        elif raw[3] == 4:
            check(address == 0 and len(payload) == 2, "Intel HEX extended address")
            base = int.from_bytes(payload, "big") << 16
        elif raw[3] == 1:
            check(address == 0 and not payload, "Intel HEX EOF")
            eof = True
        else:
            raise AssertionError("Unexpected Intel HEX record type")
    check(eof and set(data) == set(range(len(data))), "Complete dense HEX image")
    return bytes(data[index] for index in range(len(data)))


def crc8(payload):
    value = 0
    for byte in payload:
        value ^= byte
        for _ in range(8):
            value = ((value << 1) ^ (7 if value & 128 else 0)) & 255
    return value


def main():
    with tempfile.TemporaryDirectory(prefix="mat-boottool-cli-") as temporary:
        directory = Path(temporary)
        config_path = directory / "профиль с пробелом.json"
        run("default-config", "--out", config_path)
        original = config_path.read_bytes()
        config = json.loads(original)
        check(config["mcu"] == "atmega8l", "MCU canonical spelling")
        check(config["bootloader"]["version"] == "mat-guard24-discovery01-id24-256-r6-wdt-off-m8",
              "Explicit current WDT-off profile version")
        check(config["bootloader"]["source_sha256"] ==
              hashlib.sha256((ROOT / "firmware/guard24_wdt_off_m8_de.S").read_bytes()).hexdigest(),
              "Profile pins the current source bytes")
        check(config["safety"]["board_confirmed"] is False, "No implicit board approval")
        output = run("validate", "--config", config_path)
        check("Not ready for production" not in output, "Deprecated board confirmation does not block a valid default profile")
        check("no ID reserved" in run("plan", "--config", config_path), "Offline plan label")
        run("default-config", "--out", config_path, expected=3)
        check(config_path.read_bytes() == original, "Existing configuration never overwritten")

        profiles = [(True, 1, "D", 2, 115200, 0x123456),
                    (True, 0, "B", 0, 9600, 1),
                    (False, 1, "C", 5, 460800, 0xFFFFFE)]
        for index, (enabled, level, port, bit, baud, identity) in enumerate(profiles):
            profile = json.loads(original)
            profile["profile_name"] = 'Тест "кавычек" и UTF-8'
            profile["rs485"]["de"] = {"port": port, "bit": bit}
            profile["rs485"]["baud"] = baud
            profile["rs485"]["address"] = 200 + index
            profile["led"]["enabled"] = enabled
            profile["led"]["active_level"] = level
            path = directory / f"profile-{index}.json"
            path.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
            destination = directory / f"test-{index}"
            run("generate-test", "--config", path, "--id", f"{identity:06X}", "--out", destination)
            flash = (destination / "test_flash.bin").read_bytes()
            eeprom = (destination / "test_eeprom.bin").read_bytes()
            boot = (destination / "test_bootloader.bin").read_bytes()
            manifest = json.loads((destination / "test_manifest.json").read_text())
            check(len(flash) == 8192 and len(eeprom) == 512 and len(boot) == 256, "Full memory lengths")
            check(flash[2:0x1F00] == b"\xFF" * (0x1F00 - 2), "Empty application except factory stub")
            check(flash[0x1F00:] == boot, "Boot slice matches dedicated file")
            check(eeprom == bytes([200 + index]) + b"\xFF" * 511, "EEPROM[0] only")
            check(decode_hex(destination / "test_flash.hex") == flash, "HEX Flash matches binary")
            check(decode_hex(destination / "test_eeprom.hex") == eeprom, "HEX EEPROM matches binary")
            check(hashlib.sha256(flash).hexdigest() == manifest["flash_sha256"], "Flash digest")
            check(hashlib.sha256(eeprom).hexdigest() == manifest["eeprom_sha256"], "EEPROM digest")
            check(manifest["identity_reserved"] is False and manifest["hardware_access"] is False,
                  "Test image never claimed as production provisioning")
            check(manifest["test_id_hex"] == f"{identity:06X}", "Test ID")
            check(manifest["id_crc8"] == crc8(identity.to_bytes(3, "little")), "ID CRC independent calculation")
            check(manifest["boot_code_bytes"] == (254 if enabled else 248), "Boot budget")
            word = int.from_bytes(flash[:2], "little")
            displacement = word & 0xFFF
            if displacement & 0x800:
                displacement -= 0x1000
            destination_word = (1 + displacement) & 0xFFF
            check(word >> 12 == 0xC and destination_word * 2 == manifest["boot_enable_address"],
                  "AVR 12-bit PC factory jump")
            check(word == (0xCF9C if enabled else 0xCF9B), "WDT-off profile-specific factory stub")
            check(manifest["boot_enable_address"] == (0x1F3A if enabled else 0x1F38),
                  "Factory stub does not target the previous profile's instruction")
            wait = 0x44 if enabled else 0x42
            check(boot[wait:wait + 8] == bytes.fromhex("a8 95 e1 9b 80 9b fc cf"),
                  "Export retains WDR and both readiness conditions")
            check(json.loads((destination / "config.json").read_text()) == profile, "Exported config round trip")
            run("generate-test", "--config", path, "--id", f"{identity:06X}", "--out", destination, expected=3)
            check((destination / "test_flash.bin").read_bytes() == flash, "Existing export never overwritten")

        for identity, status in (("000000", 3), ("FFFFFF", 3), ("1000000", 2), ("-1", 2), ("XYZ", 2)):
            target = directory / f"invalid-{identity}"
            run("generate-test", "--config", config_path, "--id", identity, "--out", target, expected=status)
            check(not target.exists(), "Invalid ID creates no output directory")

        mutations = [lambda p: p["clock"].update(hz=8000000),
                     lambda p: p["fuses"].update(lock=255),
                     lambda p: p["rs485"].update(de={"port": "D", "bit": 0}),
                     lambda p: p["bootloader"].update(version="unknown"),
                     lambda p: p["bootloader"].update(version="mat-guard24-discovery01-id24-256-r1"),
                     lambda p: p["bootloader"].update(source_sha256=
                         "3fe5dcf53d611cfcbe27b275fafc5587d778ed53812481d7177535f4e5a85910"),
                     lambda p: p["bootloader"].update(version="mat-guard24-discovery01-id24-256-r1",
                         source_sha256="3fe5dcf53d611cfcbe27b275fafc5587d778ed53812481d7177535f4e5a85910"),
                     lambda p: p.update(unexpected=True)]
        for index, mutate in enumerate(mutations):
            bad = json.loads(original)
            mutate(bad)
            path = directory / f"bad-{index}.json"
            path.write_text(json.dumps(bad), encoding="utf-8")
            run("validate", "--config", path, expected=3)
            target = directory / f"invalid-config-export-{index}"
            run("generate-test", "--config", path, "--id", "123456", "--out", target, expected=3)
            check(not target.exists(), "Rejected configuration creates no output directory")
        run("program", "--config", config_path, expected=2)
        run("validate", "--config", config_path, "--config", config_path, expected=2)
        run("validate", "--config", config_path, "--unrecognized", expected=2)

        epoch = 1793491200000
        check("WAIT" in run("id-at", "--unix-ms", epoch, expected=4), "Reserved zero interval")
        check("id=000001" in run("id-at", "--unix-ms", epoch + 20000), "First usable interval")
        check("WAIT" in run("id-at", "--unix-ms", epoch + 20001, "--last-slot", 1, expected=4), "Repeated interval waits")
        run("id-at", "--unix-ms", epoch - 1, expected=3)
        check("id=000001" in run("id-at", "--unix-ms", epoch + (16777216 + 1) * 20000), "ID after cyclic rollover")
    print(f"PASS offline CLI: {checks} checks; no hardware access")


if __name__ == "__main__":
    main()
