"""Current WDT-off recognition, explicit MCU grades and rejected old images."""
from contextlib import redirect_stderr
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mat_flasher import avrdude_cli as cli
from mat_flasher.engine import Session
from mat_flasher.profile import ProfileInspector
from mat_flasher.protocol import DEVICES,allowed_clocks,device
from test_modern import ModernIO,application

FIXTURES=Path(__file__).parent/'fixtures'
CASES={
    'atmega8':'m8_fftail_de1_led1_123456.flash.bin',
    'atmega8l':'m8_fftail_de1_led1_123456.flash.bin',
    'atmega16':'m16_pd5_115200_123456.flash.bin',
    'atmega16l':'m16_pd5_115200_123456.flash.bin',
    'atmega16a':'m16_pd5_115200_123456.flash.bin',
    'atmega88':'atmega88_pd5_123456.flash.bin',
    'atmega88p':'atmega88_pd5_123456.flash.bin',
    'atmega168':'atmega168_pd5_123456.flash.bin',
    'atmega168p':'atmega168_pd5_123456.flash.bin',
    'atmega328':'atmega328_pd5_123456.flash.bin',
    'atmega328p':'atmega328_pd5_123456.flash.bin',
    'atmega328pb':'atmega328pb_nano_16mhz_250000_de_pd2_pd5_123456.flash.bin',
}

class WatchdogOffTests(unittest.TestCase):
    def test_all_twelve_targets_have_current_handoff_contract(self):
        self.assertEqual(set(DEVICES),set(CASES))
        for name,filename in CASES.items():
            with self.subTest(mcu=name):
                baud=250000 if name=='atmega328pb' else 115200
                profile=ProfileInspector(name)((FIXTURES/filename).read_bytes(),baud,0x123456)
                self.assertIn('wdt-off',profile['profile'])
                self.assertTrue(profile['watchdog_on_in_boot'])
                self.assertFalse(profile['watchdog_on_at_application'])
                self.assertFalse(profile['watchdog_fuse_checked'])
                self.assertEqual(profile['wdton_must_be_unprogrammed'],name not in ('atmega16','atmega16l','atmega16a'))
                self.assertEqual(profile['code_bytes'],254 if name in ('atmega8','atmega8l','atmega16','atmega16l','atmega16a') else 256)
                self.assertEqual(profile['selected_mcu'],name)
                self.assertEqual(profile['mcu'],DEVICES[name].label)

    def test_previous_wdt_on_code_never_reaches_write(self):
        for name,filename in CASES.items():
            old=FIXTURES/('wdton_0_6_'+filename)
            with self.subTest(mcu=name),tempfile.TemporaryDirectory() as folder:
                flash=old.read_bytes();target=device(name);baud=250000 if name=='atmega328pb' else 115200
                transport=ModernIO(name,flash)
                session=Session(transport,0x123456,baud,ProfileInspector(name),lambda:transport.now,name)
                with self.assertRaises(ValueError):session.flash(application(target),folder)
                self.assertFalse(transport.writes)
                self.assertEqual(bytes(transport.flash),flash)

    def test_atmega8_grade_and_console_aliases_are_distinct(self):
        self.assertEqual(allowed_clocks('atmega8')[-1],16000000)
        self.assertEqual(allowed_clocks('atmega8l')[-1],8000000)
        for name in ('m8','atmega8','m8l','atmega8l'):
            args=cli.prepare(cli.parser().parse_args(['-p'+name,'-PCOM22']))
            self.assertEqual(args.target.name,'atmega8l' if name.endswith('l') else 'atmega8')

    def test_eeprom_operations_are_honestly_rejected_before_any_hardware(self):
        for operation in ('r','w','v'):
            with self.subTest(operation=operation),patch.object(cli,'HardwareLease') as lease,\
                    patch.object(cli,'SerialTransport') as serial,patch.object(cli,'prepare_transport') as prepare,\
                    patch.object(cli,'discover') as discovery,redirect_stderr(io.StringIO()) as error:
                result=cli.main(['-pm328pb','-PCOM22',f'-Ueeprom:{operation}:data.bin:r'])
                self.assertEqual(result,2)
                self.assertIn('no EEPROM read/write/verify command',error.getvalue())
                lease.assert_not_called();serial.assert_not_called();prepare.assert_not_called();discovery.assert_not_called()
