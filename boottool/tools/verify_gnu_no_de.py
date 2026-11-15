#!/usr/bin/env python3
"""Independently assemble no-DE images and compare every byte with the C generator."""
import argparse,hashlib,json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'tests'))
from test_no_de_model import Generator,prepared
def main():
    p=argparse.ArgumentParser();p.add_argument('--library',type=Path,required=True);p.add_argument('--avr-bin',type=Path,required=True);args=p.parse_args()
    args.output_root=ROOT/'build/gnu-no-de-verification'
    rows=[]
    # Generator performs raw AVR-word decoding as well as the GNU byte comparison.
    for mcu in prepared.DEVICES:
        gen=Generator(args,mcu)
        for rate in (9600,19200,38400,57600,115200,230400,460800):
            for led,active in ((('D',2),1),(('D',2),0),(('C',5),0),(None,1)):
                out,image,_=gen.make(rate,led,active)
                rows.append(dict(mcu=mcu,baud=rate,led=led,active=active,code_bytes=out.code_bytes,boot_bytes=out.boot_bytes,sha256=hashlib.sha256(image.binary).hexdigest()))
        print('PASS GNU no-DE',mcu,28,'images',flush=True)
    (ROOT/'build/gnu-no-de-verification.json').write_text(json.dumps(dict(status='PASS_GNU_NO_DE',hardware_access=False,images=rows),indent=2)+'\n')
    print('PASS GNU no-DE',len(rows),'C-generated images match independent assembly')
if __name__=='__main__':main()
