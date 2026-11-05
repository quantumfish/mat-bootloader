import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import threading
import unittest
from mat_flasher.profile import ProfileInspector
from mat_flasher.transport import SerialTransport,Cancelled

class NativeTests(unittest.TestCase):
    def test_exact_profile_and_mutations(self):
        original=(Path(__file__).parent/'fixtures/r2_pd3_115200_123456.flash.bin').read_bytes();inspect=ProfileInspector()
        profile=inspect(original,115200,0x123456)
        self.assertEqual(profile['led'],'PD3');self.assertEqual(profile['de'],'PD2')
        for offset in (0,32,80,120,180,244,250,255):
            altered=bytearray(original);altered[0x1f00+offset]^=0x40
            with self.assertRaises(ValueError):inspect(bytes(altered),115200,0x123456)
        for baud,identity in ((57600,0x123456),(115200,0x123457)):
            with self.assertRaises(ValueError):inspect(original,baud,identity)
    def fake(self):
        transport=SerialTransport.__new__(SerialTransport);transport.handle=1;transport.cancel=threading.Event();transport.check_clean=lambda **kwargs:None
        return transport
    def test_fragmented_read(self):
        transport=self.fake();fragments=[b'\x20',b'abc',b'd',b'\x2e'];calls=[]
        def read(handle,buffer,size,count,overlapped):
            part=fragments.pop(0);self.assertLessEqual(len(part),size);C.memmove(buffer,part,len(part));C.cast(count,C.POINTER(W.DWORD)).contents.value=len(part);calls.append(part);return True
        transport.readfile=read
        self.assertEqual(transport.read(6),b'\x20abcd\x2e');self.assertEqual(len(calls),4)
    def test_partial_writes(self):
        transport=self.fake();sent=[]
        def write(handle,buffer,size,count,overlapped):
            length=min(size,3);sent.append(buffer.raw[:length]);C.cast(count,C.POINTER(W.DWORD)).contents.value=length;return True
        transport.writefile=write;transport.write(b'0123456789');self.assertEqual(b''.join(sent),b'0123456789')
    def test_cancel_before_io(self):
        transport=self.fake();transport.cancel.set()
        with self.assertRaises(Cancelled):transport.write(b'X')
        with self.assertRaises(Cancelled):transport.read(1)
    def test_uart_error_before_io(self):
        transport=self.fake()
        def fail(**kwargs):raise RuntimeError('UART CE_FRAME')
        transport.check_clean=fail
        with self.assertRaisesRegex(RuntimeError,'CE_FRAME'):transport.read(1)

if __name__=='__main__':unittest.main()
