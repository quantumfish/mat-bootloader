"""Compare rounded normal-UART operands against GNU for all five geometries.

This is assembly/generator validation, not UART timing or silicon validation.
"""
import argparse
import json
from pathlib import Path
from test_wdt_models import Native,build

p=argparse.ArgumentParser()
p.add_argument('--library',type=Path,required=True)
p.add_argument('--avr-bin',type=Path,required=True)
p.add_argument('--output',type=Path,required=True)
a=p.parse_args()
n=Native(a.library)
cases=[]
expected={4000000:(9600,19200),8000000:(9600,19200,38400),
          12000000:(9600,19200,57600),16000000:(9600,19200,38400),
          20000000:(9600,19200,38400,57600,115200)}
for mcu in ('atmega8','atmega16','atmega88','atmega168','atmega328p'):
    for hz,rates in expected.items():
        if hz==20000000 and mcu in ('atmega8','atmega16'):continue
        for rate in rates:
            row=build.assemble(a.avr_bin,mcu,cpu_hz=hz,rate=rate)
            match=n.compare(row)
            divider=(hz+8*rate)//(16*rate)
            assert row['code_bytes']==256
            cases.append(dict(mcu=mcu,cpu_hz=hz,baud=rate,ubrr=divider-1,
                              actual_baud=hz/(16*divider),
                              error_percent=(hz/(16*divider)/rate-1)*100,
                              code_bytes=row['code_bytes'],**match))
report=dict(status='PASS_NORMAL_UART_GNU_NATIVE',u2x=False,maximum_error_percent=2,
            hardware_access=False,images=len(cases),cases=cases,
            source_sha256={k:v['sha256'] for k,v in json.loads(build.PROVENANCE.read_text())['sources'].items()})
a.output.parent.mkdir(parents=True,exist_ok=True)
a.output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
print('PASS',len(cases),'rounded normal-UART GNU/native images, 256 bytes each')
