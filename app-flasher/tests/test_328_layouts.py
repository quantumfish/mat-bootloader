"""Only current contiguous 328 loaders pass; old sparse layouts are rejected."""
from pathlib import Path
import tempfile
import unittest

from mat_flasher.engine import Session
from mat_flasher.profile import ProfileInspector
from mat_flasher.protocol import device
from test_modern import ModernIO, application

FIXTURES=Path(__file__).parent/'fixtures'
CASES=(('pd5',115200,True,True),('pc5_low_pb2',57600,True,True),
       ('noled_pb1',9600,True,False),('no_de_pd2_low',115200,False,True),
       ('no_de_noled',115200,False,False))

def fixture(variant,sparse=False):
    return (FIXTURES/f'atmega328_{"sparse_" if sparse else ""}{variant}_123456.flash.bin').read_bytes()

class ATmega328LayoutTests(unittest.TestCase):
    def test_only_current_profile_passes(self):
        inspect=ProfileInspector('atmega328')
        for variant,baud,de,led in CASES:
            with self.subTest(variant=variant):
                current=fixture(variant);old=fixture(variant,True)
                new_profile=inspect(current,baud,0x123456)
                with self.assertRaises(ValueError):inspect(old,baud,0x123456)
                self.assertEqual(new_profile['boot_layout'],'contiguous')
                self.assertEqual((new_profile['boot_start'],new_profile['boot_bytes']),(0x7e00,512))
                self.assertEqual((new_profile['de_enabled'],new_profile['led_enabled']),(de,led))
                self.assertEqual(new_profile['code_bytes'],256-(0 if de else 6)-(0 if led else 6))
                self.assertEqual(current[0x7f00:],b'\xff'*256)
                self.assertNotEqual(old[0x7fa6:],b'\xff'*90)
                # Altering a single byte cannot turn the historical layout into
                # a supported current image, including its gap and final byte.
                for at in range(0x7e00,0x8000):
                    changed=bytearray(old);changed[at]^=1
                    with self.assertRaises(ValueError,msg=f'{variant}/{at:04X}'):
                        inspect(changed,baud,0x123456)
                with self.assertRaises(ValueError):inspect(old,baud,0x123457)
                with self.assertRaises(ValueError):inspect(old,19200,0x123456)

    def test_hybrid_old_new_boots_never_pass(self):
        inspect=ProfileInspector('atmega328')
        for variant,baud,_,_ in CASES:
            current=fixture(variant);old=fixture(variant,True)
            for first,last in ((current,old),(old,current)):
                hybrid=bytearray(first);hybrid[0x7f00:]=last[0x7f00:]
                with self.subTest(variant=variant),self.assertRaises(ValueError):
                    inspect(hybrid,baud,0x123456)

    def test_old_sparse_profiles_never_allow_a_write(self):
        target=device('atmega328');inspector=ProfileInspector(target)
        for variant,baud,_,_ in CASES:
            with self.subTest(variant=variant),tempfile.TemporaryDirectory() as folder:
                original=fixture(variant,True);io=ModernIO('atmega328',original)
                session=Session(io,0x123456,baud,inspector,lambda:io.now,target)
                with self.assertRaises(ValueError):session.flash(application(target),folder,keep_boot=True)
                self.assertEqual(bytes(io.flash),original)
                self.assertTrue(io.held);self.assertFalse(io.writes)
