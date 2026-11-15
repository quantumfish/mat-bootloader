"""Both deployed sparse and current contiguous 328 loaders require full matching."""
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
    def test_old_and_current_profiles_are_distinguished_and_compare_all_reserved_bytes(self):
        inspect=ProfileInspector('atmega328')
        for variant,baud,de,led in CASES:
            with self.subTest(variant=variant):
                current=fixture(variant);old=fixture(variant,True)
                new_profile=inspect(current,baud,0x123456);old_profile=inspect(old,baud,0x123456)
                self.assertNotEqual(new_profile['profile'],old_profile['profile'])
                self.assertEqual(new_profile['boot_layout'],'contiguous')
                self.assertEqual(old_profile['boot_layout'],'sparse')
                for profile in (new_profile,old_profile):
                    self.assertEqual((profile['boot_start'],profile['boot_bytes']),(0x7e00,512))
                    self.assertEqual((profile['de_enabled'],profile['led_enabled']),(de,led))
                    self.assertEqual(profile['code_bytes'],256-(0 if de else 6)-(0 if led else 6))
                self.assertEqual(current[0x7f00:],b'\xff'*256)
                self.assertNotEqual(old[0x7fa6:],b'\xff'*90)
                # New current fixtures are already exhaustively mutated by the
                # modern/no-DE tests. The legacy alternate path must be just as
                # strict, including its erased gap and the last Flash byte.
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

    def test_program_and_post_write_verify_preserve_each_legacy_profile(self):
        target=device('atmega328');inspector=ProfileInspector(target)
        for variant,baud,_,_ in CASES:
            with self.subTest(variant=variant),tempfile.TemporaryDirectory() as folder:
                original=fixture(variant,True);io=ModernIO('atmega328',original)
                session=Session(io,0x123456,baud,inspector,lambda:io.now,target)
                job,result=session.flash(application(target),folder,keep_boot=True)
                self.assertEqual(result['info']['profile']['boot_layout'],'sparse')
                self.assertEqual(bytes(io.flash[target.app_size:]),original[target.app_size:])
                self.assertEqual((job/'after.flash.bin').read_bytes(),bytes(io.flash))
                self.assertEqual(bytes(io.flash[:target.app_size]),application(target))
                self.assertTrue(io.held);self.assertEqual(io.writes[-1],0)
