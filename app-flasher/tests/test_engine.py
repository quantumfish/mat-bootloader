import json
from pathlib import Path
import tempfile
import unittest
from mat_flasher.engine import Session,ProtocolError
from mat_flasher.protocol import APP_SIZE,FLASH_SIZE,write_packet,read_packet,load_image,validate_image

class FakeIO:
    def __init__(self):
        self.now=0.;self.flash=bytearray(b'\xff'*FLASH_SIZE);self.flash[:2]=b'\x9a\xcf';self.flash[APP_SIZE:]=bytes(range(256))
        self.reply=b'';self.writes=[];self.held=False;self.drop_ack=False;self.bad_readback=False;self.extra=False;self.cancelled=False;self.reads=0;self.unstable=False
    def check_cancel(self):
        if self.cancelled:raise RuntimeError('cancelled')
    def check_clean(self):
        if self.extra:raise RuntimeError('extra input')
    def set_break(self,enabled):self.held=enabled;self.reply=b''
    def pause(self,delay):self.now+=delay
    def purge(self):self.reply=b''
    def write(self,data):
        self.now+=.001
        if len(data)==6:self.reply=b'\x20\x2e'
        elif data==b'\x03\x00\x40\x01\x20':self.reply=b'\x20\x01\x2e'
        elif data[0]==3:
            at=data[1]|data[2]<<8;count=data[3] or 256;self.reads+=1
            block=bytearray(self.flash[at:at+count])
            if self.bad_readback and self.writes and at==self.writes[-1]:block[0]^=1
            if self.unstable and self.reads>32 and at==256:block[0]^=1
            self.reply=b'\x20'+block+b'\x2e'
        elif data[0]==2:
            at=data[1]|data[2]<<8;assert len(data)==69 and at<APP_SIZE and at%64==0 and data[-1]==32
            self.writes.append(at);self.flash[at:at+64]=data[4:-1];self.reply=b'' if self.drop_ack else b'\x20\x2e'
        else:raise AssertionError(data)
    def read(self,count,timeout):self.now+=.001;reply=self.reply;self.reply=b'';return bytes(reply)

def image():
    data=bytearray(b'\xff'*APP_SIZE);data[:2]=b'\x00\xc0';data[64:128]=bytes(range(64));data[-64:]=b'X'*64;return bytes(data)

class EngineTests(unittest.TestCase):
    def session(self,io,inspect=None):return Session(io,0x123456,115200,inspect or (lambda *args:{'profile':'fixture'}),lambda:io.now)
    def test_complete_program_preserves_boot_and_writes_zero_last(self):
        io=FakeIO();old=bytes(io.flash);session=self.session(io)
        with tempfile.TemporaryDirectory() as folder:
            job,report=session.flash(image(),folder)
            self.assertEqual((job/'before.flash.bin').read_bytes(),old)
            self.assertEqual((job/'after.flash.bin').read_bytes(),bytes(io.flash))
            self.assertEqual(report['status'],'programmed_and_verified')
        self.assertEqual(io.writes,[64,APP_SIZE-64,0]);self.assertEqual(bytes(io.flash[:APP_SIZE]),image());self.assertEqual(bytes(io.flash[APP_SIZE:]),old[APP_SIZE:])
    def test_lost_ack_stops_without_retry(self):
        io=FakeIO();io.drop_ack=True;session=self.session(io)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ProtocolError):session.flash(image(),folder)
            result=json.loads(next(Path(folder).glob('*/result.json')).read_text(encoding='utf-8'))
            self.assertTrue(result['write_may_have_occurred']);self.assertEqual(result['writes_attempted'],1)
        self.assertEqual(io.writes,[64]);self.assertTrue(session.poisoned)
    def test_wrong_page_readback_stops(self):
        io=FakeIO();io.bad_readback=True
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ProtocolError,'Page'):self.session(io).flash(image(),folder)
        self.assertEqual(io.writes,[64])
    def test_different_two_reads_forbids_write(self):
        io=FakeIO();io.unstable=True
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ProtocolError,'Two complete Flash reads'):self.session(io).flash(image(),folder)
        self.assertFalse(io.writes)
    def test_wrong_profile_forbids_write(self):
        io=FakeIO()
        def reject(*args):raise ValueError('wrong boot')
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):self.session(io,reject).flash(image(),folder)
        self.assertFalse(io.writes)
    def test_extra_input_and_expired_session(self):
        io=FakeIO();session=self.session(io);session.select();io.now+=.201
        with self.assertRaises(ProtocolError):session.read_range(0,64)
        session.select();io.extra=True
        with self.assertRaises(RuntimeError):session.read_range(0,64)
        self.assertTrue(session.poisoned)
    def test_backup_failure_never_writes(self):
        from unittest.mock import patch
        import mat_flasher.engine as engine
        original=engine.durable_write;io=FakeIO()
        def fail(path,data):
            if str(path).endswith('before.flash.bin'):raise OSError('disk full')
            original(path,data)
        with tempfile.TemporaryDirectory() as folder,patch.object(engine,'durable_write',fail):
            with self.assertRaises(OSError):self.session(io).flash(image(),folder)
        self.assertFalse(io.writes)
    def test_cancel_forbids_write(self):
        io=FakeIO();io.cancelled=True
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(RuntimeError,'cancelled'):self.session(io).flash(image(),folder)
        self.assertFalse(io.writes)
    def test_all_invalid_page_boundaries(self):
        for at in (-64,-1,1,63,APP_SIZE,8192,0x4000):
            with self.assertRaises(ValueError):write_packet(at,b'X'*64)
        for length in (0,1,63,65,256):
            with self.assertRaises(ValueError):write_packet(0,b'X'*length)
        for at in range(0,APP_SIZE,64):self.assertEqual(len(write_packet(at,b'X'*64)),69)
    def test_erased_and_boot_reset_rejected(self):
        for data in (b'\xff'*APP_SIZE,b'\x9a\xcf'+b'\xff'*(APP_SIZE-2)):
            with self.assertRaises(ValueError):validate_image(data)
    def test_example_hex(self):
        path=Path(__file__).resolve().parent/'fixtures/demo-app.hex'
        self.assertEqual(len(load_image(path)),APP_SIZE)
    def test_hex_bad_checksum_boot_and_overlap(self):
        def record(address,data,kind=0):
            body=bytes([len(data),address>>8,address&255,kind])+data;return ':'+(body+bytes([-sum(body)&255])).hex()
        samples=[record(0,b'\x00\xc0')+'\n:00000001FE',record(APP_SIZE,b'XX')+'\n:00000001FF',record(0,b'\0\xc0')+'\n'+record(0,b'\0\xc0')+'\n:00000001FF']
        with tempfile.TemporaryDirectory() as folder:
            for text in samples:
                path=Path(folder)/'тест.hex';path.write_text(text)
                with self.assertRaises(ValueError):load_image(path)

if __name__=='__main__':unittest.main()
