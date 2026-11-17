"""Nano 16 MHz images retain exact full-boot validation and MCU restrictions."""
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from mat_flasher import maintenance, workflow
from mat_flasher.engine import Session
from mat_flasher.profile import ProfileInspector
from mat_flasher.protocol import BAUDS, device, validate_baud
from test_modern import ModernIO, application

FIXTURES=Path(__file__).parent/'fixtures'

def fixture(de=False):
    return (FIXTURES/f'atmega328_nano_16mhz_250000_{"de_pd2" if de else "no_de"}_pd5_123456.flash.bin').read_bytes()


class NanoTests(unittest.TestCase):
    def test_exact_nano_no_de_and_full_de_profiles(self):
        inspect=ProfileInspector('atmega328')
        self.assertIn(250000,BAUDS)
        for de in (False,True):
            with self.subTest(de=de):
                flash=fixture(de);profile=inspect(flash,250000,0x123456)
                self.assertEqual((profile['cpu_hz'],profile['baud']),(16000000,250000))
                self.assertEqual((profile['boot_start'],profile['boot_bytes']),(0x7e00,512))
                self.assertEqual(profile['boot_layout'],'contiguous')
                self.assertEqual(profile['code_bytes'],256 if de else 250)
                self.assertEqual(profile['de_enabled'],de)
                self.assertEqual(profile['de'],'PD2' if de else None)
                self.assertEqual((profile['led'],profile['led_active_level']),('PD5',1))
                self.assertEqual(flash[0x7e00+profile['code_bytes']:],b'\xff'*(512-profile['code_bytes']))
                with self.assertRaises(ValueError):inspect(flash,57600,0x123456)
                with self.assertRaises(ValueError):inspect(flash,250000,0x123457)

    def test_every_nano_boot_byte_and_padding_is_verified(self):
        inspect=ProfileInspector('atmega328')
        for de in (False,True):
            original=fixture(de)
            for address in range(0x7e00,0x8000):
                changed=bytearray(original);changed[address]^=1
                with self.assertRaises(ValueError,msg=f'de={de} address={address:04X}'):
                    inspect(changed,250000,0x123456)

    def test_implicit_nano_clock_rejected_above_low_voltage_part_rating(self):
        for mcu in ('atmega8l','atmega16l'):
            with self.subTest(mcu=mcu):
                with self.assertRaisesRegex(ValueError,'16 MHz'):validate_baud(250000,mcu)
                with patch.object(workflow,'prepare_transport') as prepare:
                    with self.assertRaisesRegex(ValueError,'16 MHz'):
                        workflow.run('find',baud=250000,mcu=mcu)
                    prepare.assert_not_called()
                connection=maintenance.Connection(threading.Event(),lambda *args:None,lambda *args:None)
                with patch.object(maintenance,'prepare_transport') as prepare:
                    with self.assertRaisesRegex(ValueError,'16 MHz'):
                        connection.open(250000,mcu=mcu)
                    prepare.assert_not_called()
                with self.assertRaisesRegex(ValueError,'16 MHz'):
                    ProfileInspector(mcu)(bytes(device(mcu).flash_size),250000,0x123456)
        self.assertEqual(validate_baud(250000,'atmega328'),250000)
        with self.assertRaises(ValueError):validate_baud(500000,'atmega328')

    def test_legacy_images_do_not_match_nano_profile(self):
        inspect=ProfileInspector('atmega328')
        for name in ('atmega328_sparse_pd5_123456.flash.bin',
                     'atmega328_sparse_no_de_pd2_low_123456.flash.bin'):
            with self.subTest(name=name),self.assertRaises(ValueError):
                inspect((FIXTURES/name).read_bytes(),250000,0x123456)

    def test_equal_uart_divisor_does_not_claim_physical_clock_measurement(self):
        inspect=ProfileInspector('atmega328')
        # 7372800 / (16 * 115200) == 16000000 / (16 * 250000).
        # Clock and voltage are not encoded in the boot section or read by UART.
        original=(FIXTURES/'atmega328_pd5_123456.flash.bin').read_bytes()
        self.assertEqual(fixture(True),original)
        self.assertEqual(inspect(original,115200,0x123456)['cpu_hz'],7372800)
        self.assertEqual(inspect(original,250000,0x123456)['cpu_hz'],16000000)

    def test_nano_program_verify_keeps_boot_and_skips_identical_pages(self):
        for de in (False,True):
            with self.subTest(de=de),tempfile.TemporaryDirectory() as folder:
                before=fixture(de);io=ModernIO('atmega328',before)
                session=Session(io,0x123456,250000,ProfileInspector('atmega328'),lambda:io.now,'atmega328')
                image=application(io.target)
                job,report=session.flash(image,folder,keep_boot=True)
                self.assertEqual((job/'before.flash.bin').read_bytes(),before)
                self.assertEqual(io.flash[:0x7e00],image)
                self.assertEqual(io.flash[0x7e00:],before[0x7e00:])
                self.assertTrue(report['boot_retained']);self.assertTrue(io.held)
                self.assertEqual(io.writes[-1],0)
                previous_writes=len(io.writes)
                _,unchanged=Session(io,0x123456,250000,ProfileInspector('atmega328'),lambda:io.now,'atmega328').flash(image,folder,keep_boot=True)
                self.assertEqual(unchanged['writes_attempted'],0)
                self.assertEqual(unchanged['pages_skipped'],252)
                self.assertEqual(len(io.writes),previous_writes)
                self.assertTrue(io.held)
