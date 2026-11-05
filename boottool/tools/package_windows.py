"""Package an already verified local Windows build; never accesses ISP/COM."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import zipfile
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / 'build/windows'
VERIFY = BUILD / 'verification'


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def shell_checks(exe: Path) -> dict:
    """Exercise real cmd/.cmd/PowerShell redirection, pipelines and exit codes."""
    folder = VERIFY / 'shells'
    folder.mkdir(exist_ok=True)
    config = ROOT / 'examples/board.example.json'
    batch = folder / 'check.cmd'
    batch.write_text(
        '@echo off\r\n'
        f'"{exe}" validate --config "{config}" > "{folder / "cmd.stdout.txt"}" 2> "{folder / "cmd.stderr.txt"}"\r\n'
        'if errorlevel 1 exit /b 11\r\n'
        f'"{exe}" unknown > "{folder / "cmd.bad.stdout.txt"}" 2> "{folder / "cmd.bad.stderr.txt"}"\r\n'
        'if not "%errorlevel%"=="2" exit /b 12\r\n'
        f'"{exe}" validate --config "{config}" | findstr /C:"Configuration valid" > "{folder / "cmd.pipeline.txt"}"\r\n'
        'if errorlevel 1 exit /b 13\r\nexit /b 0\r\n', encoding='ascii', newline='')
    ps = folder / 'check.ps1'
    ps.write_text(
        "$ErrorActionPreference = 'Stop'\n"
        f"$exe = '{str(exe).replace(chr(39), chr(39)*2)}'\n"
        f"$config = '{str(config).replace(chr(39), chr(39)*2)}'\n"
        '& $exe validate --config $config | Set-Content -LiteralPath (Join-Path $PSScriptRoot "ps.pipeline.txt")\n'
        'if ($LASTEXITCODE -ne 0) { exit 21 }\n'
        'if (-not (Select-String -LiteralPath (Join-Path $PSScriptRoot "ps.pipeline.txt") -SimpleMatch "Configuration valid")) { exit 22 }\n'
        '$ErrorActionPreference = "Continue"\n'
        '& $exe unknown 1> (Join-Path $PSScriptRoot "ps.bad.stdout.txt") 2> (Join-Path $PSScriptRoot "ps.bad.stderr.txt")\n'
        'if ($LASTEXITCODE -ne 2) { exit 23 }\nexit 0\n', encoding='utf-8')
    commands = [
        [os.environ.get('COMSPEC', 'cmd.exe'), '/d', '/c', str(batch)],
        ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(ps)],
    ]
    rows = []
    for cmd in commands:
        result = subprocess.run(cmd, capture_output=True, timeout=30)
        rows.append({'arguments': cmd, 'exit_code': result.returncode,
                     'stdout': result.stdout.decode('utf-8', errors='replace'),
                     'stderr': result.stderr.decode('utf-8', errors='replace')})
        assert result.returncode == 0, rows[-1]
    for name in ['cmd.stdout.txt', 'cmd.pipeline.txt', 'ps.pipeline.txt']:
        assert 'Configuration valid' in (folder / name).read_text(encoding='utf-8-sig')
    for name in ['cmd.bad.stderr.txt', 'ps.bad.stderr.txt']:
        data = (folder / name).read_bytes()
        text = data.decode('utf-16') if data.startswith(b'\xff\xfe') else data.decode('utf-8-sig')
        assert 'Unknown command' in text
    report = {'status': 'PASS', 'hardware_access': False, 'commands': rows,
              'checks': ['cmd .cmd success=0/failure=2', 'PowerShell success=0/failure=2',
                         'stdout/stderr redirection', 'cmd and PowerShell pipelines']}
    write_json(VERIFY / 'windows-shell-verification.json', report)
    return report


def main() -> None:
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--build-dir',type=Path,default=Path('build/windows'))
    parser.add_argument('--dependency-cache',type=Path,required=True)
    args=parser.parse_args()
    build=args.build_dir.resolve(); destination=args.output.resolve()
    if destination.exists(): raise SystemExit(f'Refusing existing directory: {destination}')
    exe=build/'MAT_BootTool_x64.exe'
    receipt=json.loads((build/'build-receipt.json').read_text(encoding='utf-8-sig'))
    tests=json.loads((VERIFY/'windows-verification.json').read_text(encoding='utf-8'))
    assert sha(exe)==receipt['exe_sha256']==tests['exe_sha256']
    assert tests['status']=='PASS_WINDOWS_CORE_AND_CLI_OFFLINE'
    model=json.loads((VERIFY/'firmware-model-verification.json').read_text(encoding='utf-8'))
    assert model['status']=='PASS_R2_FIRMWARE_MODEL_WINDOWS' and model['command']['exit_code']==0
    for name,digest in model['core_source_sha256'].items():assert sha(ROOT/name)==digest
    assert any(c['label']=='production form logic (in-memory controls, no desktop input)' and c['exit_code']==0 for c in tests['commands'])
    gnu=json.loads((ROOT/'build/gnu-r2/gnu-verification.json').read_text(encoding='utf-8'))
    assert gnu['status']=='PASS_INDEPENDENT_GNU_R2' and len(gnu['images'])==28

    shell_checks(exe)
    destination.mkdir(parents=True)
    for n in ['examples','reports','licenses','source']:(destination/n).mkdir()
    shutil.copy2(exe,destination/exe.name)
    for source,target in [(ROOT/'LICENSE','licenses/MAT_BootTool_GPL-3.0.txt'),
                          (ROOT/'NOTICE.txt','licenses/NOTICE.txt'),
                          (ROOT/'docs/windows-0.1.8.ru.txt','README_RU.txt'),
                          (ROOT/'examples/board.example.json','examples/board.example.json'),
                          (args.dependency_cache/'w64devkit-2.11.0/w64devkit/COPYING.MinGW-w64-runtime.txt','licenses/COPYING.MinGW-w64-runtime.txt')]:
        shutil.copy2(source,destination/target)
    with tarfile.open(ROOT/'backend/sources/avrdude-8.1.tar.gz') as t:
        for n in ['COPYING','AUTHORS']:
            (destination/'licenses'/('AVRDUDE-'+n+'.txt')).write_bytes(t.extractfile('avrdude-8.1/'+n).read())
    with tarfile.open(ROOT/'backend/sources/libusb-1.0.28.tar.bz2') as t:
        (destination/'licenses/libusb-COPYING.txt').write_bytes(t.extractfile('libusb-1.0.28/COPYING').read())
    paths=[build/'build-receipt.json',ROOT/'windows-final-build.log',ROOT/'win/backend.lock.json',ROOT/'win/discovery.lock.json',ROOT/'backend-sck2-build.log',
           ROOT/'backend/build-inputs.json',ROOT/'backend/backend-sck2-build-receipt.json',ROOT/'backend/local-input-pins.json',
           ROOT.parent/'source_archive_verification.json',ROOT.parent/'integration-merge.json',
           ROOT/'build/gnu-r2/gnu-verification.json',*sorted(VERIFY.glob('*.json'))]
    for path in paths:shutil.copy2(path,destination/'reports'/path.name)
    gui=json.loads((VERIFY/'gui-runtime-verification.json').read_text(encoding='utf-8'))
    summary={'version':'0.1.8-dev','platform':'Windows x64','bootloader':'mat-guard24-discovery01-id24-256-r2-holdbreak',
             'bootloader_source_sha256':'e16a781abbbcd0fca1f013dc61870882ee531c57581cdf21c002a9c91087a07b',
             'exe_sha256':sha(exe),'core_cli_pass':True,'firmware_model_pass':True,
             'cli_cases':len(tests['cli_cases']),'independent_GNU_images':len(gnu['images']),
             'form_logic_in_memory_pass':True,'gui_startup_accessibility_pass':gui.get('startup_accessibility_pass',False),
             'gui_mouse_keyboard_pass':gui['mouse_keyboard_tested'],
             'visual_rendering_verified':gui['visual_rendering_verified'],
             'r2_physical_programming_tested':False,'production_qualification':False,
             'single_instance_cross_process_pass':any(c['label']=='single instance cross-process lease and activation policy' and c['exit_code']==0 for c in tests['commands']),
             'parallel_threads_test_pass':any(c['label']=='test_parallel_discovery' and c['exit_code']==0 for c in tests['commands']),
             'serial_hint_test_pass':any(c['label']=='test_serial_cache' and c['exit_code']==0 for c in tests['commands']),
             'quick_discovery_previous_version_seconds':json.loads((VERIFY/'programmer-quick-discovery-hardware.json').read_text(encoding='utf-8'))['elapsed_seconds'],
             'changes':['Parallel COM identity probing with sequential ISP checks and cooperative cancellation/join',
                        'Fast 115200/19200 pass, immediate framed reply parsing, extended Arduino/baud fallback',
                        'Validated per-user serial hint and per-port timings',
                        'Explicit right-column status when programmers are identified but no selected MCU responds',
                        'COM-port Win32 errors retained in GUI summary/log and CLI stderr',
                        'Immediate MCU check per candidate and stop at first match; explicit full search in split-button menu',
                        'Programmed ID shown in right column only after successful Program+Verify',
                        'Removed all seven manual programmer controls; automatic device/MCU summary and detected configuration only',
                        'Single GUI instance; repeat launch activates/restores the existing window or its modal dialog',
                        'Automatic USBasp/STK500v2/STK500v1/ArduinoISP identity and baud detection',
                        'Read-only selected-MCU signature check on each identified programmer; unique matching target auto-selected',
                        'Numeric USBasp bus/device matching including padded selectors and bus-prefix collision rejection',
                        'Narrower form; removed Board/Shared checkboxes, permanent ISP line and manual Verify ID',
                        'Modal shared-ISP assignment confirmation; ID readback with CRC for standalone Verify',
                        'Mandatory Program+Verify and stage progress; retained r2 firmware and USBasp auto/software/legacy'],
             'hardware_discovery':json.loads((VERIFY/'parallel-discovery-hardware.json').read_text(encoding='utf-8'))}
    write_json(destination/'reports/verification-summary.json',summary)
    source_zip=destination/'source/MAT_BootTool_source_windows.zip'; manifest={}
    with zipfile.ZipFile(source_zip,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for path in sorted(ROOT.rglob('*')):
            rel=path.relative_to(ROOT)
            if not path.is_file() or rel.parts[0]=='build' or any(n in {'__pycache__','.git'} for n in rel.parts):continue
            name=rel.as_posix()
            if name=='package-manifest.json':name='upstream-package-manifest.json'
            z.write(path,'MAT_BootTool/'+name);manifest[name]=sha(path)
        z.writestr('MAT_BootTool/source-manifest.json',json.dumps(manifest,indent=2)+'\n')
    with zipfile.ZipFile(source_zip) as z:
        assert z.testzip() is None
        for n,h in manifest.items():assert hashlib.sha256(z.read('MAT_BootTool/'+n)).hexdigest()==h
        assert 'MAT_BootTool/refs/original/experiments/discovery_ultra_audit/build/baud_9600/program.bin' in z.namelist()
    shutil.copy2(source_zip,destination.parent/(destination.name+'_SOURCE.zip'))
    sums={p.relative_to(destination).as_posix():sha(p) for p in sorted(destination.rglob('*')) if p.is_file()}
    write_json(destination/'SHA256SUMS.json',sums)
    final=destination.parent/(destination.name+'.zip')
    with zipfile.ZipFile(final,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for p in sorted(destination.rglob('*')):
            if p.is_file():z.write(p,destination.name+'/'+p.relative_to(destination).as_posix())
    with zipfile.ZipFile(final) as z:
        assert z.testzip() is None
        for n,h in sums.items():assert hashlib.sha256(z.read(destination.name+'/'+n)).hexdigest()==h
    check=subprocess.run([str(destination/exe.name),'validate','--config',str(destination/'examples/board.example.json')],capture_output=True,timeout=15)
    assert check.returncode==0 and b'Configuration valid' in check.stdout
    delivery={'status':'PASS_BUILD_TESTS_PACKAGE','exe':str(destination/exe.name),'exe_sha256':sha(exe),
              'zip':str(final),'zip_sha256':sha(final),'zip_bytes':final.stat().st_size,
              'source_files':len(manifest),'files':len(sums)}
    write_json(destination.parent/(destination.name+'_delivery.json'),delivery)
    print(json.dumps(delivery,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
