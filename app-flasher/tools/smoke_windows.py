"""Exercise packaged help/version/preflight paths only; never open hardware."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[1]
receipt=json.loads((ROOT/'build/build-receipt.json').read_text(encoding='utf-8-sig'))
version=receipt['version']
directory=Path(receipt.get('executable_directory',ROOT/'build/windows'))
console=directory/'MAT_Guard24_avrdude_x64.exe'
app=directory/'MAT_AppFlasher_x64.exe'
app_cli=directory/'MAT_AppFlasher_CLI_x64.exe'
assert hashlib.sha256(console.read_bytes()).hexdigest()==receipt['guard24_console_sha256']
assert hashlib.sha256(app.read_bytes()).hexdigest()==receipt['exe_sha256']
assert hashlib.sha256(app_cli.read_bytes()).hexdigest()==receipt['app_console_sha256']
cases=[]
def check(name,exe,arguments,status,fragments,stream='stdout'):
    result=subprocess.run([str(exe),*arguments],capture_output=True,timeout=30,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    stdout=result.stdout.decode('utf-8','replace')
    stderr=result.stderr.decode('utf-8','replace')
    assert result.returncode==status,(name,result.returncode,stderr)
    text=stdout if stream=='stdout' else stderr
    assert all(fragment in text for fragment in fragments),(name,text)
    if stream=='stderr':assert not stdout,(name,'Unexpected binary output')
    cases.append(dict(name=name,status='PASS',exit_code=result.returncode,
                      executable=exe.name,arguments=arguments))

check('console-version',console,['--version'],0,['MAT Guard24 '+version])
check('console-help',console,['--help'],0,['no EEPROM read/write commands','-U','break=auto|native|slow-zero'])
check('app-help-all-twelve-mcus',app,['--help'],0,
      ['flasher '+version,'atmega8,atmega8l','atmega16a','atmega88p','atmega168p','atmega328pb','--break-mode'])
check('app-console-no-args-help',app_cli,[],0,['--all-matching','--port','--baud'])
check('app-console-help',app_cli,['--help'],0,['--all-matching','stop on the first error'])
check('batch-clock-required',app_cli,['program','--file','missing.hex','--port','auto','--all-matching'],2,
      ['explicit --clock'],stream='stderr')
check('batch-write-authorization-required',app_cli,['program','--file','missing.hex','--port','auto','--all-matching','--clock','1000000'],2,
      ['--yes-write'],stream='stderr')
check('single-auto-port-ambiguous',app_cli,['probe','--port','auto','--id','123456'],2,
      ['specific COM port'],stream='stderr')
for op in ('r','w','v'):
    check('eeprom-'+op+'-rejected-before-open',console,
          ['-pm328pb','-PCOM99999','-Ueeprom:'+op+':-:r'],2,
          ['no EEPROM read/write/verify command'],stream='stderr')
check('console-invalid-port-preflight',console,
      ['-pm8l','-Punknown','-xbreak=slow-zero'],2,['COM'],stream='stderr')
check('console-unknown-break-preflight',console,
      ['-pm8l','-PCOM99999','-xbreak=automatic'],2,['BREAK'],stream='stderr')
check('app-missing-port-preflight',app,
      ['find','--break-mode','slow-zero'],2,['--port COMn'],stream='stderr')
check('app-duplicate-break-preflight',app,
      ['find','--break-mode','native','--break-mode','slow-zero'],2,['only once'],stream='stderr')
report=dict(status='PASS',version=version,hardware_access=False,cases=cases,
            console_sha256=receipt['guard24_console_sha256'],app_sha256=receipt['exe_sha256'],
            app_console_sha256=receipt['app_console_sha256'])
(ROOT/'build/windows-smoke.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
print(json.dumps(report,indent=2))
