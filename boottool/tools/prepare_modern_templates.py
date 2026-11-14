#!/usr/bin/env python3
"""Rebuild/check modern AVR templates. GNU is the assembler; models decode actual words."""
import argparse,hashlib,json,re,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'firmware/guard24_hold_modern.S'
VERSION='mat-guard24-discovery01-id24-256-r3-modern'
DEVICES={'atmega88':(8192,0x1f00,64,512),'atmega168':(16384,0x3f00,128,512),'atmega328p':(32768,0x7e00,128,1024)}
def assemble(avr_bin,mcu,enabled=True,rate=115200,de=('D',2),led=('D',3),active=1,identity=0x123456,folder=None):
    family={"atmega88p":"atmega88","atmega168p":"atmega168","atmega328":"atmega328p"}.get(mcu,mcu)
    flash,boot,page,ee=DEVICES[family];folder=folder or ROOT/'build/gnu-modern'/mcu/('led' if enabled else 'none');folder.mkdir(parents=True,exist_ok=True)
    def run(args):return subprocess.check_output([str(x) for x in args],stderr=subprocess.STDOUT,text=True)
    token=identity.to_bytes(3,'little');crc=0
    for b in token:
        crc^=b
        for _ in range(8):crc=((crc<<1)^(7 if crc&128 else 0))&255
    defs=dict(BAUD_RATE=rate,MAT_LED_ENABLED=int(enabled),MAT_LED_PORT='PORT'+led[0],MAT_LED_DDR='DDR'+led[0],MAT_LED_BIT=led[1],MAT_LED_ACTIVE_HIGH=active,MAT_DE_PORT='PORT'+de[0],MAT_DE_DDR='DDR'+de[0],MAT_DE_BIT=de[1],MAT_DEVICE_ID=hex(identity),MAT_DEVICE_CRC=hex(crc))
    cmd=[avr_bin/'avr-gcc.exe','-mmcu='+mcu,'-Os','-nostartfiles','-nostdlib','-mrelax','-Wl,--relax',f'-Wl,--section-start=.text={boot:#x}',f'-Wl,--section-start=.wrap={flash:#x}']
    if flash==32768:cmd+=['-Wl,--section-start=.upper=0x7fa6']
    cmd += [f'-D{k}={v}' for k,v in defs.items()]+[SOURCE,'-o',folder/'program.elf'];run(cmd)
    run([avr_bin/'avr-objcopy.exe','-j','.text','-j','.upper','--gap-fill','0xff','--pad-to',hex(flash),'-O','binary',folder/'program.elf',folder/'program.bin'])
    data=(folder/'program.bin').read_bytes();assert len(data)==flash-boot
    listing=run([avr_bin/'avr-objdump.exe','-d',folder/'program.elf']);(folder/'disassembly.txt').write_text(listing)
    symbols={parts[2]:int(parts[0],16) for line in run([avr_bin/'avr-nm.exe','-n',folder/'program.elf']).splitlines() if len(parts:=line.split())==3}
    sizes=run([avr_bin/'avr-size.exe','-A',folder/'program.elf'])
    code=sum(int(p[1]) for line in sizes.splitlines() if (p:=line.split()) and p[0] in ('.text','.upper'));assert code==(256 if enabled else 250),(mcu,enabled,code)
    return data,symbols,code

def outputs(records):
    sha=hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    lines=['/* GNU-generated; see tools/prepare_modern_templates.py and refs/modern-provenance.json. */','#ifndef MAT_TEMPLATES_MODERN_H','#define MAT_TEMPLATES_MODERN_H','#include "templates.h"',f'#define MAT_BOOT_VERSION_MODERN "{VERSION}"',f'#define MAT_SOURCE_SHA256_MODERN "{sha}"']
    for r in records:
        name=r['name'];data=bytes.fromhex(r['hex']);s=r['symbols'];boot=r['boot_start']
        lines += [f'static const uint8_t mat_template_{name}_bytes[{len(data)}] = {{']
        lines += ['    '+','.join(f'0x{x:02x}' for x in data[i:i+16])+',' for i in range(0,len(data),16)]+['};']
        ids=[s[k]-boot for k in ('select_id0','select_id1','select_id2','select_crc')];de=[2,s['putch']-boot+2,s['tx_wait']-boot+6];led=[s[k]-boot for k in ('led_selected_off','led_selected_on','led_ddr_enable')] if r['enabled'] else [65535]*3
        r.update(id_offsets=ids,de_offsets=de,led_offsets=led)
        lines += [f'static const mat_firmware_template mat_template_{name} = {{',f'    mat_template_{name}_bytes, "{r["sha256"]}",',f'    {r["code_bytes"]}u,0x{s["boot_enable"]:04x}u,0x{s["uart_baud_value"]-boot:04x}u,','    '+', '.join('{'+','.join(f'0x{x:04x}u' for x in v)+'}' for v in (ids,de,led)),'};']
    lines += ['#endif',''];return '\n'.join(lines).encode()
def main():
    p=argparse.ArgumentParser();p.add_argument('--avr-bin',type=Path);p.add_argument('--write-generated',action='store_true');a=p.parse_args();dest=ROOT/'refs/modern-provenance.json'
    if a.write_generated:
        assert a.avr_bin
        records=[]
        for mcu,(flash,boot,page,ee) in DEVICES.items():
            for enabled in (True,False):
                data,s,code=assemble(a.avr_bin,mcu,enabled)
                records.append(dict(name=mcu.replace('atmega','m').rstrip('p')+('_led' if enabled else '_none'),mcu=mcu,enabled=enabled,boot_start=boot,boot_bytes=len(data),code_bytes=code,sha256=hashlib.sha256(data).hexdigest(),hex=data.hex(),symbols=s))
        header=outputs(records);(ROOT/'src/templates_modern.h').write_bytes(header)
        dest.write_text(json.dumps(dict(source_sha256=hashlib.sha256(SOURCE.read_bytes()).hexdigest(),version=VERSION,hardware_access=False,profiles=records),indent=2)+'\n')
    else:
        record=json.loads(dest.read_text());assert record['source_sha256']==hashlib.sha256(SOURCE.read_bytes()).hexdigest()
        assert (ROOT/'src/templates_modern.h').read_bytes()==outputs(record['profiles'])
        for r in record['profiles']:assert hashlib.sha256(bytes.fromhex(r['hex'])).hexdigest()==r['sha256']
    print('PASS modern templates: executable256/250, sections256/256/512 bytes')
if __name__=='__main__':main()
