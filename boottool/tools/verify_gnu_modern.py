#!/usr/bin/env python3
"""Compare the C generator against independent GNU AVR assembly, offline."""
import argparse,ctypes as C,hashlib,json,sys
from pathlib import Path
import prepare_modern_templates as prepared
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tests'))
from test_firmware_model import Config,Generated,Error,Pin

def main():
    p=argparse.ArgumentParser();p.add_argument('--avr-bin',type=Path,required=True)
    p.add_argument('--library',type=Path,default=ROOT/'build/windows/verification/matboottool_core.dll')
    args=p.parse_args();dll=C.CDLL(str(args.library.resolve()))
    dll.mat_config_defaults.argtypes=[C.POINTER(Config)]
    dll.mat_config_set_mcu.argtypes=[C.POINTER(Config),C.c_char_p,C.POINTER(Error)]
    dll.mat_generate_image.argtypes=[C.POINTER(Config),C.c_uint32,C.POINTER(Generated),C.POINTER(Error)]
    output=ROOT/'build/gnu-modern-verification';output.mkdir(parents=True,exist_ok=True)
    report=dict(status='INCOMPLETE',hardware_access=False,source_sha256=hashlib.sha256(prepared.SOURCE.read_bytes()).hexdigest(),images=[])
    dest=output/'verification.json';dest.write_text(json.dumps(report,indent=2)+'\n')
    for mcu in ('atmega88','atmega88p','atmega168','atmega168p','atmega328','atmega328p'):
        for rate in (9600,19200,38400,57600,115200,230400,460800):
            for index,(de,led,level) in enumerate(((('D',2),('D',5),1),(('B',3),('C',5),0),(('C',0),('D',2),1),(('B',5),None,1))):
                c,out,e=Config(),Generated(),Error();dll.mat_config_defaults(C.byref(c))
                assert dll.mat_config_set_mcu(C.byref(c),mcu.encode(),C.byref(e)),e.message
                c.rs485_baud=rate;c.de=Pin(de[0].encode(),de[1]);c.led_enabled=led is not None;c.led_active_level=level
                if led:c.led=Pin(led[0].encode(),led[1])
                assert dll.mat_generate_image(C.byref(c),0x123456,C.byref(out),C.byref(e)),e.message
                data,symbols,size=prepared.assemble(args.avr_bin,mcu,led is not None,rate,de,led or ('D',3),level,folder=output/mcu/str(rate)/str(index))
                assert data==bytes(out.flash[out.boot_start:]) and size==out.code_bytes
                report['images'].append(dict(mcu=mcu,baud=rate,de=de,led=led,active=level,code_bytes=size,boot_bytes=len(data),sha256=hashlib.sha256(data).hexdigest()))
        print('PASS modern GNU',mcu,28,'profiles',flush=True)
    report['status']='PASS_GNU_MODERN';dest.write_text(json.dumps(report,indent=2)+'\n')
    print('PASS GNU modern:',len(report['images']),'images match C generator; code256/250, reserve256/256/512')
if __name__=='__main__':main()
