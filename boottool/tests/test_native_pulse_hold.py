#!/usr/bin/env python3
"""Model truncated native BREAK: a single10msLOW fails long hold; pulses work."""
import argparse
import json
from pathlib import Path
import time

import test_slow_zero_break as t
from test_wdt_models import ROOT,build,v,timing


def main():
    if not __debug__:raise RuntimeError('Assertions must remain enabled')
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--avr-bin',type=Path,required=True)
    p.add_argument('--output',type=Path,default=ROOT/'build/native-pulse-hold/verification.json')
    args=p.parse_args();args.output.parent.mkdir(parents=True,exist_ok=True)
    report=dict(status='INCOMPLETE',hardware_access=False,production_modified=False,profiles=[],
        low_ms=10,high_ms=[70,100,200],
        proof='64 real stable hold/idle loop iterations before bounded event-free peripheral time advance; no CPU/register/PC repair.',
        limitations=['Short parser-reset/reSELECT oracle does not prove continuous physical BREAK.',
            'Counterexample uses an ordinary app, not a factory trampoline that can hide watchdog reset.',
            'Repeated pulses require bounded scheduling and actual LOW duration accepted by the selected MCU; physical driver/adapter behavior is not modeled.',
            'Periodic pulses do not guarantee entry after power-on/brownout; explicit EXTRF/mailbox or existing boot session is required.'])
    def save():args.output.write_text(json.dumps(report,indent=2)+'\n')
    save();started=time.monotonic()
    specs=[(mcu,hz,de,115200 if hz in (3686400,7372800) else 250000) for mcu,hz,de in t.specifications()]
    specs += [(mcu,3686400,True,9600) for mcu in ('atmega8l','atmega16','atmega88','atmega168','atmega328p')]
    states=('unselected','selected','parked','discovery-upper','discovery-presence','write-partial','write-bad-eop')
    for mcu,hz,de,rate in specs:
        row=build.assemble(args.avr_bin,mcu,de=de,led=('D',5),cpu_hz=hz,rate=rate,
            folder=ROOT/'build/native-pulse-hold'/f'{mcu}-{hz}-{rate}-de{int(de)}')
        timing(hz);profile=v.Profile(row)
        result=dict(mcu=mcu,cpu_hz=hz,baud=rate,de=de,code_sha256=row['code_sha256'],cases=[])
        # The same short LOW that passes the parser-reset oracle does not
        # prevent watchdog expiry when the adapter silently releases the line.
        m=t.prepare(profile,'selected');t.pulse(m,hz,hz//200,low_ms=10)
        v.timeout(m)
        reset=profile.fresh(flags=8);reset.ram[:]=m.ram
        reset.run_until(lambda:reset.pc==0)
        assert reset.wd_period==float('inf') and not reset.io[0x21]&8
        result['single_pulse_then_high']=dict(status='EXPECTED_LOSS_OF_HOLD',watchdog_reset=True,application_wdt_off=True)
        for state in states:
            for high in (70,100,200):
                m=t.prepare(profile,state);qualification=[]
                for _ in range(2):qualification.append(t.pulse(m,hz,hz*high//1000,low_ms=10))
                v.select(m);assert m.led_on
                result['cases'].append(dict(state=state,high_ms=high,pulses=2,
                    qualification_cycles=qualification,no_tx_or_flash_write=True,select_after_series=True,status='PASS'))
        result['status']='PASS_PERIODIC_WITH_SINGLE_PULSE_COUNTEREXAMPLE'
        report['profiles'].append(result);save()
        print('PASS native pulses',mcu,hz,rate,'DE',de,flush=True)
    report.update(status='PASS_WITH_SINGLE_PULSE_COUNTEREXAMPLE',profiles_count=len(report['profiles']),
        session_cases=sum(len(r['cases']) for r in report['profiles']),
        modeled_pulses=sum(c['pulses'] for r in report['profiles'] for c in r['cases']),
        single_pulse_counterexamples=len(report['profiles']),elapsed_seconds=round(time.monotonic()-started,3))
    save();print(args.output)


if __name__=='__main__':main()
