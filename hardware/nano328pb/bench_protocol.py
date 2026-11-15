"""Pure decoder for the Nano bench protocol; no serial/hardware access."""
import struct

REPLY_BYTES = 17
PING = b'p'
STATUS = b's'
REQUEST_BOOT = b'b'

def crc8(data):
    crc = 0
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = ((crc << 1) ^ (0x07 if crc & 0x80 else 0)) & 0xff
    return crc

def parse_reply(data, command=None):
    if len(data) != REPLY_BYTES or data[:5] != b'N328\x01':
        raise ValueError('Wrong Nano bench reply length/signature/version')
    if crc8(data[:16]) != data[16]:
        raise ValueError('Wrong Nano bench reply CRC8')
    if command is not None and data[5] != (command[0] if isinstance(command, bytes) else command):
        raise ValueError('Wrong echoed Nano bench command')
    count, uptime = struct.unpack_from('<II', data, 8)
    return dict(version=data[4], command=chr(data[5]), boot_reset_flags=data[6],
                application_mcusr=data[7], request_counter=count, uptime_ms=uptime)

if __name__ == '__main__':
    # CRC-8/SMBUS standard check, plus an illustrative fabricated packet.
    assert crc8(b'123456789') == 0xf4
    sample = b'N328\x01p\x08\x00' + struct.pack('<II', 1, 1000)
    sample += bytes([crc8(sample)])
    print(sample.hex())
    print(parse_reply(sample, PING))
