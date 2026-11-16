"""Offline ATmega8L WDT observer decoder; never opens hardware."""
import struct

REPLY_BYTES = 20
MAGIC = b'W8L0\x01'

def crc8(data):
    crc = 0
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = ((crc << 1) ^ (0x07 if crc & 0x80 else 0)) & 255
    return crc

def parse_reply(data, command=None):
    if len(data) != REPLY_BYTES or data[:5] != MAGIC:
        raise ValueError('Wrong ATmega8L fixture signature/version/length')
    if crc8(data[:19]) != data[19]:
        raise ValueError('Wrong fixture CRC8')
    expected = command[0] if isinstance(command, bytes) else command
    if isinstance(expected, str):
        if len(expected) != 1: raise ValueError('Expected one command byte')
        expected = ord(expected)
    if expected is not None and data[5] != expected:
        raise ValueError('Wrong echoed command')
    if data[5] not in b'psb' or data[10] not in (0, 1):
        raise ValueError('Wrong fixture command or service policy')
    count, uptime = struct.unpack_from('<II', data, 11)
    return dict(command=chr(data[5]), boot_reset_flags=data[6],
                application_mcucsr=data[7], startup_wdtcr=data[8],
                current_wdtcr=data[9], startup_wde=bool(data[8] & 8),
                current_wde=bool(data[9] & 8), service_wdt=bool(data[10]),
                request_counter=count, uptime_ms=uptime)

if __name__ == '__main__':
    assert crc8(b'123456789') == 0xf4
    sample = MAGIC+b'p\x08\x00\x04\x04\x00'+struct.pack('<II', 1, 10000)
    sample += bytes([crc8(sample)])
    decoded = parse_reply(sample, b'p')
    assert decoded['uptime_ms'] == 10000 and not decoded['startup_wde']
    for bad, expected in ((sample[:-1],b'p'), (b'X'+sample[1:],b'p'),
                          (sample[:-1]+bytes([sample[-1]^1]),b'p'), (sample,b's')):
        try: parse_reply(bad, expected)
        except ValueError: pass
        else: raise AssertionError('Invalid packet was accepted')
    print(decoded)
