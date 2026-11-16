"""Rebuild the P/PB watchdog observation fixtures; never access hardware."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

HERE = Path(__file__).resolve().parent

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--avr-bin', required=True, type=Path)
    args = parser.parse_args()
    toolchain = args.avr_bin.resolve()
    def run(tool, *arguments):
        executable = toolchain/(tool+'.exe')
        if not executable.exists():
            executable = toolchain/tool
        result = subprocess.run([str(executable), *map(str, arguments)], capture_output=True, text=True, check=True)
        return result.stdout
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    reports = []
    for mcu, suffix, vectors in [('atmega328p','',104),('atmega328pb','-pb',180)]:
        for service in (False, True):
            mode = 'service' if service else 'off'
            out = HERE/'build'/(mcu+'-'+mode)
            out.mkdir(parents=True, exist_ok=True)
            source = HERE/('wdt_fixture_pb.c' if suffix else 'wdt_fixture.c')
            capture = HERE/('capture-pb.S' if suffix else 'capture.S')
            helper = HERE/'request_boot.S'
            elf = out/'wdt_fixture.elf'
            arguments = ['-mmcu='+mcu, '-DF_CPU=16000000UL', '-DSERVICE_WDT='+str(int(service)),
                '-Os','-Wall','-Wextra','-Werror','-ffunction-sections','-fdata-sections',
                '-Wl,--gc-sections','-Wl,--defsym=__stack=0x08fd',
                '-Wl,--defsym=__DATA_REGION_LENGTH__=2046',
                '-Wl,--defsym=__TEXT_REGION_LENGTH__=32256',
                '-Wl,-Map='+str(out/'wdt_fixture.map'), capture, source, helper, '-o', elf]
            run('avr-gcc', *arguments)
            disassembly = run('avr-objdump','-d',elf)
            symbols = {fields[2]:int(fields[0],16) for line in run('avr-nm','-n',elf).splitlines()
                       if len(fields:=line.split()) == 3}
            assert symbols['fixture_capture'] == vectors
            assert symbols['__stack'] == 0x08fd
            assert symbols['__DATA_REGION_LENGTH__'] == 2046
            assert symbols['__data_load_end'] <= 0x7e00 and symbols['_end'] <= 0x8008fe
            captures = [line for line in disassembly.splitlines() if re.match(r'^\s*[0-9a-f]+:',line)
                        and vectors <= int(line.split(':')[0],16) < vectors+18]
            assert len(captures) == 5
            assert not any(re.search(r'\b(wdr|out|call|ret)\b',line) for line in captures)
            if not service:
                # Only the explicit b/mailbox command writes WDT or feeds it.
                assert len(re.findall(r'\bwdr\b',disassembly)) == 1
                assert len(re.findall(r'\bsts\s+0x0060',disassembly)) == 2
            for extension, fmt in [('hex','ihex'),('bin','binary')]:
                run('avr-objcopy','-O',fmt,'-R','.eeprom',elf,out/('wdt_fixture.'+extension))
            (out/'disassembly.txt').write_text(disassembly,encoding='utf-8')
            reports.append(dict(mcu=mcu,mode=mode,vectors_bytes=vectors,
                code_bytes=(out/'wdt_fixture.bin').stat().st_size,
                hex_sha256=sha(out/'wdt_fixture.hex'),bin_sha256=sha(out/'wdt_fixture.bin'),
                capture_before_crt=True, normal_execution_has_no_wdr_or_wdt_write=not service))
    report = dict(status='PASS', hardware_access=False,
                  toolchain=run('avr-gcc','--version').splitlines()[0],variants=reports)
    (HERE/'build/verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2))

if __name__ == '__main__':
    main()
