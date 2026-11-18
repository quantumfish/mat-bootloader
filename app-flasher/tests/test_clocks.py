"""Selected frequency is a contract, not a measurement or an inferred identity."""
import ctypes as C
from contextlib import redirect_stderr,redirect_stdout
import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from mat_flasher import avrdude_cli as cli,maintenance,workflow
from mat_flasher.engine import Session
from mat_flasher.profile import ProfileInspector,library_path
from mat_flasher.protocol import DEVICES,CLOCKS,BAUDS,allowed_clocks,allowed_bauds,parse_clock,validate_baud
from test_modern import ModernIO,application
import main

FIXTURES=Path(__file__).resolve().parents[1]/'build/clock-fixtures'

class ClockProfiles(unittest.TestCase):
    def test_native_and_python_supported_pair_tables_match(self):
        dll=C.CDLL(str(library_path()))
        dll.profile_clock_allowed.argtypes=[C.c_char_p,C.c_uint]
        dll.profile_baud_allowed.argtypes=[C.c_uint,C.c_uint]
        for name in DEVICES:
            for hz in (*CLOCKS,1000000,24000000):
                self.assertEqual(bool(dll.profile_clock_allowed(name.encode(),hz)),hz in allowed_clocks(name))
        for hz in CLOCKS:
            for baud in (*BAUDS,500000,115201):
                self.assertEqual(bool(dll.profile_baud_allowed(hz,baud)),baud in allowed_bauds(hz))

    def test_every_exact_mcu_clock_uart_and_gpio_mode_regenerates(self):
        expected=0
        for name in DEVICES:
            for hz in allowed_clocks(name):
                inspect=ProfileInspector(name,hz)
                for baud in allowed_bauds(hz):
                    for de in (0,1):
                        for led in (0,1):
                            expected+=1
                            with self.subTest(mcu=name,hz=hz,baud=baud,de=de,led=led):
                                path=FIXTURES/f'{name}_{hz}_{baud}_{de}_{led}.bin'
                                self.assertTrue(path.is_file(),'Run tools/build_windows.ps1 to generate offline clock fixtures')
                                flash=path.read_bytes();profile=inspect(flash,baud,0x123456)
                                self.assertEqual(inspect.boot(flash[DEVICES[name].app_size:],baud,0x123456),profile)
                                self.assertEqual((profile['selected_mcu'],profile['cpu_hz'],profile['baud']),(name,hz,baud))
                                self.assertEqual((profile['de_enabled'],profile['led_enabled']),(bool(de),bool(led)))
                                self.assertFalse(profile['clock_measured']);self.assertFalse(profile['silicon_identified'])
                                corrupted=bytearray(flash);corrupted[-1]^=1
                                with self.assertRaises(ValueError):inspect(corrupted,baud,0x123456)
                                with self.assertRaises(ValueError):inspect.boot(corrupted[DEVICES[name].app_size:],baud,0x123456)
        self.assertGreater(expected,700)

    def test_normal_uart_rounding_examples_and_u2x_only_pairs(self):
        self.assertEqual(allowed_bauds(1000000),(4800,))
        self.assertEqual(allowed_bauds(4000000),(4800,9600,19200,250000))
        self.assertEqual(allowed_bauds(8000000),(4800,9600,19200,38400,250000))
        self.assertEqual(allowed_bauds(12000000),(4800,9600,19200,57600,250000))
        self.assertEqual(allowed_bauds(16000000),(4800,9600,19200,38400,250000))
        self.assertEqual(allowed_bauds(20000000),(9600,19200,38400,57600,115200,250000))

    def test_bad_clock_uart_pairs_fail_before_opening_hardware(self):
        for mcu,hz,baud in (('atmega8l',16000000,250000),('atmega16l',12000000,250000),
                            ('atmega16',20000000,250000),('atmega328pb',16000000,115200),
                            ('atmega88',3686400,460800),('atmega328p',8000000,115200)):
            with self.subTest(mcu=mcu,hz=hz,baud=baud):
                with patch.object(workflow,'prepare_transport') as transport:
                    with self.assertRaises(ValueError):workflow.run('find',baud=baud,mcu=mcu,cpu_hz=hz)
                    transport.assert_not_called()
                conn=maintenance.Connection(threading.Event(),lambda *a:None,lambda *a:None)
                with patch.object(maintenance,'prepare_transport') as transport:
                    with self.assertRaises(ValueError):conn.open(baud,mcu=mcu,cpu_hz=hz)
                    transport.assert_not_called()

    def test_uart_divisor_mismatch_never_writes_and_connection_clock_is_bound(self):
        flash=(FIXTURES/'atmega328p_16000000_250000_0_1.bin').read_bytes()
        io_target=ModernIO('atmega328p',flash)
        with tempfile.TemporaryDirectory() as folder:
            session=Session(io_target,0x123456,250000,ProfileInspector('atmega328p',8000000),lambda:io_target.now,'atmega328p')
            with self.assertRaises(ValueError):session.flash(application(io_target.target),folder)
        self.assertFalse(io_target.writes)
        conn=maintenance.Connection(threading.Event(),lambda *a:None,lambda *a:None)
        conn.io=io_target;conn.device=io_target.target;conn.baud=250000;conn.cpu_hz=16000000
        with self.assertRaisesRegex(RuntimeError,'frequency'):conn.open(250000,mcu='atmega328p',cpu_hz=8000000)

    def test_equal_divisor_images_report_explicit_choice_not_measured_frequency(self):
        a=(FIXTURES/'atmega328p_16000000_250000_0_1.bin').read_bytes()
        b=(FIXTURES/'atmega328p_7372800_115200_0_1.bin').read_bytes()
        self.assertEqual(a,b)
        for hz,baud in ((16000000,250000),(7372800,115200)):
            result=ProfileInspector('atmega328p',hz)(a,baud,0x123456)
            self.assertEqual(result['cpu_hz'],hz);self.assertFalse(result['clock_measured'])

    def test_both_clis_propagate_clock_and_exact_part_names(self):
        with patch('sys.argv',['flasher','--mcu','atmega16l','--clock','8000000','find','--baud','250000','--port','COM22']),patch.object(workflow,'run',return_value=[]) as run,redirect_stdout(io.StringIO()):
            self.assertEqual(main.main(),0)
            self.assertEqual(run.call_args.kwargs['cpu_hz'],8000000)
            self.assertEqual(run.call_args.kwargs['mcu'],'atmega16l')
        for part in ('m8','m8l','m16l','m16a','m88p','m168p','m328p','m328pb'):
            args=cli.prepare(cli.parser().parse_args(['-p'+part,'-PCOM22','-b250000','-xclock=8000000UL']))
            self.assertEqual(args.target.name,'atmega'+part[1:]);self.assertEqual(args.cpu_hz,8000000)
        for extra in ('clock=7372800','clock=16000000Lx','clock=-1','clock=20.0'):
            with patch.object(cli,'prepare_transport') as transport,redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(['-pm328p','-PCOM22','-b250000','-x'+extra]),2)
                transport.assert_not_called()
        self.assertEqual(parse_clock('3686400L'),3686400)
        self.assertEqual(validate_baud(250000,'atmega8l',8000000),250000)
        self.assertEqual(validate_baud(250000,'atmega8',16000000),250000)
        self.assertNotIn(20000000,allowed_clocks('atmega8'))
