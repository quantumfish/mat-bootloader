#!/usr/bin/env python3
"""Build and test the offline portable core. Never opens a hardware device.

Windows EXE availability is deliberately NOT inferred from a successful run.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shlex
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build" / "native"
CORE = [ROOT / "src" / (name + ".c") for name in
        ("config", "firmware", "sha256", "ihex", "identity")]


def run(arguments, *, env=None):
    started = time.monotonic()
    completed = subprocess.run([str(x) for x in arguments], cwd=ROOT,
                               env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True)
    print(completed.stdout, end="", flush=True)
    if completed.returncode:
        raise RuntimeError(f"Command failed ({completed.returncode}): {arguments[0]}")
    return {"arguments": [str(x.relative_to(ROOT)) if isinstance(x, Path) and x.is_relative_to(ROOT)
                          else str(x) for x in arguments],
            "exit_code": completed.returncode, "output": completed.stdout,
            "elapsed_seconds": round(time.monotonic() - started, 3)}


def save_report(report):
    destination = BUILD / "verification.json"
    temporary = destination.with_suffix(".json.new")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(destination)
    return destination


def main():
    if not __debug__:
        raise RuntimeError("Python optimization is forbidden for verification; assertions must remain enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-sanitizers", action="store_true")
    parser.add_argument("--leak-check", action="store_true",
                        help="Enable LeakSanitizer only on hosts that permit its process/thread inspection")
    parser.add_argument("--avr-bin",type=Path,help="Also run modern GNU/instruction verification using this AVR toolchain")
    args = parser.parse_args()
    BUILD.mkdir(parents=True, exist_ok=True)
    cc = shlex.split(os.environ.get("CC", "gcc"))
    if not cc:
        raise ValueError("Empty CC")
    common = ["-std=c11", "-Wall", "-Wextra", "-Werror", "-pedantic",
              "-Wformat=2", "-I", ROOT / "include"]
    report = {"status": "INCOMPLETE", "hardware_access": False,
              "windows_executable_built": False, "physical_tests": False,
              "platform": platform.platform(), "sanitizers": not args.no_sanitizers,
              "leak_sanitizer": bool(args.leak_check and not args.no_sanitizers),
              "commands": []}
    # A failed rerun must not leave an earlier PASS as its apparent result.
    save_report(report)
    report["commands"].append(run(cc + ["--version"]))
    report["commands"].append(run([sys.executable, "-B", ROOT / "tools" / "prepare_templates.py", "--check"]))
    report["commands"].append(run([sys.executable, "-B", ROOT / "tools" / "prepare_m16_templates.py"]))
    report["commands"].append(run([sys.executable, "-B", ROOT / "tools" / "prepare_modern_templates.py"]))
    report["commands"].append(run([sys.executable, "-B", ROOT / "tools" / "prepare_legacy_modern_templates.py"]))
    report["commands"].append(run([sys.executable, "-B", ROOT / "tools" / "prepare_no_de_templates.py"]))
    report["commands"].append(run(cc + common + ["-O2"] + CORE +
                                  [ROOT / "src" / "main_native.c", "-o", BUILD / "mat_boottool_native"]))
    report["commands"].append(run(cc + common + ["-O2", "-shared", "-fPIC"] + CORE +
                                  ["-o", BUILD / "libmatboottool.so"]))
    for path in CORE + [ROOT / "src" / "main_native.c", ROOT / "win" / "quote.c"]:
        report["commands"].append(run(cc + common + ["-fanalyzer", "-c", path,
                                      "-o", BUILD / f"analyzer-{path.stem}.o"]))
    env = os.environ.copy()
    env["ASAN_OPTIONS"] = f"detect_leaks={int(args.leak_check)}:halt_on_error=1"
    env["UBSAN_OPTIONS"] = "halt_on_error=1:print_stacktrace=1"
    flags = ["-O1", "-g", "-fno-omit-frame-pointer"]
    if not args.no_sanitizers:
        # Non-PIE avoids ASan shadow-address collisions in some container kernels.
        flags += ["-fsanitize=address,undefined", "-fno-pie", "-no-pie"]
    for name in ("test_config", "test_util", "test_identity", "test_firmware", "test_m16", "test_modern", "test_modern_revisions", "test_m8_revisions", "test_nano_clock", "test_clocks", "test_no_de"):
        report["commands"].append(run(cc + common + flags + CORE +
                                      [ROOT / "tests" / f"{name}.c", "-o", BUILD / name]))
        report["commands"].append(run([BUILD / name], env=env))
    report["commands"].append(run(cc + common + flags + ["-I", ROOT / "win",
                                  ROOT / "win" / "quote.c", ROOT / "win" / "tests" / "test_quote.c",
                                  "-o", BUILD / "test_quote"]))
    report["commands"].append(run([BUILD / "test_quote"], env=env))
    report["commands"].append(run([BUILD / "mat_boottool_native", "--help"]))
    report["commands"].append(run([sys.executable, ROOT / "tests" / "test_cli.py"]))
    report["commands"].append(run([sys.executable, "-B", ROOT / "tests" / "test_firmware_model.py",
                                  "--library", BUILD / "libmatboottool.so"]))
    report["commands"].append(run([sys.executable, "-B", ROOT / "tests" / "test_m16_model.py",
                                  "--library", BUILD / "libmatboottool.so"]))
    report["commands"].append(run([sys.executable, "-B", ROOT / "tests" / "test_clock_models.py",
                                  "--library", BUILD / "libmatboottool.so"]))
    if args.avr_bin:
        report["commands"].append(run([sys.executable, ROOT/"tools/prepare_legacy_modern_templates.py", "--avr-bin", args.avr_bin]))
        report["commands"].append(run([sys.executable, ROOT/"tools/verify_gnu_modern.py", "--library", BUILD/"libmatboottool.so", "--avr-bin", args.avr_bin]))
        report["commands"].append(run([sys.executable, ROOT/"tests/test_modern_model.py", "--library", BUILD/"libmatboottool.so", "--avr-bin", args.avr_bin]))
    if args.avr_bin:
        report["commands"].append(run([sys.executable, ROOT/"tests/test_no_de_model.py", "--library", BUILD/"libmatboottool.so", "--avr-bin", args.avr_bin]))
        report["commands"].append(run([sys.executable, ROOT/"tests/test_m328_counters.py", "--library", BUILD/"libmatboottool.so", "--avr-bin", args.avr_bin]))
    report["source_sha256"] = {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for folder in ("src", "include", "tests", "tools", "win", "refs", "firmware")
        for path in sorted((ROOT / folder).rglob("*"))
        if path.is_file() and "__pycache__" not in path.parts and path.suffix not in (".pyc", ".pyo")
    }
    report["status"] = "PASS_PORTABLE_CORE_ONLY"
    destination = save_report(report)
    print(f"PASS: {destination}")


if __name__ == "__main__":
    main()
