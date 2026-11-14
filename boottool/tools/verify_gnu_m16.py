#!/usr/bin/env python3
"""Independently GNU-assemble the ATmega16 256-byte port; no device access."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import prepare_m16_templates as prepared

ROOT = Path(__file__).resolve().parents[1]
RATES = (9600,19200,38400,57600,115200,230400,460800)
PROFILES = ((True,'D',3,1),(True,'D',3,0),(True,'D',5,1),(True,'A',0,1),
            (True,'B',7,0),(True,'C',5,1),(True,'D',7,1),(False,'D',3,1))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--avr-bin', type=Path, required=True)
    args = parser.parse_args()
    enc = prepared.encoder()
    source = prepared.SOURCE
    output = ROOT/'build/gnu-m16'
    output.mkdir(parents=True,exist_ok=True)
    records = []
    for enabled,port,pin,level in PROFILES:
        name = f'led_P{port}{pin}_{level}' if enabled else 'led_none'
        for rate in RATES:
            folder = output/name/f'baud_{rate}'
            folder.mkdir(parents=True,exist_ok=True)
            elf = folder/'program.elf'
            values = dict(F_CPU='7372800UL',BAUD_RATE=rate,UART2X=0,AUTOBAUD=0,START='0x3f00',
                EEPROM=0,DUAL=0,VBL=0,FRILLS=0,PGMWRITEPAGE=0,BLINK=0,CHIP_ERASE=0,TEMPLATE=0,
                UARTNUM=0,WDTO='1S',MAILBOX_ENTRY=1,AUTOBAUD_TRAIN=0,MAT_STRICT_PAGE_LENGTH=1,
                MAT_SOFTWARE_WATCHDOG_REQUIRED=1,MAT_DEVICE_ID='0x123456',MAT_DEVICE_CRC='0x8a',
                MAT_SOFTWARE_RX_GATING=1,MAT_DE_RE_TIED=1,MAT_LED_PORT='PORT'+port,
                MAT_LED_DDR='DDR'+port,MAT_LED_BIT=pin,MAT_LED_ACTIVE_HIGH=level,MAT_LED_ENABLED=int(enabled))
            command = [str(args.avr_bin/'avr-gcc.exe'),'-mmcu=atmega16','-Os','-nostartfiles','-nostdlib',
                '-mrelax','-Wl,--relax','-Wl,--section-start=.text=0x3f00','-Wl,--section-start=.boot_padding=0x3ffa',
                *[f'-D{k}={v}' for k,v in values.items()],str(source),'-o',str(elf)]
            subprocess.run(command,check=True,capture_output=True)
            subprocess.run([str(args.avr_bin/'avr-objcopy.exe'),'-j','.text','-j','.boot_padding',
                '--set-section-flags','.boot_padding=alloc,load','--gap-fill','0xff','-O','binary',str(elf),str(folder/'program.bin')],check=True,capture_output=True)
            actual = (folder/'program.bin').read_bytes()
            expected,symbols,code,size = enc.assemble(path=source,rate=rate,led_port=port,led_bit=pin,
                active_level=level,led_enabled=enabled)
            assert len(actual)==256 and actual==expected,(name,rate)
            listing = subprocess.check_output([str(args.avr_bin/'avr-objdump.exe'),'-d',str(elf)],text=True)
            (folder/'disassembly.txt').write_text(listing)
            (folder/'symbol_addresses.json').write_text(json.dumps(symbols,indent=2)+'\n')
            records.append(dict(profile=name,baud=rate,code_bytes=size,section_bytes=len(actual),
                sha256=hashlib.sha256(actual).hexdigest(),command=command))
            print('PASS GNU ATmega16',name,rate,flush=True)
    report=dict(status='PASS_GNU_ATMEGA16',hardware_access=False,
        compiler=subprocess.check_output([str(args.avr_bin/'avr-gcc.exe'),'--version'],text=True).splitlines()[0],
        source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),images=records)
    (output/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
    print('PASS GNU ATmega16:',len(records),'images independently match; 250/244 code + FF padding in256bytes')


if __name__=='__main__': main()
