"""Power-entry phase checks without LED, at the shortest supported windows."""
import argparse
import json
from pathlib import Path
from test_slow_zero_break import ROOT, build, timing, v, phase_sweep

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--avr-bin',required=True,type=Path)
    parser.add_argument('--output',type=Path,default=ROOT/'build/power-no-led.json')
    args=parser.parse_args()
    report=dict(status='INCOMPLETE',hardware_access=False,profiles=[])
    def save():args.output.write_bytes((json.dumps(report,indent=2)+'\n').encode())
    save()
    for mcu,hz in (('atmega8l',8000000),('atmega16',16000000),
                   ('atmega88',20000000),('atmega168',20000000),('atmega328p',20000000)):
        for de in (True,False):
            row=build.assemble(args.avr_bin,mcu,de=de,enabled=False,cpu_hz=hz,rate=250000,
                folder=ROOT/'build/power-no-led'/f'{mcu}-de{int(de)}')
            timing(hz)
            report['profiles'].append(dict(mcu=mcu,cpu_hz=hz,de=de,led=False,
                code_bytes=row['code_bytes'],code_sha256=row['code_sha256'],
                phases=phase_sweep(v.Profile(row),hz)))
            save();print('PASS no-LED power entry',mcu,de,flush=True)
    report['status']='PASS_NO_LED_POWER_ENTRY';save()

if __name__=='__main__':main()
