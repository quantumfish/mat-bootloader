"""Build and inspect the ATmega8L observer; no serial or ISP access."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--avr-bin', required=True, type=Path)
    args = parser.parse_args()
    toolchain = args.avr_bin.resolve()
    def run(tool, *arguments):
        executable = toolchain/(tool+'.exe')
        if not executable.exists(): executable = toolchain/tool
        result = subprocess.run([str(executable), *map(str, arguments)],
                                capture_output=True, text=True, check=True)
        return result.stdout
    def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()

    # The production helper is retained; only its introductory comment differs.
    canonical = HERE.parents[1]/'boottool/examples/request_boot.S'
    if canonical.exists():
        assert ((HERE/'request_boot.S').read_text().split('*/',1)[1] ==
                canonical.read_text().split('*/',1)[1])
    variants = []
    for service in (False, True):
        mode = 'service' if service else 'off'
        out = HERE/'build'/('atmega8l-'+mode)
        out.mkdir(parents=True, exist_ok=True)
        elf = out/'wdt_fixture.elf'
        run('avr-gcc', '-mmcu=atmega8', '-DF_CPU=7372800UL',
            '-DSERVICE_WDT='+str(int(service)), '-Os', '-Wall', '-Wextra', '-Werror',
            '-ffunction-sections', '-fdata-sections', '-Wl,--gc-sections',
            '-Wl,--defsym=__stack=0x045d', '-Wl,--defsym=__DATA_REGION_LENGTH__=1022',
            '-Wl,--defsym=__TEXT_REGION_LENGTH__=7936',
            '-Wl,-Map='+str(out/'wdt_fixture.map'),
            HERE/'capture.S', HERE/'wdt_fixture.c', HERE/'request_boot.S', '-o', elf)
        disassembly = run('avr-objdump', '-d', elf)
        symbols = {fields[2]:int(fields[0],16)
                   for line in run('avr-nm', '-n', elf).splitlines()
                   if len(fields:=line.split()) == 3}
        ranges = [(int(parts[0],16),int(parts[1],16),parts[3])
                  for line in run('avr-nm','-S','-n',elf).splitlines()
                  if len(parts:=line.split()) == 4 and parts[2] in ('t','T') and int(parts[1],16)]
        instructions = []
        for line in disassembly.splitlines():
            if match:=re.match(r'^\s*([0-9a-f]+):\s+((?:[0-9a-f]{2}\s+)+)\s*([^;]+)', line):
                address = int(match[1],16)
                owner = next((name for start,size,name in ranges if start <= address < start+size),None)
                instructions.append((address, owner, match[3].strip(), line))
        assert symbols['fixture_capture'] == 38
        assert symbols['__stack'] == 0x045d and symbols['__DATA_REGION_LENGTH__'] == 1022
        assert symbols['__data_load_end'] <= 0x1f00 and symbols['_end'] <= 0x80045e
        snapshots = {name:symbols[name] for name in
                     ('boot_reset_flags','application_mcucsr','startup_wdtcr')}
        assert len(set(snapshots.values())) == 3
        assert all(symbols['__bss_end'] <= address < symbols['_end']
                   for address in snapshots.values())
        captures = [row for row in instructions if 38 <= row[0] < 54]
        assert len(captures) == 5
        assert [row[2].split()[0] for row in captures] == ['sts','in','sts','in','sts']
        assert '0x34' in captures[1][2] and '0x21' in captures[3][2]
        assert 'r2' in captures[0][2]
        # Search every emitted instruction, including the AVR C startup.
        wdr = [row for row in instructions if row[2] == 'wdr']
        wdt_writes = [row for row in instructions
                      if re.match(r'out\s+0x21,',row[2]) or re.match(r'sts\s+0x0*41,',row[2])]
        helper_rows = [row for row in instructions if row[1] == 'mat_boot_request']
        assert len([row for row in helper_rows if row[2] == 'wdr']) == 1
        assert len([row for row in wdt_writes if row[1] == 'mat_boot_request']) == 2
        calls = [row for row in instructions if '<mat_boot_request>' in row[3]]
        assert len(calls) == 1 and calls[0][1] == 'main'
        call_index = instructions.index(calls[0])
        guard = instructions[max(0,call_index-7):call_index+1]
        assert any(re.match(r'cpi\s+\w+,\s+0x62\b',row[2]) for row in guard)
        assert any(row[2].startswith(('breq','brne')) for row in guard)
        if not service:
            assert len(wdr) == 1 and all(row[1] == 'mat_boot_request' for row in wdr)
            assert len(wdt_writes) == 2 and all(row[1] == 'mat_boot_request' for row in wdt_writes)
        else:
            assert len(wdr) >= 3 and len(wdt_writes) >= 4
        for extension, fmt in [('hex','ihex'),('bin','binary')]:
            run('avr-objcopy','-O',fmt,'-R','.eeprom',elf,out/('wdt_fixture.'+extension))
        size = (out/'wdt_fixture.bin').stat().st_size
        assert size <= 7936
        (out/'disassembly.txt').write_text(disassembly,encoding='utf-8')
        variants.append(dict(mcu='atmega8l',compiler_mcu='atmega8',mode=mode,
            cpu_hz=7372800,baud=115200,de='PD2',led='PD5',led_active_level=1,
            vectors_bytes=38,capture_before_crt=True,capture_instructions=[row[3] for row in captures],
            capture_addresses=snapshots,crt_bss_end=symbols['__bss_end'],snapshots_survive_bss_clear=True,
            stack=0x45d,mailbox=[0x45e,0x45f],sram_bytes_reserved=2,application_limit=7936,
            code_bytes=size,hex_sha256=sha(out/'wdt_fixture.hex'),bin_sha256=sha(out/'wdt_fixture.bin'),
            wdr_instructions=len(wdr),watchdog_register_writes=len(wdt_writes),
            normal_execution_has_no_wdr_or_wdt_write=not service,
            helper_call_count=len(calls),helper_call_guard=[row[3] for row in guard],
            timer=dict(number=1,prescaler=8,ctc=True,ocr1a=4607,tick_ms=5),
            wdt_off_expected_raw=4,wdt_off_mask=8))
    subprocess.run([sys.executable,str(HERE/'protocol.py')],check=True,capture_output=True)
    report=dict(status='PASS',hardware_access=False,toolchain=run('avr-gcc','--version').splitlines()[0],
                sources_sha256={name:sha(HERE/name) for name in
                    ('capture.S','wdt_fixture.c','request_boot.S','protocol.py','build.py')},variants=variants)
    (HERE/'build/verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report,indent=2))

if __name__ == '__main__': main()
