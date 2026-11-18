"""MCU geometry is part of the selected session, including every read and write."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock

from mat_flasher.engine import Session,ProtocolError
from mat_flasher.maintenance import Blinker,Connection
from mat_flasher.protocol import device,read_packet,write_packet,info_packet,validate_image,load_image
from test_engine import FakeIO

M16=device('atmega16')

def app16():
    data=bytearray(b'\xff'*M16.app_size)
    data[:4]=b'\x0c\x94\x00\x10'  # JMP byte address 0x2000, valid only on the larger MCU.
    data[128:256]=bytes(range(128))
    data[0x2000:0x2080]=b'B'*128
    data[-128:]=b'E'*128
    return bytes(data)

class IO16(FakeIO):
    def __init__(self):
        super().__init__()
        self.flash=bytearray(b'\xff'*M16.flash_size)
        self.flash[:2]=b'\x9a\xcf'
        self.flash[M16.app_size:]=bytes(range(256))
        self.wire=[]
    def write(self,data):
        self.now+=.001;self.wire.append(data)
        if len(data)==6 or data==b'\x30\x20':self.reply=b'\x20\x2e'
        elif data==b'\x03\x00\x80\x01\x20':self.reply=b'\x20\x42\x2e'
        elif data[0]==3:
            at=data[1]|data[2]<<8;count=data[3] or 256
            assert 0<=at<16384 and at+count<=16384
            self.reads+=1;block=bytearray(self.flash[at:at+count])
            if self.bad_readback and self.writes and at==self.writes[-1]:block[0]^=1
            if self.unstable and self.reads>64 and at==8192:block[0]^=1
            self.reply=b'\x20'+block+b'\x2e'
        elif data[0]==2:
            at=data[1]|data[2]<<8
            assert len(data)==133 and data[3]==128 and at%128==0 and at+128<=0x3f00
            self.writes.append(at);self.flash[at:at+128]=data[4:-1]
            self.reply=b'' if self.drop_ack else b'\x20\x2e'
        else:raise AssertionError(data)

class ATmega16Tests(unittest.TestCase):
    def session(self,io,inspect=None):
        return Session(io,0x123456,115200,inspect or (lambda *args:{'mcu':'ATmega16','led_enabled':True}),
                       lambda:io.now,mcu='atmega16')
    def test_program_all_16k_and_verify_zero_page_last(self):
        io=IO16();old=bytes(io.flash)
        with tempfile.TemporaryDirectory() as folder:
            job,result=self.session(io).flash(app16(),folder,keep_boot=True)
            self.assertEqual((job/'before.flash.bin').read_bytes(),old)
            self.assertEqual(len((job/'after.flash.bin').read_bytes()),16384)
            self.assertEqual(result['mcu'],'atmega16')
            self.assertEqual(result['page_bytes'],128)
            self.assertEqual(result['pages_skipped'],122)
            self.assertTrue(result['boot_retained'])
        self.assertEqual(io.writes,[128,8192,0x3e80,0])
        self.assertEqual(io.flash[:0x3f00],app16())
        self.assertEqual(io.flash[0x3f00:],old[0x3f00:])
        self.assertTrue(io.held)
        self.assertIn(b'\x03\x00\x80\x01\x20',io.wire)
        self.assertNotIn(b'\x03\x00\x40\x01\x20',io.wire)
    def test_upper_half_unstable_backup_forbids_write(self):
        io=IO16();io.unstable=True
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ProtocolError,'Two complete Flash reads'):self.session(io).flash(app16(),folder)
        self.assertFalse(io.writes)
    def test_lost_ack_does_not_retry_128_byte_page(self):
        io=IO16();io.drop_ack=True
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ProtocolError):self.session(io).flash(app16(),folder)
            result=json.loads(next(Path(folder).glob('*/result.json')).read_text(encoding='utf-8'))
            self.assertEqual(result['writes_attempted'],1)
            self.assertFalse(result['automatic_retry'])
        self.assertEqual(io.writes,[128])
    def test_wrong_mcu_boot_profile_never_writes(self):
        io=IO16()
        def reject(*args):raise ValueError('MCU mismatch')
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError,'MCU mismatch'):self.session(io,reject).flash(app16(),folder)
        self.assertFalse(io.writes)
    def test_16k_boundaries_and_info_are_separate(self):
        self.assertEqual(read_packet(0x3fff,1,M16),b'\x03\xff\x3f\x01\x20')
        self.assertEqual(info_packet(M16),b'\x03\x00\x80\x01\x20')
        self.assertEqual(len(write_packet(0x3e80,b'X'*128,M16)),133)
        for at in (-128,1,64,0x3ec0,0x3f00,0x4000,0x8000):
            with self.assertRaises(ValueError):write_packet(at,b'X'*128,M16)
        for at,count in ((0x3fff,2),(0x4000,1),(0x8000,1)):
            with self.assertRaises(ValueError):read_packet(at,count,M16)
        with self.assertRaises(ValueError):write_packet(0,b'X'*64,M16)
    def test_reset_target_uses_16k_flash_wrap_and_bounds(self):
        self.assertEqual(validate_image(app16(),M16),app16())
        for vector in (b'\x9a\xcf',b'\x0c\x94\x80\x1f',b'\x0c\x94\x00\x20'):
            data=bytearray(app16());data[:len(vector)]=vector
            with self.assertRaises(ValueError):validate_image(data,M16)
        with self.assertRaises(ValueError):validate_image(app16(),'atmega8l')
    def test_file_padding_is_mcu_specific(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'app.bin';path.write_bytes(b'\x00\xc0')
            self.assertEqual(len(load_image(path,M16)),16128)
            self.assertEqual(len(load_image(path)),7936)
    def test_blink_checks_m16_boot_address_without_writes(self):
        io=IO16();blink=Blinker(io,115200,None,lambda:io.now,M16)
        blink.target(0x123456,bytes(io.flash[0x3f00:]));blink.tick()
        self.assertIn(b'\x03\x00\x3f\x00\x20',io.wire)
        for _ in range(100):io.now+=.015;blink.tick()
        self.assertFalse(io.writes)
        blink.stop();self.assertTrue(io.held)
    def test_verify_retains_m16_connection_and_can_repeat(self):
        io=IO16();io.flash[:0x3f00]=app16()
        inspect=lambda *args:{'led_enabled':True,'mcu':'ATmega16'}
        connection=Connection(threading.Event(),lambda *args:None,lambda *args:None)
        connection.io=io;connection.baud=115200;connection.device=M16;connection.inspect=inspect
        connection.adapter={'uid':'fixture'};connection.stack=MagicMock()
        connection.blinker=Blinker(io,115200,inspect,lambda:io.now,M16)
        connection.nodes={0x123456:{'id':'123456','address':66,'profile':inspect()}}
        connection.boots={0x123456:bytes(io.flash[0x3f00:])};connection.open=MagicMock()
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'app.bin';path.write_bytes(app16())
            for _ in range(2):
                connection.execute('verify',0x123456,path,mcu='atmega16')
                for _ in range(100):io.now+=.015;connection.blinker.tick()
        self.assertTrue(connection.connected);self.assertFalse(io.writes)
        connection.stack.close.assert_not_called()
        with self.assertRaisesRegex(RuntimeError,'MCU'):
            connection.execute('find',mcu='atmega8l')
        self.assertTrue(io.held)
