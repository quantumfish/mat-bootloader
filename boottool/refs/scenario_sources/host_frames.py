"""Offline 24-bit Discovery01/F8 helpers. NOT the older32-bit wire format.

These helpers are NOT an updated Windows uploader. A future host must verify
the exact firmware profile before using virtual READ4000, keep sessions alive
while the human identifies the board, and invalidate a stale selection.
"""
from assemble_local import crc8

DISC_MODE = 1
DISC_CRC_XOR = 0xF8
INFO_REQUEST = bytes.fromhex('03 00 40 01 20')


def select_token(identity):
    if not 1 <= identity <= 0xFFFFFE:
        raise ValueError('Unique 24-bit ID must be 000001..FFFFFE')
    data = identity.to_bytes(3, 'little')
    return data + bytes([crc8(data)])


def threshold_token(value):
    if not 0 <= value <= 0xFFFFFF:
        raise ValueError('Threshold outside 24-bit range')
    data = value.to_bytes(3, 'little')
    return data + bytes([crc8(data) ^ DISC_CRC_XOR])


def range_packet(upper, lower):
    return threshold_token(upper) + b'\x00' + threshold_token(lower) + bytes([DISC_MODE])


def parse_info(response):
    if len(response) != 3 or response[0] != 0x20 or response[2] != 0x2E:
        raise ValueError('INFO requires exactly INSYNC, one raw address byte, OK')
    return response[1]
