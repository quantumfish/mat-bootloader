#!/usr/bin/env python3
"""Auditable no-DE source derivation and GNU templates; original sources untouched.

The sole executable change is deletion of the three DE GPIO instructions.
UART RXEN gating, FIFO flushing, FE checks, BREAK and all protocol code remain.
GNU relocates the remaining branch/call instructions. Check mode needs no AVR tools.
"""
import argparse,hashlib,json,re,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
FAMILIES={
 'm8':('guard24_hold.S','atmega8',8192,0x1f00,64,'mat-guard24-discovery01-id24-256-r2-holdbreak-node'),
 'm16':('guard24_hold_m16.S','atmega16',16384,0x3f00,128,'mat-guard24-discovery01-id24-256-r2-holdbreak-m16-node'),
 'modern':('guard24_hold_modern.S',None,0,0,0,'mat-guard24-discovery01-id24-256-r4-modern-node')}
DEVICES={'atmega8l':('m8','atmega8',8192,0x1f00,64),'atmega16':('m16','atmega16',16384,0x3f00,128),
 'atmega88':('modern','atmega88',8192,0x1f00,64),'atmega168':('modern','atmega168',16384,0x3f00,128),
 'atmega328p':('modern','atmega328p',32768,0x7e00,128)}

def derived_source(family):
    original=ROOT/'firmware'/FAMILIES[family][0]
    text=original.read_text()
    text=re.sub(r'^/\*.*?\*/\s*','',text,count=1,flags=re.S)
    hooks=('    sbi IO(DDRD),PD2','    sbi IO(PORTD),PD2','    cbi IO(PORTD),PD2') if family=='m8' else ('    sbi IO(MAT_DE_DDR),MAT_DE_BIT','    sbi IO(MAT_DE_PORT),MAT_DE_BIT','    cbi IO(MAT_DE_PORT),MAT_DE_BIT')
    for hook in hooks:
        assert text.count(hook+'\n')==1,(family,hook)
        text=text.replace(hook+'\n','')
    if family=='m8':
        text=text.replace('MAT_LED_BIT < 3 || MAT_LED_BIT > 7','MAT_LED_BIT < 2 || MAT_LED_BIT > 7').replace('PD0 RX, PD1 TX and PD2 DE are reserved','PD0 RX and PD1 TX are reserved')
    else:
        text=text.replace('#if MAT_LED_ENABLED &&', '#if 0 && MAT_LED_ENABLED &&')
    text=text.replace('    /* Only DE=/RE is an ordinary GPIO output. TXEN overrides DDD1. */\n','')
    header=f'''/* GPL-3.0. Generated no-DE derivative of {original.name}.
 * Derived from Stefan Rueger urboot and MAT Guard24; GPL-3.0.
 * See tools/prepare_no_de_templates.py and refs/no-de-provenance.json.
 * Exactly three DE GPIO instructions are absent; USART RXEN gating remains.
 * UART-level connection requires suitable external electrical level shifting.
 * No physical qualification is implied. Original inputs are preserved exactly.
 */
'''
    return (header+text).encode()

def source_path(family):return ROOT/'firmware'/('guard24_no_de_'+family+'.S')

def assemble(avr_bin,mcu,enabled=True,rate=115200,led=('D',3),active=1,identity=0x123456,folder=None):
    family,target,flash,boot,page=DEVICES[mcu]
    folder=folder or ROOT/'build/gnu-no-de'/mcu/('led' if enabled else 'none');folder.mkdir(parents=True,exist_ok=True)
    def run(args):return subprocess.check_output([str(x) for x in args],stderr=subprocess.STDOUT,text=True)
    token=identity.to_bytes(3,'little');crc=0
    for byte in token:
        crc^=byte
        for _ in range(8):crc=((crc<<1)^(7 if crc&128 else 0))&255
    values=dict(F_CPU='7372800UL',BAUD_RATE=rate,UART2X=0,AUTOBAUD=0,START=boot,EEPROM=0,DUAL=0,VBL=0,FRILLS=0,PGMWRITEPAGE=0,BLINK=0,CHIP_ERASE=0,TEMPLATE=0,UARTNUM=0,WDTO='1S',MAILBOX_ENTRY=1,AUTOBAUD_TRAIN=0,MAT_STRICT_PAGE_LENGTH=1,MAT_WDTON_FUSE_PROGRAMMED=1,MAT_SOFTWARE_WATCHDOG_REQUIRED=1,MAT_DEVICE_ID=identity,MAT_DEVICE_CRC=crc,MAT_SOFTWARE_RX_GATING=1,MAT_DE_RE_TIED=1,MAT_LED_ENABLED=int(enabled),MAT_LED_PORT='PORT'+led[0],MAT_LED_DDR='DDR'+led[0],MAT_LED_BIT=led[1],MAT_LED_ACTIVE_HIGH=active)
    flags=['-mmcu='+target,'-Os','-nostartfiles','-nostdlib','-mrelax','-Wl,--relax',f'-Wl,--section-start=.text={boot:#x}']
    sections=['.text']
    if family=='m8':flags+=['-Wl,--section-start=.version=0x1ffa'];sections+=['.version']
    elif family=='m16':flags+=['-Wl,--section-start=.boot_padding=0x3ffa'];sections+=['.boot_padding']
    else:
        flags+=[f'-Wl,--section-start=.wrap={flash:#x}']
        if flash==32768:flags+=['-Wl,--section-start=.upper=0x7fa6'];sections+=['.upper']
    run([avr_bin/'avr-gcc.exe',*flags,*[f'-D{k}={v}' for k,v in values.items()],source_path(family),'-o',folder/'program.elf'])
    options=[part for section in sections for part in ('-j',section)]
    run([avr_bin/'avr-objcopy.exe',*options,'--set-section-flags','.version=alloc,load','--set-section-flags','.boot_padding=alloc,load','--gap-fill','0xff','--pad-to',hex(flash),'-O','binary',folder/'program.elf',folder/'program.bin'])
    data=(folder/'program.bin').read_bytes();assert len(data)==flash-boot
    listing=run([avr_bin/'avr-objdump.exe','-d',folder/'program.elf']);(folder/'disassembly.txt').write_text(listing)
    symbols={p[2]:int(p[0],16) for line in run([avr_bin/'avr-nm.exe','-n',folder/'program.elf']).splitlines() if len(p:=line.split())==3}
    size=sum(int(p[1]) for line in run([avr_bin/'avr-size.exe','-A',folder/'program.elf']).splitlines() if (p:=line.split()) and p[0] in ('.text','.upper'))
    assert size==((250 if enabled else 244) if family=='modern' else (244 if enabled else 238))
    return data,symbols,size

def header(records,sources):
    lines=['/* Generated by prepare_no_de_templates.py; GPL-3.0. */','#ifndef MAT_TEMPLATES_NO_DE_H','#define MAT_TEMPLATES_NO_DE_H','#include "templates.h"']
    for family,r in sources.items():lines += [f'#define MAT_BOOT_VERSION_NO_DE_{family.upper()} "{FAMILIES[family][5]}"',f'#define MAT_SOURCE_SHA256_NO_DE_{family.upper()} "{r["derived_sha256"]}"']
    for r in records:
        data=bytes.fromhex(r['hex']);s=r['symbols'];boot=r['boot_start'];name=r['name'];ids=[s[x]-boot for x in ('select_id0','select_id1','select_id2','select_crc')];led=[s[x]-boot for x in ('led_selected_off','led_selected_on','led_ddr_enable')] if r['enabled'] else [65535]*3
        lines += [f'static const uint8_t mat_template_no_de_{name}_bytes[{len(data)}] = {{']
        lines += ['    '+','.join(f'0x{x:02x}' for x in data[i:i+16])+',' for i in range(0,len(data),16)]+['};']
        lines += [f'static const mat_firmware_template mat_template_no_de_{name} = {{',f'    mat_template_no_de_{name}_bytes, "{r["sha256"]}",',f'    {r["code_bytes"]}u,0x{s["boot_enable"]:04x}u,0x{s["uart_baud_value"]-boot:04x}u,','    '+', '.join('{'+','.join(f'0x{x:04x}u' for x in values)+'}' for values in (ids,[65535]*3,led)),'};']
    return ('\n'.join(lines+['#endif',''])).encode()

def main():
    p=argparse.ArgumentParser();p.add_argument('--avr-bin',type=Path);p.add_argument('--write-generated',action='store_true');args=p.parse_args()
    sources={family:dict(original_file=desc[0],original_sha256=hashlib.sha256((ROOT/'firmware'/desc[0]).read_bytes()).hexdigest(),derived_sha256=hashlib.sha256(derived_source(family)).hexdigest()) for family,desc in FAMILIES.items()}
    for family in FAMILIES:
        if args.write_generated:source_path(family).write_bytes(derived_source(family))
        else:assert source_path(family).read_bytes()==derived_source(family)
    path=ROOT/'refs/no-de-provenance.json'
    if args.write_generated:
        assert args.avr_bin;records=[]
        for mcu in DEVICES:
            for enabled in (True,False):
                data,symbols,size=assemble(args.avr_bin,mcu,enabled)
                records.append(dict(name=mcu.replace('atmega','m').rstrip('lp')+('_led' if enabled else '_none'),mcu=mcu,enabled=enabled,boot_start=DEVICES[mcu][3],code_bytes=size,sha256=hashlib.sha256(data).hexdigest(),hex=data.hex(),symbols=symbols))
        record=dict(sources=sources,profiles=records,hardware_access=False,executable_change='Remove exactly startup DE DDR, transmit DE set and transmit DE clear; GNU relocates remaining instructions',compile_guard_changes='Allow PD2 LED on m8; disable LED/DE collision guard on m16/modern because DE is unused')
        path.write_text(json.dumps(record,indent=2)+'\n');(ROOT/'src/templates_no_de.h').write_bytes(header(records,sources))
    else:
        record=json.loads(path.read_text());assert record['sources']==sources
        assert (ROOT/'src/templates_no_de.h').read_bytes()==header(record['profiles'],sources)
        for r in record['profiles']:assert hashlib.sha256(bytes.fromhex(r['hex'])).hexdigest()==r['sha256']
    print('PASS no-DE sources/templates: exactly3 GPIO instructions removed; existing sources untouched')
if __name__=='__main__':main()
