"""Assemble the exact r3 no-metadata source with GNU AVR; no device access or installation."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
PROFILES=[(True,3,0,'led_PD3_low'),(True,3,1,'led_PD3_high'),
          (True,5,1,'led_PD5_high'),(False,3,1,'led_none'),
          (True,5,0,'led_PC5_low'),(True,4,1,'led_PB4_high')]
RATES=[9600,19200,38400,57600,115200,230400,460800]

def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser=argparse.ArgumentParser();parser.add_argument('--avr-bin',type=Path,required=True);args=parser.parse_args()
    out=ROOT/'build/gnu-m8-r3';out.mkdir(parents=True,exist_ok=True)
    source=ROOT/'firmware/guard24_hold.S'
    assert hashlib.sha256(source.read_bytes()).hexdigest()=='f46af566ff4102b97a67fd3b41c1a1197fd59856c264607f33cfd6bf865caa9e'
    spec=importlib.util.spec_from_file_location('frozen_templates',ROOT/'tools/prepare_templates.py')
    frozen=importlib.util.module_from_spec(spec);spec.loader.exec_module(frozen);encoder=frozen.current_encoder()
    compiler=args.avr_bin/'avr-gcc.exe';objcopy=args.avr_bin/'avr-objcopy.exe'
    version=subprocess.check_output([str(compiler),'--version'],text=True).splitlines()[0]
    rows=[]
    for enabled,pin,level,profile in PROFILES:
        for rate in RATES:
            folder=out/profile/f'baud_{rate}';folder.mkdir(parents=True,exist_ok=True)
            identity=0x123456;checksum=encoder.crc8(identity.to_bytes(3,'little'));port=profile[5] if enabled else 'D'
            flags=['-mmcu=atmega8','-Os','-nostartfiles','-nostdlib','-mrelax','-Wl,--relax',
                   '-Wl,--section-start=.text=0x1f00','-Wl,--section-start=.boot_padding=0x1ffa']
            values={'F_CPU':'7372800UL','BAUD_RATE':rate,'UART2X':0,'AUTOBAUD':0,'START':7936,
                    'EEPROM':0,'DUAL':0,'VBL':0,'FRILLS':0,'PGMWRITEPAGE':0,'BLINK':0,'CHIP_ERASE':0,
                    'TEMPLATE':0,'UARTNUM':0,'WDTO':'1S','MAILBOX_ENTRY':1,'AUTOBAUD_TRAIN':0,
                    'MAT_STRICT_PAGE_LENGTH':1,'MAT_WDTON_FUSE_PROGRAMMED':1,'MAT_DEVICE_ID':identity,
                    'MAT_DEVICE_CRC':checksum,'MAT_SOFTWARE_RX_GATING':1,'MAT_DE_RE_TIED':1,
                    'MAT_LED_PORT':'PORT'+port,'MAT_LED_DDR':'DDR'+port,'MAT_LED_BIT':pin,
                    'MAT_LED_ACTIVE_HIGH':level,'MAT_LED_ENABLED':int(enabled)}
            command=[str(compiler),*flags,*[f'-D{k}={v}' for k,v in values.items()],str(source),'-o',str(folder/'program.elf')]
            subprocess.run(command,check=True,capture_output=True)
            subprocess.run([str(objcopy),'-j','.text','-j','.boot_padding','--set-section-flags','.boot_padding=alloc,load',
                            '--gap-fill','0xff','-O','binary',str(folder/'program.elf'),str(folder/'program.bin')],check=True,capture_output=True)
            actual=(folder/'program.bin').read_bytes()
            expected,_,_,size=encoder.assemble(path=source,rate=rate,led_port=port,led_bit=pin,
                                              active_level=level,led_enabled=enabled)
            assert len(actual)==256 and actual==expected and actual[250:]==b'\xff'*6,(profile,rate)
            symbols=subprocess.check_output([str(args.avr_bin/'avr-nm.exe'),'-n',str(folder/'program.elf')],text=True)
            (folder/'symbols.txt').write_text(symbols,encoding='utf-8')
            entry=0x1f36 if enabled else 0x1f34
            assert any(line.split()==[f'{entry:08x}','T','boot_enable'] for line in symbols.splitlines())
            rows.append({'profile':profile,'baud':rate,'led_enabled':enabled,'led_pin':pin,'active_level':level,
                         'boot_sha256':hashlib.sha256(actual).hexdigest(),'code_bytes':size,
                         'factory_stub_word':'CF9A' if enabled else 'CF99','command':command})
            print('PASS GNU m8 r3',profile,rate,flush=True)
    report={'status':'PASS_INDEPENDENT_GNU_M8_R3','compiler':version,'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
            'hardware_access':False,'images':rows}
    (out/'gnu-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print('PASS GNU m8 r3:',len(rows),'images match the independently decoded source')

if __name__=='__main__':main()
