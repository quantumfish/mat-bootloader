#!/usr/bin/env python3
"""Create a source-only checkpoint archive; never includes a Windows EXE."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("src", "include", "win", "tests", "tools", "docs", "refs", "firmware", "examples", "verification")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    destination = args.out.resolve()
    temporary = destination.with_suffix(".building.zip")
    if destination.exists() or temporary.exists():
        raise FileExistsError("Use a new archive path; existing deliverables are not overwritten")
    if not destination.parent.is_dir():
        raise FileNotFoundError("Create the exact output directory first")
    report_path = ROOT / "verification/native.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    if report["status"] != "PASS_PORTABLE_CORE_ONLY" or report["windows_executable_built"]:
        raise ValueError("Missing or inconsistent portable-core verification receipt")
    for relative, digest in report["source_sha256"].items():
        if hashlib.sha256((ROOT / relative).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Source changed after test receipt: {relative}")
    files = [ROOT / name for name in ("README_RU.md", "LICENSE", "NOTICE.txt")]
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix not in (".pyc", ".pyo", ".exe", ".o", ".so"):
                if path.is_symlink():
                    raise ValueError(f"Unexpected symlink: {path}")
                files.append(path)
    content = {"MAT_BootTool/" + str(path.relative_to(ROOT)): path.read_bytes() for path in files}
    checksums = {name: hashlib.sha256(data).hexdigest() for name, data in content.items()}
    manifest = {"kind": "SOURCE_CHECKPOINT_NOT_WINDOWS_EXECUTABLE", "version": "0.1.1-dev",
                "windows_executable_included": False, "hardware_tested": False,
                "files": checksums}
    content["MAT_BootTool/package-manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
    with temporary.open("xb") as stream:
        with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for name, data in sorted(content.items()):
                archive.writestr(name, data)
        stream.flush()
        os.fsync(stream.fileno())
    with zipfile.ZipFile(temporary, "r") as archive:
        if archive.testzip() is not None or set(archive.namelist()) != set(content):
            raise ValueError("Archive structure/CRC verification failed")
        for name, expected in content.items():
            if archive.read(name) != expected:
                raise ValueError(f"Archive byte verification failed: {name}")
    temporary.rename(destination)
    print(json.dumps({"archive": str(destination), "bytes": destination.stat().st_size,
                      "entries": len(content), "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(),
                      "windows_executable_included": False}, indent=2))


if __name__ == "__main__":
    main()
