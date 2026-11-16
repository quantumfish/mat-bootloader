"""PB is a separate selected target; UART does not identify the silicon signature."""
from contextlib import redirect_stderr, redirect_stdout
import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

import main as flasher_main
from mat_flasher import maintenance, workflow
from mat_flasher.engine import Session
from mat_flasher.profile import ProfileInspector
from mat_flasher.protocol import DEVICES, device, validate_baud
from test_modern import ModernIO, application

FIXTURES=Path(__file__).parent/'fixtures'

def fixture(de=False, pb=True):
    prefix='atmega328pb' if pb else 'atmega328'
    return (FIXTURES/f'{prefix}_nano_16mhz_250000_{"de_pd2" if de else "no_de"}_pd5_123456.flash.bin').read_bytes()


class ATmega328PBTests(unittest.TestCase):
    def test_pb_geometry_is_explicit_and_cli_preserves_selected_target(self):
        target=device('atmega328pb')
        self.assertEqual(target.label,'ATmega328PB')
        self.assertNotEqual(target,device('atmega328'))
        self.assertEqual((target.flash_size,target.app_size,target.page_size,target.boot_bytes,target.info_address),
                         (32768,0x7e00,128,512,0x8000))
        self.assertEqual(validate_baud(250000,target),250000)
        with patch('sys.argv',['flasher','--mcu','atmega328pb','find','--baud','250000','--port','COM22']), \
             patch.object(workflow,'run',return_value=[]) as run,redirect_stdout(io.StringIO()):
            self.assertEqual(flasher_main.main(),0)
            self.assertEqual(run.call_args.kwargs['mcu'],'atmega328pb')
        with patch('sys.argv',['flasher','--mcu','atmega328pbx','find']), \
             patch.object(workflow,'run') as run,redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:flasher_main.main()
            self.assertEqual(raised.exception.code,2);run.assert_not_called()

    def test_exact_pb_profiles_do_not_claim_silicon_identification(self):
        inspect=ProfileInspector('atmega328pb')
        for de in (False,True):
            with self.subTest(de=de):
                original=fixture(de);profile=inspect(original,250000,0x123456)
                self.assertEqual(original,fixture(de,False))
                self.assertEqual((profile['mcu'],profile['selected_mcu']),('ATmega328PB','atmega328pb'))
                self.assertIs(profile['silicon_identified'],False)
                self.assertEqual((profile['cpu_hz'],profile['baud']),(16000000,250000))
                self.assertEqual(profile['code_bytes'],256 if de else 254)
                self.assertEqual(profile['boot_layout'],'contiguous')
                self.assertEqual(profile['de_enabled'],de)
                self.assertEqual((profile['led'],profile['led_active_level']),('PD5',1))
                # Identical bytes may be inspected for P; this is expected,
                # and must never be presented as an observed ISP signature.
                p=ProfileInspector('atmega328')(original,250000,0x123456)
                self.assertEqual(p['selected_mcu'],'atmega328')
                self.assertIs(p['silicon_identified'],False)
                with self.assertRaises(ValueError):inspect(original,57600,0x123456)
                with self.assertRaises(ValueError):inspect(original,250000,0x123457)

    def test_every_pb_boot_byte_and_erased_tail_must_match(self):
        inspect=ProfileInspector('atmega328pb')
        for de in (False,True):
            original=fixture(de)
            for address in range(0x7e00,0x8000):
                changed=bytearray(original);changed[address]^=1
                with self.assertRaises(ValueError,msg=f'de={de} address={address:04X}'):
                    inspect(changed,250000,0x123456)

    def test_pb_never_accepts_legacy_sparse_code(self):
        inspect=ProfileInspector('atmega328pb')
        for variant in ('pd5','no_de_pd2_low'):
            legacy=(FIXTURES/f'atmega328_sparse_{variant}_123456.flash.bin').read_bytes()
            for baud in (115200,250000):
                with self.subTest(variant=variant,baud=baud),self.assertRaises(ValueError):
                    inspect(legacy,baud,0x123456)
        self.assertEqual(inspect(fixture(),115200,0x123456)['cpu_hz'],7372800)

    def test_changing_pb_target_is_rejected_before_port_use(self):
        connection=maintenance.Connection(threading.Event(),lambda *args:None,lambda *args:None)
        connection.io=MagicMock();connection.device=device('atmega328pb');connection.baud=250000
        connection.adapter={'uid':'fixture','port':'COM22'}
        with patch.object(maintenance,'prepare_transport') as prepare:
            with self.assertRaisesRegex(RuntimeError,'MCU'):
                connection.open(250000,mcu='atmega328')
            with self.assertRaisesRegex(RuntimeError,'MCU'):
                connection.execute('find',baud=250000,mcu='atmega328')
            prepare.assert_not_called()
        self.assertFalse(connection.io.mock_calls)
        for unknown in ('atmega328pbx','m328pb'):
            with patch.object(workflow,'prepare_transport') as prepare:
                with self.assertRaises(ValueError):workflow.run('find',baud=250000,mcu=unknown)
                prepare.assert_not_called()

    def test_pb_application_program_keeps_full_boot_and_target_in_report(self):
        for de in (False,True):
            with self.subTest(de=de),tempfile.TemporaryDirectory() as folder:
                before=fixture(de);transport=ModernIO('atmega328pb',before)
                session=Session(transport,0x123456,250000,ProfileInspector('atmega328pb'),
                                lambda:transport.now,'atmega328pb')
                job,report=session.flash(application(transport.target),folder,keep_boot=True)
                self.assertEqual(report['mcu'],'atmega328pb')
                self.assertEqual(report['info']['profile']['selected_mcu'],'atmega328pb')
                self.assertEqual(transport.flash[0x7e00:],before[0x7e00:])
                self.assertEqual((job/'after.flash.bin').read_bytes(),bytes(transport.flash))
                self.assertEqual(transport.writes[-1],0)
                self.assertTrue(transport.held)
