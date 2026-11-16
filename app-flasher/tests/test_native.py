import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import threading
import unittest
from mat_flasher.profile import ProfileInspector
from mat_flasher.transport import SerialTransport,Cancelled

class NativeTests(unittest.TestCase):
    def test_exact_profile_and_mutations(self):
        original=(Path(__file__).parent/'fixtures/m8_fftail_de1_led1_123456.flash.bin').read_bytes();inspect=ProfileInspector()
        profile=inspect(original,115200,0x123456)
        self.assertTrue(profile['de_enabled'])
        self.assertEqual(profile['led'],'PD5');self.assertEqual(profile['de'],'PD2')
        for offset in (0,32,80,120,180,244,250,255):
            altered=bytearray(original);altered[0x1f00+offset]^=0x40
            with self.assertRaises(ValueError):inspect(bytes(altered),115200,0x123456)
        for baud,identity in ((57600,0x123456),(115200,0x123457)):
            with self.assertRaises(ValueError):inspect(original,baud,identity)
    def fake(self):
        transport=SerialTransport.__new__(SerialTransport);transport.handle=1;transport.cancel=threading.Event();transport.check_clean=lambda **kwargs:None
        transport._mode_lock=threading.RLock();transport._slow=None;transport._mode_error=None
        transport.break_mode='native';transport._requested_break_mode='native';transport._native_controller=None
        return transport
    def test_m16_exact_profiles_gpio_and_mcu_mismatch(self):
        fixtures=Path(__file__).parent/'fixtures';inspect=ProfileInspector('atmega16')
        cases=[('m16_pd5_115200_123456.flash.bin',115200,'PD2','PD5',True,1),
               ('m16_pa7_low_pc7_57600_123456.flash.bin',57600,'PC7','PA7',True,0),
               ('m16_noled_pb7_9600_123456.flash.bin',9600,'PB7',None,False,1)]
        for name,baud,de,led,enabled,level in cases:
            original=(fixtures/name).read_bytes();profile=inspect(original,baud,0x123456)
            self.assertEqual(profile['mcu'],'ATmega16');self.assertEqual(profile['de'],de)
            self.assertEqual(profile['led_enabled'],enabled)
            if enabled:
                self.assertEqual(profile['led'],led);self.assertEqual(profile['led_active_level'],level)
            self.assertEqual(profile['flash_bytes'],16384);self.assertEqual(profile['boot_start'],0x3f00)
            self.assertEqual(profile['page_bytes'],128);self.assertEqual(profile['info_address'],0x8000)
            self.assertEqual(original[0x3f00+profile['code_bytes']:],b'\xff'*(256-profile['code_bytes']))
            for pages in (2,4):
                stale=bytearray(original);stale[0x3ffa:]=bytes([pages,0,8,0x95,0,0x40])
                with self.assertRaises(ValueError):inspect(stale,baud,0x123456)
            with self.assertRaises(ValueError):inspect(original,baud,0x123457)
            with self.assertRaises(ValueError):ProfileInspector()(original,baud,0x123456)
            for offset in (0,2,38,84,110,128,180,244,250,255):
                altered=bytearray(original);altered[0x3f00+offset]^=0x40
                with self.assertRaises(ValueError,msg=f'{name} boot+{offset}'):
                    inspect(altered,baud,0x123456)
        # A smaller MCU can alias reads above its physical Flash. Such a read
        # must still fail full boot matching for the selected ATmega16 profile.
        m8=(fixtures/'r2_pd3_115200_123456.flash.bin').read_bytes()
        with self.assertRaises(ValueError):inspect(m8+m8,115200,0x123456)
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
