"""Build the Nano bench application, without opening any hardware."""
import hashlib
import json
import argparse
import os
from pathlib import Path
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
HELPER = ROOT / 'boottool/examples/request_boot.S'

def run(*args):
    result = subprocess.run([str(x) for x in args], text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    return result.stdout

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--toolchain-dir',type=Path,default=os.environ.get('AVR_TOOLCHAIN'),
                        help='AVR GCC bin directory; otherwise use AVR_TOOLCHAIN or PATH')
    parser.add_argument('--output-dir',type=Path,default=HERE/'build')
    args = parser.parse_args()
    OUT = args.output_dir.resolve()
    def tool(name):
        if args.toolchain_dir:
            base = Path(args.toolchain_dir)
            for filename in (name+'.exe',name):
                candidate = base/filename
                if candidate.is_file():return candidate
            raise FileNotFoundError('Missing tool: '+str(base/name))
        found = shutil.which(name)
        if not found:raise FileNotFoundError(name+' not on PATH; pass --toolchain-dir')
        return Path(found)
    tools = {name:tool(name) for name in ('avr-gcc','avr-size','avr-objdump','avr-nm','avr-objcopy')}
    OUT.mkdir(parents=True,exist_ok=True)
    helper = (HERE/'request_boot.S').read_bytes()
    if HELPER.is_file() and helper!=HELPER.read_bytes():
        raise RuntimeError('Bench helper snapshot differs from boottool/examples/request_boot.S; review before rebuilding')
    elf = OUT / 'bench_app.elf'
    run(tools['avr-gcc'], '-mmcu=atmega328pb', '-DF_CPU=16000000UL',
        '-Os', '-Wall', '-Wextra', '-Werror', '-ffunction-sections', '-fdata-sections',
        '-Wl,--gc-sections', '-Wl,--defsym=__stack=0x08fd',
        '-Wl,--defsym=__DATA_REGION_LENGTH__=2046',
        '-Wl,--defsym=__TEXT_REGION_LENGTH__=32256',
        '-Wl,-Map=' + str(OUT / 'bench_app.map'),
        HERE / 'startup.S', HERE / 'bench_app.c', HERE / 'request_boot.S', '-o', elf)
    size_text = run(tools['avr-size'], '-A', elf)
    (OUT / 'size.txt').write_text(size_text)
    (OUT / 'disassembly.txt').write_text(run(tools['avr-objdump'], '-d', elf))
    symbols_text = run(tools['avr-nm'], '-n', elf)
    (OUT / 'symbols.txt').write_text(symbols_text)
    symbols = {cols[2]: int(cols[0], 16) for line in symbols_text.splitlines()
               if len(cols := line.split()) == 3}
    sections = {cols[0]: int(cols[1]) for line in size_text.splitlines()
                if len(cols := line.split()) >= 3 and cols[0].startswith('.')}
    assert symbols['__stack'] == 0x08fd
    assert symbols['__DATA_REGION_LENGTH__'] == 2046
    assert symbols['__TEXT_REGION_LENGTH__'] == 32256
    assert symbols['__ctors_end'] == 180  # Real PB reset + interrupt vector table.
    assert symbols['__data_load_end'] <= 0x7e00
    assert symbols['_end'] <= 0x8008fe
    for suffix, fmt in (('hex', 'ihex'), ('bin', 'binary')):
        run(tools['avr-objcopy'], '-O', fmt, '-R', '.eeprom', elf, OUT / ('bench_app.' + suffix))
    image = (OUT / 'bench_app.bin').read_bytes()
    assert len(image) <= 32256
    report = dict(status='PASS', hardware_access=False, mcu='atmega328pb', expected_isp_signature='1E9516', cpu_hz=16000000,
                  baud=250000, uart_ubrr=3, de_enabled=False, led='PD5', untouched_gpio='PD2',
                  image_bytes=len(image), flash_limit=32256, stack_top=0x08fd,
                  interrupt_vector_table_bytes=180, pb_register_compile_assertions=True,
                  mailbox=[0x08fe, 0x08ff], data_region_length=2046, sections=sections,
                  request_boot_source_sha256=hashlib.sha256(helper).hexdigest(),
                  toolchain=run(tools['avr-gcc'], '--version').splitlines()[0],
                  sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in [HERE/'bench_app.c', HERE/'startup.S', HERE/'request_boot.S',
                                    elf, OUT/'bench_app.hex', OUT/'bench_app.bin']})
    (OUT / 'build-verification.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))

if __name__ == '__main__':
    main()
