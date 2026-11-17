"""Current m8 WDT-off images only; historical metadata is a rejection fixture."""
from pathlib import Path
import tempfile
import unittest
from mat_flasher.engine import Session
from mat_flasher.profile import ProfileInspector
from mat_flasher.protocol import device
from test_modern import ModernIO,application

FIXTURES=Path(__file__).parent/'fixtures'
M8=device('atmega8l')

def fixture(legacy,de,led):
    return (FIXTURES/f'm8_{"metadata" if legacy else "fftail"}_de{de}_led{led}_123456.flash.bin').read_bytes()

class M8MetadataTests(unittest.TestCase):
    def test_wdt_off_code_and_ff_padding_for_every_de_led_mode(self):
        inspect=ProfileInspector(M8)
        for de in (0,1):
            for led in (0,1):
                with self.subTest(de=de,led=led):
                    old=fixture(True,de,led);new=fixture(False,de,led)
                    self.assertNotEqual(old[M8.app_size:],new[M8.app_size:])
                    self.assertEqual(old[-6:],bytes.fromhex('040008950040'))
                    with self.assertRaises(ValueError):inspect(old,115200,0x123456)
                    profile=inspect(new,115200,0x123456)
                    self.assertIn('wdt-off',profile['profile'])
                    self.assertFalse(profile['watchdog_on_at_application'])
                    self.assertTrue(profile['wdton_must_be_unprogrammed'])
                    self.assertEqual(profile['de_enabled'],bool(de));self.assertEqual(profile['led_enabled'],bool(led))
                    self.assertEqual(profile['boot_bytes'],256)
                    self.assertEqual(profile['code_bytes'],244+6*de+6*led)
                    self.assertEqual(new[M8.app_size+profile['code_bytes']:],b'\xff'*(256-profile['code_bytes']))
                    if led:self.assertEqual((profile['led'],profile['led_active_level']),('PD5',1) if de else ('PD2',0))

    def test_current_mutations_and_historical_variants_are_rejected(self):
        inspect=ProfileInspector(M8)
        for legacy in (False,True):
            for de in (0,1):
                for led in (0,1):
                    original=fixture(legacy,de,led)
                    for address in range(M8.app_size,M8.flash_size):
                        changed=bytearray(original);changed[address]^=1
                        with self.assertRaises(ValueError,msg=f'legacy={legacy},de={de},led={led},at={address:04X}'):
                            inspect(changed,115200,0x123456)
                    for baud,identity in ((57600,0x123456),(115200,0x123457)):
                        with self.assertRaises(ValueError):inspect(original,baud,identity)
                    with self.assertRaises(ValueError):ProfileInspector('atmega88')(original,115200,0x123456)

    def test_only_current_loaders_can_program(self):
        for legacy in (False,True):
            for de in (0,1):
                for led in (0,1):
                    with self.subTest(legacy=legacy,de=de,led=led),tempfile.TemporaryDirectory() as folder:
                        before=fixture(legacy,de,led);io=ModernIO('atmega8l',before)
                        session=Session(io,0x123456,115200,ProfileInspector(M8),lambda:io.now,M8)
                        if legacy:
                            with self.assertRaises(ValueError):session.flash(application(M8),folder,keep_boot=True)
                            self.assertFalse(io.writes);self.assertEqual(bytes(io.flash),before)
                            continue
                        job,report=session.flash(application(M8),folder,keep_boot=True)
                        self.assertEqual(bytes(io.flash[M8.app_size:]),before[M8.app_size:])
                        self.assertEqual((job/'before.flash.bin').read_bytes(),before)
                        self.assertEqual(report['status'],'programmed_and_verified');self.assertTrue(report['boot_unchanged'])
                        self.assertTrue(io.writes);self.assertEqual(io.writes[-1],0);self.assertTrue(io.held)

    def test_old_mat_r2_fixture_is_rejected(self):
        original=(FIXTURES/'r2_pd3_115200_123456.flash.bin').read_bytes()
        with self.assertRaises(ValueError):ProfileInspector(M8)(original,115200,0x123456)
