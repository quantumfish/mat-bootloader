"""Compare every previously supported clock/baud/mode against a Git baseline.

Exports the old C core into an ignored build directory, compiles it, and
compares complete generated Flash/EEPROM and fuses with the current DLL.
No hardware access. The new clock_divider field is appended to mat_config;
the old core only accesses the original prefix of that structure.
"""
import argparse
import ctypes as C
import json
from pathlib import Path
import subprocess

from test_wdt_models import Native, Config, Generated, Error, build

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--baseline', required=True)
p.add_argument('--compiler', type=Path, required=True)
p.add_argument('--library', type=Path, required=True)
p.add_argument('--output', type=Path, required=True)
a = p.parse_args()
root = Path(__file__).resolve().parents[2]
folder = a.output.resolve().parent/'baseline-core'
files = ['include/mat_boottool.h'] + ['src/'+name for name in (
    'config.c', 'firmware.c', 'sha256.c', 'ihex.c', 'identity.c', 'identity_internal.h',
    'templates.h', 'templates_m16.h', 'templates_modern.h', 'templates_no_de.h')]
for name in files:
    path = folder/name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(subprocess.check_output(['git', 'show', a.baseline+':boottool/'+name], cwd=root))
baseline = folder/'baseline.dll'
subprocess.run([str(a.compiler), '-std=c11', '-O2', '-shared', '-Wl,--export-all-symbols',
                '-I', str(folder/'include'), *map(str, (folder/'src').glob('*.c')),
                '-o', str(baseline)], check=True)
old, new = Native(baseline), Native(a.library)
count = 0
for mcu in build.TARGETS:
    for hz in (3686400, 4000000, 7372800, 8000000, 12000000, 16000000, 20000000):
        if not old.lib.mat_clock_allowed(mcu.encode(), hz):
            continue
        for baud in (9600, 19200, 38400, 57600, 115200, 230400, 250000, 460800):
            if not old.lib.mat_baud_allowed(hz, baud):
                continue
            for de in (0, 1):
                for led in (0, 1):
                    for active in (0, 1):
                        results = []
                        for core in (old, new):
                            c, out, e = Config(), Generated(), Error()
                            core.lib.mat_config_defaults(C.byref(c))
                            c.supply_mv = 5000
                            c.clock_divider = 1
                            assert core.lib.mat_config_set_mcu(C.byref(c), mcu.encode(), C.byref(e)), e.message
                            if mcu == 'atmega328pb' and hz == 20000000:
                                c.clock_type = b'external_clock'
                                c.clock_startup = b'6ck_65ms'
                                c.crystal_full_swing = 0
                            assert core.lib.mat_config_set_clock(C.byref(c), hz, C.byref(e)), e.message
                            assert core.lib.mat_config_set_de_enabled(C.byref(c), de, C.byref(e)), e.message
                            c.rs485_baud = baud
                            c.led_enabled, c.led_active_level = led, active
                            assert core.lib.mat_generate_image(C.byref(c), 0x123456, C.byref(out), C.byref(e)), e.message
                            results.append((bytes(out.flash), bytes(out.eeprom), out.code_bytes,
                                            out.lfuse, out.hfuse, out.efuse, out.lock))
                        assert results[0] == results[1], (mcu, hz, baud, de, led, active)
                        count += 1
report = dict(status='PASS_EXISTING_IMAGES_UNCHANGED', baseline=a.baseline,
              images=count, hardware_access=False)
a.output.write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
print(json.dumps(report))
