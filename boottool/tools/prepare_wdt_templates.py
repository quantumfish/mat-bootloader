#!/usr/bin/env python3
"""Build or verify current WDT-off templates from standalone GNU AVR sources.

--check needs no compiler or hardware. --write-generated requires --avr-bin and
rebuilds every template. The previous source/encoder evidence remains immutable.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[1]
VERSION='mat-guard24-discovery01-id24-256-r7-power-wdt-off-'
ALIASES={'atmega8l':'atmega8','atmega16l':'atmega16'}
TARGETS=('atmega8','atmega8l','atmega16','atmega16l','atmega16a','atmega88','atmega88p','atmega168','atmega168p','atmega328','atmega328p','atmega328pb')
BASES=('atmega8','atmega16','atmega88','atmega168','atmega328p')
PROVENANCE=ROOT/'refs/wdt-off-provenance.json'

def sha(data):return hashlib.sha256(data).hexdigest()
def crc8(data):
    value=0
    for byte in data:
        value^=byte
        for _ in range(8):value=((value<<1)^(7 if value&128 else 0))&255
    return value
def geometry(mcu):
    target=ALIASES.get(mcu,mcu)
    if target not in ('atmega8','atmega16','atmega16a','atmega88','atmega88p','atmega168','atmega168p','atmega328','atmega328p','atmega328pb'):
        raise ValueError('Unsupported MCU: '+mcu)
    family='m8' if target=='atmega8' else 'm16' if target in ('atmega16','atmega16a') else 'modern'
    flash=32768 if '328' in target else 16384 if '168' in target or family=='m16' else 8192
    return dict(target=target,family=family,flash=flash,boot=flash-(512 if flash==32768 else 256),
                page=64 if family=='m8' or target.startswith('atmega88') else 128,
                ramend=0x45f if family!='modern' else 0x8ff if flash==32768 else 0x4ff,
                eeprom=1024 if flash==32768 else 512)
def source_path(family,de):return ROOT/'firmware'/f'guard24_wdt_off_{family}_{"de" if de else "node"}.S'
def version(family,de):return VERSION+family+('' if de else '-node')
def run(command):
    result=subprocess.run([str(x) for x in command],capture_output=True,text=True)
    if result.returncode:raise RuntimeError('GNU AVR failed:\n'+result.stdout+result.stderr)
    return result.stdout

def assemble(avr_bin,mcu,de=True,enabled=True,rate=115200,de_pin=('D',2),led=('D',3),active=1,identity=0x123456,cpu_hz=7372800,folder=None):
    geo=geometry(mcu);family=geo['family'];source=source_path(family,de)
    divider=(cpu_hz+8*rate)//(16*rate)
    if not 1<=divider<=256 or abs(cpu_hz-16*rate*divider)*100>2*16*rate*divider:raise ValueError('Normal UART divider exceeds 2% error')
    folder=folder or ROOT/'build/wdt-gnu'/f'{mcu}-{cpu_hz}-{rate}-de{int(de)}-led{int(enabled)}-{led[0]}{led[1]}-a{active}-id{identity:06X}'
    folder.mkdir(parents=True,exist_ok=True)
    defs=dict(F_CPU=str(cpu_hz)+'UL',BAUD_RATE=rate,UART2X=0,AUTOBAUD=0,START=geo['boot'],
        EEPROM=0,DUAL=0,VBL=0,FRILLS=0,PGMWRITEPAGE=0,BLINK=0,CHIP_ERASE=0,TEMPLATE=0,
        UARTNUM=0,WDTO='1S',MAILBOX_ENTRY=1,AUTOBAUD_TRAIN=0,MAT_STRICT_PAGE_LENGTH=1,
        MAT_WDTON_FUSE_PROGRAMMED=0,MAT_SOFTWARE_WATCHDOG_REQUIRED=1,
        MAT_DEVICE_ID=identity,MAT_DEVICE_CRC=crc8(identity.to_bytes(3,'little')),
        MAT_SOFTWARE_RX_GATING=1,MAT_DE_RE_TIED=1,MAT_LED_ENABLED=int(enabled),
        MAT_LED_PORT='PORT'+led[0],MAT_LED_DDR='DDR'+led[0],MAT_LED_BIT=led[1],MAT_LED_ACTIVE_HIGH=active,
        MAT_DE_PORT='PORT'+de_pin[0],MAT_DE_DDR='DDR'+de_pin[0],MAT_DE_BIT=de_pin[1])
    command=[avr_bin/'avr-gcc.exe','-mmcu='+geo['target'],'-Os','-nostartfiles','-nostdlib','-mrelax','-Wl,--relax',
        f'-Wl,--section-start=.text={geo["boot"]:#x}',f'-Wl,--section-start=.wrap={geo["flash"]:#x}',
        *[f'-D{k}={v}' for k,v in defs.items()],source,'-o',folder/'program.elf']
    run(command)
    elf=folder/'program.elf'
    symbols={p[2]:int(p[0],16) for line in run([avr_bin/'avr-nm.exe','-n',elf]).splitlines() if len(p:=line.split())==3}
    size=int(re.search(r'^\.text\s+(\d+)',run([avr_bin/'avr-size.exe','-A',elf]),re.M).group(1))
    run([avr_bin/'avr-objcopy.exe','-j','.text','-O','binary',elf,folder/'code.bin'])
    run([avr_bin/'avr-objcopy.exe','-j','.text','-O','ihex',elf,folder/'boot.hex'])
    code=(folder/'code.bin').read_bytes();assert len(code)==size<=256
    boot=code+b'\xff'*(geo['flash']-geo['boot']-size)
    (folder/'boot.bin').write_bytes(boot);(folder/'program.bin').write_bytes(boot)
    (folder/'symbols.json').write_text(json.dumps(symbols,indent=2)+'\n')
    (folder/'disassembly.txt').write_text(run([avr_bin/'avr-objdump.exe','-d',elf]))
    result=dict(mcu=mcu,**geo,de=de,de_pin=list(de_pin),led=list(led) if enabled else None,enabled=enabled,active=active,
        cpu_hz=cpu_hz,rate=rate,identity=identity,code_bytes=size,code_sha256=sha(code),boot_sha256=sha(boot),
        source=str(source),source_sha256=sha(source.read_bytes()),folder=str(folder),
        version=version(family,de),symbols=symbols,hex=boot.hex(),command=[str(x) for x in command])
    (folder/'build.json').write_text(json.dumps(result,indent=2)+'\n')
    return result

def template_record(row):
    r={key:row[key] for key in ('mcu','family','de','enabled','code_bytes','symbols','hex','source_sha256','version')}
    base='m8' if row['family']=='m8' else 'm16' if row['family']=='m16' else 'm'+str(row['flash']//1024 if row['flash']!=32768 else 328)
    if row['family']=='modern':base={8192:'m88',16384:'m168',32768:'m328'}[row['flash']]
    r.update(name=base+('_led' if row['enabled'] else '_none'),boot_start=row['boot'],boot_bytes=row['flash']-row['boot'],
             sha256=row['boot_sha256'],profile='led' if row['enabled'] else 'none',boot_enable=row['symbols']['boot_enable'])
    s=row['symbols'];boot=row['boot']
    r['id_offsets']=[s[k]-boot for k in ('select_id0','select_id1','select_id2','select_crc')]
    r['de_offsets']=[2,s['putch']-boot+2,s['tx_wait']-boot+(6 if row['family']=='modern' else 4)] if row['de'] else [65535]*3
    r['led_offsets']=[s[k]-boot for k in ('led_selected_off','led_selected_on','led_ddr_enable')] if row['enabled'] else [65535]*3
    r['baud_offset']=s['uart_baud_value']-boot
    data=bytes.fromhex(r['hex'])
    r['id_words']=[int.from_bytes(data[x:x+2],'little') for x in r['id_offsets']]
    r['wait_offset']=s['initial_wait_value']-boot if row['family']!='modern' else 65535
    r['break_offset']=s['break_decrement']-boot if row['family']=='modern' else 65535
    assert int.from_bytes(data[r['baud_offset']:r['baud_offset']+2],'little')==0xe083
    if row['de']:
        io=0x12 if row['family']=='m8' else 0x12 if row['family']=='m16' else 0x0b
        for offset,word in zip(r['de_offsets'],(0x9a00|((io-1)<<3)|2,0x9a00|(io<<3)|2,0x9800|(io<<3)|2)):
            assert int.from_bytes(data[offset:offset+2],'little')==word,(row['mcu'],offset,hex(word))
    return r

STRUCT='''typedef struct {
    const uint8_t *bytes;
    const char *sha256;
    unsigned code_bytes;
    uint16_t boot_enable;
    uint16_t baud_offset;
    uint16_t id_offsets[4];
    uint16_t de_offsets[3];
    uint16_t led_offsets[3];
    uint16_t id_words[4];
    uint16_t wait_offset;
    uint16_t break_offset;
} mat_firmware_template;'''

def header(rows,sources,kind):
    guard='MAT_WDT_TEMPLATES_'+kind.upper()+'_H'
    lines=['/* GNU-generated current WDT-off code; tools/prepare_wdt_templates.py; GPL-3.0. */',
           '#ifndef '+guard,'#define '+guard]
    if kind=='m8':lines+=['#include <stdint.h>',STRUCT]
    else:lines+=['#include "templates.h"']
    for key,source in sources.items():
        family,de=source['family'],source['de']
        if kind=='node' and not de:macro='NO_DE_'+family.upper()
        elif kind==family and de and family!='m8':macro=family.upper()
        else:continue
        lines += [f'#define MAT_BOOT_VERSION_{macro} "{source["version"]}"',f'#define MAT_SOURCE_SHA256_{macro} "{source["sha256"]}"']
    for r in rows:
        if kind=='node' and r['de'] or kind!='node' and (not r['de'] or r['family']!=kind):continue
        name=('no_de_' if not r['de'] else '')+r['name']
        if kind=='m8':name=r['profile']
        blob=bytes.fromhex(r['hex'])
        lines += [f'static const uint8_t mat_template_{name}_bytes[{len(blob)}] = {{']
        lines += ['    '+','.join(f'0x{x:02x}' for x in blob[i:i+16])+',' for i in range(0,len(blob),16)]+['};']
        fields=[r['id_offsets'],r['de_offsets'],r['led_offsets']]
        lines += [f'static const mat_firmware_template mat_template_{name} = {{',
            f'    mat_template_{name}_bytes, "{r["sha256"]}",',
            f'    {r["code_bytes"]}u,0x{r["boot_enable"]:04x}u,0x{r["baud_offset"]:04x}u,',
            '    '+', '.join('{'+','.join(f'0x{x:04x}u' for x in values)+'}' for values in fields)+',',
            '    {'+','.join(f'0x{x:04x}u' for x in r['id_words'])+'},',
            f'    0x{r["wait_offset"]:04x}u,0x{r["break_offset"]:04x}u','};']
    return ('\n'.join(lines+['#endif',''])).encode()

def sources():
    return {family+'_'+('de' if de else 'node'):dict(family=family,de=de,version=version(family,de),
            path=source_path(family,de).relative_to(ROOT).as_posix(),sha256=sha(source_path(family,de).read_bytes()))
            for family in ('m8','m16','modern') for de in (True,False)}

def generated(record):
    rows=record['profiles'];src=record['sources']
    result={ROOT/'src'/filename:header(rows,src,kind) for kind,filename in
            (('m8','templates.h'),('m16','templates_m16.h'),('modern','templates_modern.h'),('node','templates_no_de.h'))}
    public=ROOT/'include/mat_boottool.h'
    public_text=public.read_text()
    for macro,value in (('MAT_BOOT_VERSION',src['m8_de']['version']),('MAT_SOURCE_SHA256',src['m8_de']['sha256'])):
        public_text=re.sub(r'(#define '+macro+r') "[^"]+"',lambda m:m[1]+' "'+value+'"',public_text)
    result[public]=public_text.encode()
    for path in sorted((ROOT/'examples').glob('*.json')):
        config=json.loads(path.read_text());family=geometry(config['mcu'])['family']
        de=config['rs485'].get('de')
        source=src[family+('_de' if de is not None and de.get('enabled',True) else '_node')]
        config['bootloader']={'version':source['version'],'source_sha256':source['sha256']}
        result[path]=(json.dumps(config,indent=2)+'\n').encode()
    for family in ('m16','modern'):
        source=src[family+'_de']
        data=dict(source_sha256=source['sha256'],version=source['version'],source_path=source['path'],
                  hardware_access=False,profiles=[r for r in rows if r['family']==family and r['de']])
        result[ROOT/'refs'/f'{family}-provenance.json']=(json.dumps(data,indent=2)+'\n').encode()
    nodes={family:dict(original_file=src[family+'_de']['path'].split('/')[-1],
                       original_sha256=src[family+'_de']['sha256'],derived_sha256=src[family+'_node']['sha256'],
                       source_path=src[family+'_node']['path'],version=src[family+'_node']['version'])
           for family in ('m8','m16','modern')}
    data=dict(sources=nodes,profiles=[r for r in rows if not r['de']],hardware_access=False,
        executable_change='Separate WDT-off no-DE sources; USART RX gating, FE, BREAK, flash guard and ID24 remain')
    result[ROOT/'refs/no-de-provenance.json']=(json.dumps(data,indent=2)+'\n').encode()
    return result

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true')
    parser.add_argument('--avr-bin',type=Path)
    parser.add_argument('--write-generated',action='store_true')
    args=parser.parse_args()
    if args.write_generated:
        if not args.avr_bin:parser.error('--write-generated requires --avr-bin')
        rows=[template_record(assemble(args.avr_bin,mcu,de,enabled)) for mcu in BASES for de in (True,False) for enabled in (True,False)]
        record=dict(status='GNU_WDT_OFF_TEMPLATES',hardware_access=False,sources=sources(),profiles=rows,
                    compiler=run([args.avr_bin/'avr-gcc.exe','--version']).splitlines()[0],
                    contract='WDT1s in boot; disabled at application entry; WDTON unprogrammed where present; current profiles only')
        PROVENANCE.write_text(json.dumps(record,indent=2)+'\n')
        for path,data in generated(record).items():path.write_bytes(data)
    else:
        record=json.loads(PROVENANCE.read_text());assert record['sources']==sources(),'Changed current source'
        assert len(record['profiles'])==20
        for row in record['profiles']:
            blob=bytes.fromhex(row['hex']);assert sha(blob)==row['sha256'] and 0<row['code_bytes']<=256
            assert len(blob)==row['boot_bytes'] and blob[row['code_bytes']:]==b'\xff'*(len(blob)-row['code_bytes'])
        for path,data in generated(record).items():assert path.read_bytes()==data,'Stale generated file: '+str(path)
    print('PASS current GNU WDT-off templates: 20 variants, all code <=256 bytes')
if __name__=='__main__':main()
