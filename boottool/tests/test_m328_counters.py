#!/usr/bin/env python3
"""Exhaustive r5 READ counts and WRITE low-address bits on generated AVR words.

Both DE and no-DE modes use the C generator, independent GNU byte comparison,
and the existing peripheral model. PAGE WRITE requires all offset bits zero.
No device is opened; this is not silicon or electrical qualification.
"""
import argparse
import hashlib
import json
from pathlib import Path
import time

import test_modern_model as bus
import test_no_de_model as serial
from support_modern import geometry

ROOT = Path(__file__).resolve().parents[1]


def run_mode(args, de_enabled):
    geometry.configure(32768,0x7e00,128,0x8ff,1024,0x7000)
    if de_enabled:
        generator=bus.Generator(args.library,args.avr_bin,'atmega328p')
        profile=generator.make(rate=460800)
        device=bus.ready(profile,erase_cycles=64,write_cycles=64)
        exchange,select=bus.exchange,bus.select
    else:
        generator=serial.Generator(args,'atmega328p')
        profile=generator.make(rate=460800)
        device=generator.ready(profile,erase_cycles=64,write_cycles=64)
        exchange,select=serial.exchange,serial.select
    select(device)
    start=time.monotonic()
    checks={}
    for length in range(256):
        count=length or 256
        for address in (0x123,0x8000):
            expected=bytes(device.flash[address:address+count]) if address<0x8000 else bytes([37])*count
            exchange(device,bytes([3,address&255,address>>8,length,32]),b'\x20'+expected+b'\x2e')
    checks['all_256_read_lengths_flash_and_info']=512
    for address in (0x1fff,0x3fff,0x7eff,0x7f00,0x7fff):
        for count in (1,2,127,128,255,256):
            expected=bytes(device.flash[address:min(address+count,0x8000)])
            expected+=bytes([37])*(count-len(expected))
            exchange(device,bytes([3,address&255,address>>8,count&255,32]),b'\x20'+expected+b'\x2e')
    checks['read_address_boundary_lengths']=30
    for low in range(256):
        address=0x500+low
        base=address&~127
        payload=bytes((low*37+i*19)&255 for i in range(128))
        before=bytes(device.flash)
        action_start=len(device.spm_actions)
        exchange(device,bytes([2,low,5,128])+payload+b'\x20',b'\x20\x2e')
        assert bytes(device.flash[base:base+128])==payload
        assert bytes(device.flash[:base])==before[:base]
        assert bytes(device.flash[base+128:])==before[base+128:]
        assert device.spm_actions[action_start:]==[(3,base),(5,base)]
        exchange(device,bytes([3,base&255,base>>8,128,32]),b'\x20'+payload+b'\x2e')
    checks['all_256_write_address_low_bytes_with_readback']=256
    for address in (0x7d80,0x7d81,0x7dfe,0x7dff,0x7e00,0x7e01,0x7e7f,0x7fff,0x8000,0xffff):
        payload=bytes((address+i*23)&255 for i in range(128))
        before=bytes(device.flash)
        action_start=len(device.spm_actions)
        exchange(device,bytes([2,address&255,address>>8,128])+payload+b'\x20',b'\x20\x2e')
        if address<0x7e00:
            base=address&~127
            assert bytes(device.flash[base:base+128])==payload
            assert bytes(device.flash[:base])==before[:base]
            assert bytes(device.flash[base+128:])==before[base+128:]
            assert device.spm_actions[action_start:]==[(3,base),(5,base)]
        else:
            assert bytes(device.flash)==before and len(device.spm_actions)==action_start
    checks['last_application_page_and_reserved_boundaries']=10
    source=ROOT/'firmware'/('guard24_hold_modern.S' if de_enabled else 'guard24_no_de_modern.S')
    report=dict(status='PASS_M328_COUNTER_ALIGNMENT_MODEL',de_enabled=de_enabled,
                code_bytes=profile[0].code_bytes,source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                checks=checks,seconds=round(time.monotonic()-start,3))
    print('PASS m328 counters/alignment', 'DE' if de_enabled else 'no-DE',report['seconds'],'seconds',flush=True)
    return report


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--library',type=Path,required=True)
    parser.add_argument('--avr-bin',type=Path,required=True)
    args=parser.parse_args()
    path=ROOT/'build/m328-counter-verification.json'
    path.write_text(json.dumps(dict(status='INCOMPLETE'))+'\n')
    reports=[run_mode(args,enabled) for enabled in (True,False)]
    path.write_text(json.dumps(dict(status='PASS_M328_COUNTER_ALIGNMENT_MODEL',hardware_access=False,
                                   physical_tests=False,profiles=reports),indent=2)+'\n')


if __name__=='__main__':
    main()
