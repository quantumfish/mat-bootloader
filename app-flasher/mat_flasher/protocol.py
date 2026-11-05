"""The guard24 r2 wire format. No legacy probing or EEPROM write commands."""
APP_SIZE=0x1F00
FLASH_SIZE=8192
PAGE_SIZE=64
BAUDS=(9600,19200,38400,57600,115200,230400,460800)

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

def read_packet(address,length):
    if not 1<=length<=256 or not 0<=address<FLASH_SIZE or address+length>FLASH_SIZE:
        raise ValueError('READ outside Flash')
    return bytes([3,address&255,address>>8,length&255,0x20])

def write_packet(address,page):
    if len(page)!=PAGE_SIZE or address%PAGE_SIZE or not 0<=address<APP_SIZE or address+len(page)>APP_SIZE:
        raise ValueError('WRITE must be one aligned application page; boot writes forbidden')
    return bytes([2,address&255,address>>8,PAGE_SIZE])+bytes(page)+b'\x20'

def load_image(path):
    """Strict Intel HEX or binary, FF padding only in the application region."""
    from pathlib import Path
    path=Path(path)
    if not path.is_file() or path.stat().st_size>131072:raise ValueError('Firmware is not a bounded ordinary file')
    raw=path.read_bytes()
    if path.suffix.lower()=='.bin':
        if not 2<=len(raw)<=APP_SIZE:raise ValueError('BIN must fit 0000..1EFF')
        image=raw+b'\xff'*(APP_SIZE-len(raw))
    else:
        lines=raw.decode('utf-8-sig').splitlines()
        image=bytearray(b'\xff'*APP_SIZE);seen=set();base=0;eof=False;records=0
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
                if at+len(data)>APP_SIZE:raise ValueError('HEX addresses boot, EEPROM or memory outside application')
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
    return validate_image(image)

def validate_image(image):
    if len(image)!=APP_SIZE:raise ValueError('Application size must be 7936 normalized bytes')
    word=int.from_bytes(image[:2],'little')
    if word==0xFFFF or (word&0xF000!=0xC000 and word&0xFE0E!=0x940C):raise ValueError('Reset vector must be an AVR RJMP/JMP')
    if word&0xF000==0xC000:
        offset=word&0xFFF;offset=offset-4096 if offset&2048 else offset;target=(2+2*offset)&0x1FFF
        if target>=APP_SIZE:raise ValueError('Application reset vector jumps into the bootloader')
    if word&0xFE0E==0x940C:
        target=(int.from_bytes(image[2:4],'little')|((word&1)<<16)|((word&0x1F0)<<13))*2
        if target>=APP_SIZE:raise ValueError('Application JMP targets outside application')
    return bytes(image)
