"""GNU/native equivalence, fuse choices and instruction-level 1 MHz entry.

No hardware; uses the existing CPU/peripheral executors without modification.
"""
import argparse
import ctypes as C
import json
from pathlib import Path
from test_wdt_models import Native,build,v,timing,Config,Generated,Error
from test_slow_zero_break import phase_sweep,prepare,pulse,high_gaps

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--library',type=Path,required=True)
p.add_argument('--avr-bin',type=Path,required=True)
p.add_argument('--output',type=Path,required=True)
p.add_argument('--models',action='store_true')
a=p.parse_args();native=Native(a.library)
report=dict(status='INCOMPLETE',hardware_access=False,cpu_models_patched=False,profiles=[],fuses=[])
def save():
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
save()
for mcu in build.TARGETS:
    for source in ('external_crystal','external_clock','internal_rc'):
        for divider in (1,8):
            c,out,e=Config(),Generated(),Error();native.lib.mat_config_defaults(C.byref(c))
            assert native.lib.mat_config_set_mcu(C.byref(c),mcu.encode(),C.byref(e)),e.message
            modern=build.geometry(mcu)['family']=='modern'
            c.cpu_hz=1000000;c.clock_divider=divider;c.rs485_baud=4800
            c.clock_type=source.encode();c.clock_startup=b'16k_65ms' if source=='external_crystal' else b'6ck_65ms'
            c.crystal_full_swing=0;c.bod_mv=0
            c.supply_mv=1800 if modern else 2700 if mcu in ('atmega8l','atmega16l','atmega16a') else 5000
            low=C.c_uint8();high=C.c_uint8();extended=C.c_uint8()
            allowed=(divider==1 or modern) and (source!='internal_rc' or divider==(8 if modern else 1))
            ok=native.lib.mat_derive_fuses(C.byref(c),C.byref(low),C.byref(high),C.byref(e))
            assert bool(ok)==allowed,(mcu,source,divider,e.message)
            if not allowed:continue
            expected=(0xfb if divider==1 else 0x7f) if modern and source=='external_crystal' else (
                (0xe0 if divider==1 else 0x60) if modern and source=='external_clock' else
                0x62 if modern else 0xfd if source=='external_crystal' else 0xe0 if source=='external_clock' else 0xe1)
            assert low.value==expected,(mcu,source,divider,hex(low.value),hex(expected))
            assert native.lib.mat_derive_efuse(C.byref(c),C.byref(extended),C.byref(e)),e.message
            c.lfuse=low.value;c.hfuse=high.value;c.efuse=extended.value
            assert native.lib.mat_generate_image(C.byref(c),0x123456,C.byref(out),C.byref(e)),e.message
            report['fuses'].append(dict(mcu=mcu,source=source,divider=divider,supply_mv=c.supply_mv,lfuse=c.lfuse))
for mcu in build.BASES:
    for de in (True,False):
        for enabled in (True,False):
            row=build.assemble(a.avr_bin,mcu,de=de,enabled=enabled,cpu_hz=1000000,rate=4800)
            result=dict(mcu=mcu,de=de,led=enabled,code_bytes=row['code_bytes'],**native.compare(row))
            if a.models:
                timing(1000000);row['strict_rx']=True
                result['protocol']=v.test_profile(row,False)
                profile=v.Profile(row)
                result['power_phases']=phase_sweep(profile,1000000)
                if profile.family=='modern':
                    for flags in (1,2,4,8):
                        m=profile.fresh(flags=flags,initial_clkps=3)
                        m.run_until(lambda:m.pc in (0,m.image.symbols['select_start']))
                        assert m.clkps==3 and not any(x[-1] for x in m.clock_writes)
                    result['ckdiv8_preserved']=True
                for state in ('selected','parked','discovery-presence','write-partial'):
                    for gap in high_gaps(1000000):
                        m=prepare(profile,state)
                        pulse(m,1000000,gap);pulse(m,1000000,gap);v.select(m)
                result['pulse_cases']=16
            report['profiles'].append(result);save()
            print('PASS 1 MHz',mcu,'DE',de,'LED',enabled,'bytes',row['code_bytes'],flush=True)
report.update(status='PASS_1MHZ_MODELS_GNU_NATIVE' if a.models else 'PASS_1MHZ_GNU_NATIVE',
              profile_count=len(report['profiles']),fuse_cases=len(report['fuses']))
save();print(a.output)
