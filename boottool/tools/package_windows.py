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
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--build-dir',type=Path,default=Path('build/windows'))
    parser.add_argument('--dependency-cache',type=Path,required=True)
    args=parser.parse_args()
    build=args.build_dir.resolve(); destination=args.output.resolve()
    if destination.exists(): raise SystemExit(f'Refusing existing directory: {destination}')
    exe=build/'MAT_BootTool_x64.exe'
    receipt=json.loads((build/'build-receipt.json').read_text(encoding='utf-8-sig'))
    tests=json.loads((VERIFY/'windows-verification.json').read_text(encoding='utf-8'))
    assert receipt['version']=='0.7.0'
    assert sha(exe)==receipt['exe_sha256']==tests['exe_sha256']
    assert tests['status']=='PASS_WINDOWS_CORE_AND_CLI_OFFLINE'
    model=json.loads((VERIFY/'firmware-model-verification.json').read_text(encoding='utf-8'))
    assert model['status']=='PASS_WDT_OFF_FIRMWARE_MODEL_WINDOWS' and model['command']['exit_code']==0
    for name,digest in model['core_source_sha256'].items():assert sha(ROOT/name)==digest
    gnu=json.loads((VERIFY/'wdt-model-verification.json').read_text(encoding='utf-8'))
    assert gnu['status']=='PASS_WDT_OFF_STRICT_MODELS' and gnu['generated_matches_gnu']
    assert gnu['strict_rx_oracle'] and gnu['full_application_pages']>0
    factory=json.loads((VERIFY/'wdt-factory-verification.json').read_text(encoding='utf-8'))
    assert factory['status']=='PASS_FACTORY_TRAMPOLINES' and factory['images']==48
    assert gnu['library_sha256']==factory['library_sha256']==sha(VERIFY/'matboottool_core.dll')
    full_sweeps=[row['model']['checks']['application_pages_write_read'] for row in gnu['cases']
                 if row.get('model',{}).get('checks',{}).get('application_pages_write_read',0)>4]
    assert len(full_sweeps)==5 and sum(full_sweeps)==752
    assert len({row['mcu'] for row in gnu['cases']})==12
    provenance=json.loads((ROOT/'refs/wdt-off-provenance.json').read_text(encoding='utf-8'))
    for key,value in provenance['sources'].items():
        assert sha(ROOT/value['path'])==value['sha256']==gnu['source_sha256'][key]
    assert any(c['label']=='production form logic (in-memory controls, no desktop input)' and c['exit_code']==0 for c in tests['commands'])
    shell_checks(exe)
    destination.mkdir(parents=True)
    for n in ['examples','reports','licenses','source']:(destination/n).mkdir()
    shutil.copy2(exe,destination/exe.name)
    shutil.copy2(ROOT/'README_RU.md',destination/'README_RU.md')
    for profile in sorted((ROOT/'examples').glob('*.json')):shutil.copy2(profile,destination/'examples'/profile.name)
    for source,target in [(ROOT/'LICENSE','licenses/MAT_BootTool_GPL-3.0.txt'),
                          (ROOT/'NOTICE.txt','licenses/NOTICE.txt'),
                          (args.dependency_cache/'w64devkit-2.11.0/w64devkit/COPYING.MinGW-w64-runtime.txt','licenses/COPYING.MinGW-w64-runtime.txt')]:
        shutil.copy2(source,destination/target)
    with tarfile.open(ROOT/'backend/sources/avrdude-8.1.tar.gz') as archive:
        for name in ['COPYING','AUTHORS']:
            (destination/'licenses'/('AVRDUDE-'+name+'.txt')).write_bytes(archive.extractfile('avrdude-8.1/'+name).read())
    with tarfile.open(ROOT/'backend/sources/libusb-1.0.28.tar.bz2') as archive:
        (destination/'licenses/libusb-COPYING.txt').write_bytes(archive.extractfile('libusb-1.0.28/COPYING').read())
    reports=[build/'build-receipt.json',ROOT/'win/backend.lock.json',ROOT/'win/discovery.lock.json',
             ROOT/'refs/wdt-off-provenance.json',*[VERIFY/name for name in (
                 'windows-verification.json','firmware-model-verification.json',
                 'wdt-model-verification.json','wdt-factory-verification.json','windows-shell-verification.json')]]
    for report in reports:shutil.copy2(report,destination/'reports'/report.name)
    summary={'version':'0.7.0','platform':'Windows x64','exe_sha256':sha(exe),
             'watchdog_enabled_in_boot':True,'watchdog_disabled_before_application':True,
             'wdton_unprogrammed_required_where_present':True,'core_cli_pass':True,
             'cli_cases':len(tests['cli_cases']),'independent_GNU_images':gnu['images'],
             'strict_AVR_model_cases':gnu['model_cases'],
             'application_page_write_read_checks':gnu['full_application_pages'],
             'full_sweeps':len(full_sweeps),'full_sweep_pages':sum(full_sweeps),
             'factory_trampoline_images':factory['images'],'factory_reset_cases':factory['reset_cases'],
             'form_logic_in_memory_pass':True,'hardware_access_by_packager':False,
             'limitations':['Offline checks do not imply GUI visual or physical qualification. See repository hardware/wdt reports.']}
    write_json(destination/'reports/verification-summary.json',summary)
    source_zip=destination/'source/MAT_BootTool_source_windows.zip';manifest={}
    with zipfile.ZipFile(source_zip,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for path in sorted(ROOT.rglob('*')):
            rel=path.relative_to(ROOT)
            if not path.is_file() or path.is_relative_to(destination) or rel.parts[0]=='build' or any(n in {'__pycache__','.git'} for n in rel.parts):continue
            name=rel.as_posix();archive.write(path,'MAT_BootTool/'+name);manifest[name]=sha(path)
        archive.writestr('MAT_BootTool/source-manifest.json',json.dumps(manifest,indent=2)+'\n')
    with zipfile.ZipFile(source_zip) as archive:
        assert archive.testzip() is None
        for name,digest in manifest.items():assert hashlib.sha256(archive.read('MAT_BootTool/'+name)).hexdigest()==digest
    sums={path.relative_to(destination).as_posix():sha(path) for path in sorted(destination.rglob('*')) if path.is_file()}
    write_json(destination/'SHA256SUMS.json',sums)
    final=destination.parent/(destination.name+'.zip')
    with zipfile.ZipFile(final,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for path in sorted(destination.rglob('*')):
            if path.is_file():archive.write(path,destination.name+'/'+path.relative_to(destination).as_posix())
    with zipfile.ZipFile(final) as archive:
        assert archive.testzip() is None
        for name,digest in sums.items():assert hashlib.sha256(archive.read(destination.name+'/'+name)).hexdigest()==digest
    check=subprocess.run([str(destination/exe.name),'validate','--config',str(destination/'examples/board.example.json')],capture_output=True,timeout=15)
    assert check.returncode==0 and b'Configuration valid' in check.stdout
    delivery={'status':'PASS_BUILD_TESTS_PACKAGE','exe':str(destination/exe.name),'exe_sha256':sha(exe),
              'zip':str(final),'zip_sha256':sha(final),'zip_bytes':final.stat().st_size,
              'source_files':len(manifest),'files':len(sums)}
    write_json(destination.parent/(destination.name+'_delivery.json'),delivery)
    print(json.dumps(delivery,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
