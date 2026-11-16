"""Offline decoder for WDT fixture. This module never opens a serial port."""
import struct
REPLY_BYTES = 20
def crc8(data):
    crc=0
    for value in data:
        crc ^= value
        for _ in range(8):
            crc=((crc<<1)^(0x07 if crc&0x80 else 0))&255
    return crc
def parse_reply(data,command=None):
    if len(data)!=20 or data[:5]!=b'W328\x01':raise ValueError('Wrong fixture signature/version/length')
    if crc8(data[:19])!=data[19]:raise ValueError('Wrong fixture CRC8')
    if command is not None and data[5]!=(command[0] if isinstance(command,bytes) else command):
        raise ValueError('Wrong echoed command')
    count,uptime=struct.unpack_from('<II',data,11)
    return dict(command=chr(data[5]),boot_reset_flags=data[6],application_mcusr=data[7],
                startup_wdtcsr=data[8],current_wdtcsr=data[9],service_wdt=bool(data[10]),
                request_counter=count,uptime_ms=uptime)
if __name__=='__main__':
    assert crc8(b'123456789')==0xf4
    sample=b'W328\x01p\x08\x00\x00\x00\x00'+struct.pack('<II',1,10000)
    sample+=bytes([crc8(sample)])
    assert parse_reply(sample,b'p')['uptime_ms']==10000
    print(parse_reply(sample,b'p'))
