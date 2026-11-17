#!/usr/bin/env python3
"""Execute native factory trampolines with the current GNU WDT-off loader.

The application fixture is the actual generated factory Flash image, including
its RJMP/JMP at zero. No running CPU state is repaired when control reaches it.
"""
import argparse
import ctypes as C
import json
from pathlib import Path
import time

from test_wdt_models import Native, Config, Generated, Error, ROOT, build, v, timing


def main():
    if not __debug__:
        raise RuntimeError('Python assertions must remain enabled')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--avr-bin',type=Path,required=True)
    parser.add_argument('--library',type=Path,required=True)
    parser.add_argument('--output',type=Path,default=ROOT/'build/wdt-factory-verification.json')
    args=parser.parse_args()
    native=Native(args.library)
    report=dict(status='INCOMPLETE',hardware_access=False,cpu_models_patched=False,
                library_sha256=build.sha(args.library.read_bytes()),cases=[])
    args.output.parent.mkdir(parents=True,exist_ok=True)
    def save():args.output.write_text(json.dumps(report,indent=2)+'\n')
    save();started=time.monotonic()
    for mcu in build.TARGETS:
        for de in (True,False):
            for enabled in (True,False):
                folder=ROOT/'build/wdt-factory'/f'{mcu}-de{int(de)}-led{int(enabled)}'
                row=build.assemble(args.avr_bin,mcu,de,enabled,folder=folder)
                native.compare(row)
                config,out,error=Config(),Generated(),Error()
                native.lib.mat_config_defaults(C.byref(config))
                assert native.lib.mat_config_set_mcu(C.byref(config),mcu.encode(),C.byref(error)),error.message
                assert native.lib.mat_config_set_de_enabled(C.byref(config),de,C.byref(error)),error.message
                config.led_enabled=enabled;config.bus_address=37
                assert native.lib.mat_generate_image(C.byref(config),row['identity'],C.byref(out),C.byref(error)),error.message
                timing(row['cpu_hz']);profile=v.Profile(row)
                image=profile.image
                image.flash.clear();image.flash.update(enumerate(bytes(out.flash)))
                if out.factory_stub_bytes==4:
                    assert bytes(out.flash[:2])==b'\x0c\x94'
                    target=int.from_bytes(bytes(out.flash[2:4]),'little')*2
                    image.code[0]=('jmp',[],target)
                else:
                    encoder=v.prepare_templates.load_encoder()
                    image.code[0]=v.decode(encoder.base,0,int.from_bytes(bytes(out.flash[:2]),'little'))
                    target=image.code[0][2]&(row['flash']-1)
                assert target==row['symbols']['boot_enable']==out.boot_enable_address
                image.widths[0]=out.factory_stub_bytes
                handoffs=0;reset_cases=0
                for flags in range(16):
                    for mailbox in (0,0xffd3,0xffff):
                        machine=profile.fresh(flags=flags,mailbox=mailbox)
                        while machine.pc!=row['symbols']['select_start']:
                            if machine.pc==0:
                                handoffs+=1
                                assert not machine.io[0x21]&0x48 and machine.wd_period==float('inf')
                            machine.step()
                            assert machine.cycles<row['cpu_hz']//5,'Factory trampoline failed to return to discovery'
                        assert machine.wd_period==row['cpu_hz'] and machine.io[0x21]&8
                        assert machine.r[machine.zero_register]==0 and machine.uart_baud==row['rate']
                        v.select(machine)
                        assert machine.led_on==bool(enabled)
                        reset_cases+=1
                assert handoffs>0
                report['cases'].append(dict(mcu=mcu,de=de,led=enabled,
                    code_bytes=row['code_bytes'],code_sha256=row['code_sha256'],
                    reset_cases=reset_cases,executed_factory_handoffs=handoffs,status='PASS'))
                save()
                print('PASS factory',mcu,'DE',de,'LED',enabled,flush=True)
    report.update(status='PASS_FACTORY_TRAMPOLINES',images=len(report['cases']),
                  reset_cases=sum(r['reset_cases'] for r in report['cases']),
                  executed_factory_handoffs=sum(r['executed_factory_handoffs'] for r in report['cases']),
                  elapsed_seconds=round(time.monotonic()-started,3))
    save();print(args.output)


if __name__=='__main__':main()
