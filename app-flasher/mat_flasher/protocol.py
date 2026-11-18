"""Guard24 wire format and explicit MCU memory geometry."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Device:
    name: str
    label: str
    flash_size: int
    app_size: int
    page_size: int
    info_address: int
    boot_bytes: int

DEVICES={
    'atmega8':Device('atmega8','ATmega8',8192,0x1F00,64,0x4000,256),
    'atmega8l':Device('atmega8l','ATmega8L',8192,0x1F00,64,0x4000,256),
    'atmega16':Device('atmega16','ATmega16',16384,0x3F00,128,0x8000,256),
    'atmega16l':Device('atmega16l','ATmega16L',16384,0x3F00,128,0x8000,256),
    'atmega16a':Device('atmega16a','ATmega16A',16384,0x3F00,128,0x8000,256),
    'atmega88':Device('atmega88','ATmega88',8192,0x1F00,64,0x8000,256),
    'atmega88p':Device('atmega88p','ATmega88P',8192,0x1F00,64,0x8000,256),
    'atmega168':Device('atmega168','ATmega168',16384,0x3F00,128,0x8000,256),
    'atmega168p':Device('atmega168p','ATmega168P',16384,0x3F00,128,0x8000,256),
    'atmega328':Device('atmega328','ATmega328',32768,0x7E00,128,0x8000,512),
    'atmega328p':Device('atmega328p','ATmega328P',32768,0x7E00,128,0x8000,512),
    'atmega328pb':Device('atmega328pb','ATmega328PB',32768,0x7E00,128,0x8000,512),
}
def device(mcu='atmega8l'):
    if isinstance(mcu,Device):
        if DEVICES.get(mcu.name)!=mcu:raise ValueError('Unsupported MCU geometry')
        return mcu
    try:return DEVICES[mcu]
    except (KeyError,TypeError):raise ValueError('Unsupported MCU: '+str(mcu)) from None

# Public legacy defaults remain compatible with existing ATmega8L callers.
APP_SIZE=DEVICES['atmega8l'].app_size
FLASH_SIZE=DEVICES['atmega8l'].flash_size
PAGE_SIZE=DEVICES['atmega8l'].page_size
BAUDS=(4800,9600,19200,38400,57600,115200,230400,250000,460800)
CLOCKS=(1000000,3686400,4000000,7372800,8000000,12000000,16000000,20000000)
CLOCK_LABELS={hz:f'{hz/1000000:g} MHz' for hz in CLOCKS}

def allowed_clocks(mcu='atmega8l'):
    name=device(mcu).name
    limit=8000000 if name in ('atmega8l','atmega16l') else 16000000 if name in ('atmega8','atmega16','atmega16a') else 20000000
    return tuple(hz for hz in CLOCKS if hz<=limit)

def allowed_bauds(cpu_hz):
    if cpu_hz not in CLOCKS:raise ValueError('Unsupported clock')
    return tuple(baud for baud in BAUDS
                 if 1<=(divider:=(cpu_hz+8*baud)//(16*baud))<=256
                 and abs(cpu_hz-16*baud*divider)*100<=2*16*baud*divider)

def parse_clock(value):
    """CLI clock in Hz; accept the L/UL suffix used by Arduino build.f_cpu."""
    import re
    if not re.fullmatch(r'[0-9]+(?:[uU]?[lL])?',str(value)):
        raise ValueError('Clock must be an integer in Hz, optionally suffixed L or UL')
    hz=int(str(value).rstrip('uUlL'))
    if hz not in CLOCKS:raise ValueError('Supported clocks (Hz): '+', '.join(map(str,CLOCKS)))
    return hz

def resolve_clock(cpu_hz=None,baud=115200,mcu='atmega8l'):
    # Existing scripts selected the Nano 16 MHz profile with -b250000 alone.
    hz=(16000000 if baud==250000 else 7372800) if cpu_hz is None else parse_clock(cpu_hz)
    if hz not in allowed_clocks(mcu):raise ValueError(f'{device(mcu).label} does not support the selected {hz/1000000:g} MHz clock')
    return hz

def validate_baud(baud,mcu='atmega8l',cpu_hz=None):
    hz=resolve_clock(cpu_hz,baud,mcu)
    if baud not in BAUDS:raise ValueError('Unsupported boot baud')
    if baud not in allowed_bauds(hz):raise ValueError(f'{baud} baud exceeds the 2% normal-UART divider error limit at {hz/1000000:g} MHz')
    return baud

def parse_baud(value):
    if str(value).lower()=='auto':return 'auto'
    try:rate=int(value)
    except (ValueError,TypeError):raise ValueError('UART baud must be Auto or a supported number') from None
    if rate not in BAUDS:raise ValueError('Unsupported boot baud')
    return rate

def baud_candidates(baud,mcu='atmega8l',cpu_hz=None,preferred=None):
    baud=parse_baud(baud)
    hz=resolve_clock(cpu_hz,baud,mcu)
    if baud!='auto':return (validate_baud(baud,mcu,hz),)
    rates=allowed_bauds(hz)
    # The selected clock is a priority hint during discovery, not evidence of
    # the installed loader. A mistaken choice must not hide a valid board.
    likely=tuple(b for b in (preferred,115200,250000,*rates) if b in rates)
    return tuple(dict.fromkeys((*likely,*BAUDS)))

def crc8(data):
    value=0
    for byte in data:
        value^=byte
        for _ in range(8):value=((value<<1)^7)&255 if value&128 else (value<<1)&255
    return value

def token(identity,threshold=False):
    if not 0<=identity<=0xFFFFFF or (not threshold and identity in (0,0xFFFFFF)):
        raise ValueError('ID must be 000001..FFFFFE')
    data=identity.to_bytes(3,'little')
    return data+bytes([crc8(data)^(0xF8 if threshold else 0)])

def range_packet(lower,upper):
    if not 0<=lower<upper<=0xFFFFFF:raise ValueError('Invalid discovery interval')
    return token(upper,True)+b'\0'+token(lower,True)+b'\1'

def read_packet(address,length,mcu='atmega8l'):
    target=device(mcu)
    if not 1<=length<=256 or not 0<=address<target.flash_size or address+length>target.flash_size:
        raise ValueError('READ outside Flash')
    return bytes([3,address&255,address>>8,length&255,0x20])

def write_packet(address,page,mcu='atmega8l'):
    target=device(mcu)
    if len(page)!=target.page_size or address%target.page_size or not 0<=address<target.app_size or address+len(page)>target.app_size:
        raise ValueError('WRITE must be one aligned application page; boot writes forbidden')
    return bytes([2,address&255,address>>8,target.page_size])+bytes(page)+b'\x20'

def info_packet(mcu='atmega8l'):
    address=device(mcu).info_address
    return bytes([3,address&255,address>>8,1,0x20])

def load_image(path,mcu='atmega8l'):
    """Strict Intel HEX or binary, FF padding only in the application region."""
    from pathlib import Path
    target=device(mcu);size=target.app_size;path=Path(path)
    if not path.is_file() or path.stat().st_size>131072:raise ValueError('Firmware is not a bounded ordinary file')
    raw=path.read_bytes()
    if path.suffix.lower()=='.bin':
        if not 2<=len(raw)<=size:raise ValueError(f'BIN must fit 0000..{size-1:04X} for {target.label}')
        image=raw+b'\xff'*(size-len(raw))
    else:
        lines=raw.decode('utf-8-sig').splitlines()
        image=bytearray(b'\xff'*size);seen=set();base=0;eof=False;records=0
        for line in lines:
            if not line.strip():continue
            if eof or not line.startswith(':'):raise ValueError('Malformed HEX or data after EOF')
            try:record=bytes.fromhex(line[1:])
            except ValueError as exc:raise ValueError('Invalid HEX digits') from exc
            if len(record)<5 or len(record)!=record[0]+5 or sum(record)&255:raise ValueError('HEX length/checksum error')
            address=int.from_bytes(record[1:3],'big');kind=record[3];data=record[4:-1]
            if kind==0:
                at=base+address
                if not data:continue
                if at+len(data)>size:raise ValueError('HEX addresses boot, EEPROM or memory outside application')
                for offset,byte in enumerate(data):
                    if at+offset in seen:raise ValueError('Overlapping HEX records')
                    seen.add(at+offset);image[at+offset]=byte
                records+=1
            elif kind in (2,4):
                if address or len(data)!=2:raise ValueError('Invalid HEX base record')
                base=int.from_bytes(data,'big')<<(4 if kind==2 else 16)
            elif kind==1:
                if address or data:raise ValueError('Invalid EOF')
                eof=True
            else:raise ValueError('Unsupported HEX record type')
        if not eof or not records or 0 not in seen or 1 not in seen:raise ValueError('HEX needs EOF and reset vector')
        image=bytes(image)
    return validate_image(image,target)

def validate_image(image,mcu='atmega8l'):
    target_device=device(mcu);size=target_device.app_size
    if len(image)!=size:raise ValueError(f'Application size must be {size} normalized bytes for {target_device.label}')
    word=int.from_bytes(image[:2],'little')
    if word==0xFFFF or (word&0xF000!=0xC000 and word&0xFE0E!=0x940C):raise ValueError('Reset vector must be an AVR RJMP/JMP')
    if word&0xF000==0xC000:
        offset=word&0xFFF;offset=offset-4096 if offset&2048 else offset;target=(2+2*offset)&(target_device.flash_size-1)
        if target>=size:raise ValueError('Application reset vector jumps into the bootloader')
    if word&0xFE0E==0x940C:
        target=(int.from_bytes(image[2:4],'little')|((word&1)<<16)|((word&0x1F0)<<13))*2
        if target>=size:raise ValueError('Application JMP targets outside application')
    return bytes(image)
