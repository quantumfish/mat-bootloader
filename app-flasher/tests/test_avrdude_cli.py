"""AVRDUDE argument compatibility and real Guard24 engine, no physical hardware."""
from contextlib import ExitStack,redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from mat_flasher import avrdude_cli as cli
from mat_flasher import transport,workflow
from mat_flasher.engine import ProtocolError
from test_modern import ModernIO,application

class ConsoleIO(ModernIO):
    break_mode="native"
    def __init__(self):
        super().__init__('atmega328pb',
            (Path(__file__).parent/'fixtures/atmega328pb_nano_16mhz_250000_no_de_pd5_123456.flash.bin').read_bytes())
        self.events=[];self.closed=False;self.dtr_failure=False
        self.reads_before_first_write=None
    def write(self,data):
        if data[0]==2 and self.reads_before_first_write is None:self.reads_before_first_write=self.reads
        super().write(data)
    def set_break(self,value):
        self.events.append(('break',value));super().set_break(value)
    def pause(self,value):
        self.events.append(('pause',value));super().pause(value)
    def reset_dtr(self):
        assert self.held
        self.events.append(('dtr',True))
        if self.dtr_failure:raise RuntimeError('DTR failed')
    def __enter__(self):return self
    def __exit__(self,*args):self.set_break(False);self.closed=True

class ConsoleTests(unittest.TestCase):
    def args(self,extra=()):
        # These existing protocol regressions exercise the explicit mode.
        # Automatic negotiation has parser-state tests in test_auto_break.
        mode=[] if any(option.startswith('-xbreak=') for option in extra) else ['-xbreak=native']
        return cli.parser().parse_args(['-pm328pb','-carduino','-PCOM22','-b250000','-xid=123456',*mode,*extra])
    def environment(self,serial,folder):
        stack=ExitStack();self.addCleanup(stack.close)
        stack.enter_context(patch.object(cli,'HardwareLease'))
        port=stack.enter_context(patch.object(cli,'SerialTransport',return_value=serial))
        stack.enter_context(patch.object(cli,'job_root',return_value=Path(folder)/'jobs'))
        return port
    def input(self,folder,data=None,name='application.bin'):
        path=Path(folder)/name;path.write_bytes(data if data is not None else application(cli.device('atmega328pb')))
        return path
    def run_cli(self,args,serial,folder):
        port=self.environment(serial,folder);out=io.BytesIO();err=io.StringIO()
        code=cli.execute(cli.prepare(args),out,err)
        self.assertEqual(port.call_count,1)
        return code,out.getvalue(),err.getvalue()

    def test_arduino_recipe_combined_arguments_and_windows_filename(self):
        args=self.args(['-vvq','-D','-A','-CC:\\Arduino\\avrdude.conf'])
        cli.prepare(args)
        self.assertEqual((args.v,args.q,args.reset,args.target.name),(2,1,'dtr','atmega328pb'))
        parsed=cli.memory_operation(r'flash:w:C:\build folder\blink.hex:i')
        self.assertEqual((parsed.operation,parsed.path,parsed.format),('w',r'C:\build folder\blink.hex','i'))
        parsed=cli.memory_operation(r'flash:v:D:\firmware.bin')
        self.assertEqual((parsed.path,parsed.format),(r'D:\firmware.bin','a'))
        for part,target in cli.PARTS.items():
            parsed=self.args();parsed.p=part;parsed.b=115200
            self.assertEqual(cli.prepare(parsed).target.name,target)

    def test_unsupported_options_images_and_memories_fail_before_hardware(self):
        failures=[['-V'],['-F'],['-e'],['-Ueeprom:w:data.bin:r'],['-Ulfuse:r:-:r'],
                  ['-Uflash:w:data.bin:m'],['-xbackup=maybe'],['-xreset=unknown'],['-xid=0'],
                  ['-xid=FFFFFF'],['-xid=1234567'],['-xunknown=1'],['-xid=2'],['-b9601'],
                  ['-xtransport=cntr440'],['-punknown'],
                  ['-Uflash:w:missing.bin:r']]
        for bad in failures:
            with self.subTest(bad=bad),patch.object(cli,'prepare_transport') as prepare,redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(['-pm328pb','-PCOM22','-b250000','-xid=123456',*bad]),2)
                prepare.assert_not_called()
        for bad in ('-B1','-t','--unsafe','-nfoo'):
            with self.subTest(bad=bad),patch.object(cli,'prepare_transport') as prepare,redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as raised:cli.main(['-pm328pb','-PCOM22',bad])
                self.assertEqual(raised.exception.code,2);prepare.assert_not_called()

    def test_explicit_format_wins_over_extension_and_all_inputs_preflight(self):
        with tempfile.TemporaryDirectory() as folder:
            binary=self.input(folder,b'\x00\xc0','really.hex')
            args=cli.prepare(self.args([f'-Uflash:w:{binary}:r']))
            self.assertEqual(len(args.operations[0].data),0x7e00)
            self.assertEqual(args.operations[0].data[:2],b'\x00\xc0')
            hexfile=self.input(folder,cli.encode_hex(b'\x00\xc0'),'really.bin')
            self.assertEqual(cli.prepare(self.args([f'-Uflash:w:{hexfile}:i'])).operations[0].data,args.operations[0].data)
            with patch.object(cli,'prepare_transport') as prepare,redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(['-pm328pb','-PCOM22','-b250000',f'-Uflash:w:{binary}:r','-Uflash:v:missing:r']),2)
                prepare.assert_not_called()
            # A valid RJMP may start with 0x3A (ASCII ':'); it is still raw binary.
            raw=self.input(folder,b'\x3a\xc0','colon.bin')
            self.assertEqual(cli.prepare(self.args([f'-Uflash:w:{raw}:a'])).operations[0].data[:2],b'\x3a\xc0')

    def test_read_output_cannot_be_later_input_even_if_old_file_exists(self):
        with tempfile.TemporaryDirectory() as folder:
            for exists in (False,True):
                for operation in ('v','w'):
                    for case_alias in (False,True):
                        with self.subTest(exists=exists,operation=operation,case_alias=case_alias):
                            path=Path(folder)/'dump.hex'
                            if exists:path.write_bytes(cli.encode_hex(b'\x00\xc0'))
                            elif path.exists():path.unlink()
                            later=str(path).upper() if case_alias else str(path)
                            with patch.object(cli,'prepare_transport') as prepare,redirect_stderr(io.StringIO()) as errors:
                                self.assertEqual(cli.main(['-pm328pb','-PCOM22',f'-Uflash:r:{path}:i',f'-Uflash:{operation}:{later}:i']),2)
                                self.assertIn('read output cannot be reused',errors.getvalue());prepare.assert_not_called()
            with self.assertRaisesRegex(ValueError,'only once'):
                cli.prepare(self.args([f'-Uflash:r:{path}:i',f'-Uflash:r:{str(path).upper()}:r']))

    def test_boot_writes_rejected_and_full_flash_verify_allowed(self):
        serial=ConsoleIO()
        with tempfile.TemporaryDirectory() as folder:
            dump=self.input(folder,serial.flash)
            with self.assertRaises(ValueError):cli.prepare(self.args([f'-Uflash:w:{dump}:r']))
            args=cli.prepare(self.args([f'-Uflash:v:{dump}:r']))
            self.assertEqual(len(args.operations[0].addresses),32768)
            self.run_cli(args,serial,folder)
        self.assertFalse(serial.writes);self.assertTrue(serial.closed);self.assertFalse(serial.held)

    def test_read_full_flash_to_stdout_is_binary_clean(self):
        serial=ConsoleIO();before=bytes(serial.flash)
        with tempfile.TemporaryDirectory() as folder:
            code,out,err=self.run_cli(self.args(['-Uflash:r:-:r','-A','-CC:\\unused.conf']),serial,folder)
        self.assertEqual(code,0);self.assertEqual(out,before);self.assertEqual(len(out),32768)
        self.assertIn('configuration is not read',err);self.assertIn('ISP signature',err)
        self.assertEqual(serial.events[:3],[('break',True),('dtr',True),('pause',.100)])
        self.assertFalse(serial.writes);self.assertTrue(serial.closed)

    def test_explicit_slow_zero_routes_without_changing_protocol_or_implicit_dtr(self):
        serial=ConsoleIO();before=bytes(serial.flash)
        with tempfile.TemporaryDirectory() as folder:
            constructor=self.environment(serial,folder)
            args=cli.prepare(self.args(['-cmatguard24','-xbreak=slow-zero','-Uflash:r:-:r']))
            stdout,stderr=io.BytesIO(),io.StringIO()
            self.assertEqual(cli.execute(args,stdout,stderr),0)
            self.assertEqual(constructor.call_args.kwargs,{'break_mode':'slow-zero'})
        self.assertEqual(stdout.getvalue(),before)
        self.assertIn('break=slow-zero',stderr.getvalue())
        self.assertFalse(any(event[0]=='dtr' for event in serial.events))
        self.assertFalse(serial.writes)

    def test_legacy_com_alias_keeps_read_verify_without_hid_and_only_explicit_arduino_reset(self):
        for programmer in ('matguard24','arduino'):
            with self.subTest(programmer=programmer),tempfile.TemporaryDirectory() as folder:
                serial=ConsoleIO();constructor=self.environment(serial,folder)
                args=cli.prepare(self.args(['-c'+programmer,'-Pcntr440','-xbreak=slow-zero','-Uflash:r:-:r']))
                output,errors=io.BytesIO(),io.StringIO()
                with patch.object(workflow,'cntr_devices',return_value=[{'port':'COM22','uid':'fixture'}]), \
                     patch.object(transport,'cntr_state',side_effect=OSError('No HID interface')) as hid:
                    self.assertEqual(cli.execute(args,output,errors),0)
                    hid.assert_not_called()
                self.assertEqual(output.getvalue(),bytes(serial.flash))
                self.assertEqual(len(constructor.call_args.args),3)
                self.assertEqual(constructor.call_args.kwargs,{'break_mode':'slow-zero'})
                self.assertIn('deprecated',errors.getvalue())
                self.assertEqual(sum(event[0]=='dtr' for event in serial.events),int(programmer=='arduino'))
                self.assertFalse(serial.writes)

    def test_slow_zero_console_prompt_allows_power_cycle(self):
        serial=ConsoleIO()
        with tempfile.TemporaryDirectory() as folder:
            self.environment(serial,folder)
            args=cli.prepare(self.args(['-cmatguard24','-xbreak=slow-zero','-xreset=prompt']))
            stdout,stderr=io.BytesIO(),io.StringIO()
            self.assertEqual(cli.execute(args,stdout,stderr,prompt=lambda:None),0)
        self.assertIn('power',stderr.getvalue().lower())
        self.assertIn('600',stderr.getvalue())
        self.assertIn('RESET',stderr.getvalue())

    def test_repeatable_write_verify_read_in_one_connection_without_backups(self):
        serial=ConsoleIO();boot=bytes(serial.flash[0x7e00:])
        with tempfile.TemporaryDirectory() as folder:
            source=self.input(folder);output=Path(folder)/'read.hex'
            args=self.args(['-D','-xbackup=none',f'-Uflash:w:{source}:r',f'-Uflash:v:{source}:r',f'-Uflash:r:{output}:i'])
            code,stdout,_=self.run_cli(args,serial,folder)
            self.assertEqual(code,0);self.assertEqual(stdout,b'')
            decoded,addresses=cli.decode_input(output.read_bytes(),'i',32768)
            self.assertEqual(decoded,bytes(serial.flash));self.assertEqual(len(addresses),32768)
            self.assertEqual(serial.flash[0x7e00:],boot);self.assertEqual(serial.writes[-1],0)
            self.assertEqual(serial.reads_before_first_write,2*128+2) # double fullFlash + two boot chunks
            job=next((Path(folder)/'jobs').iterdir())
            self.assertFalse((job/'before.flash.bin').exists());self.assertFalse((job/'after.flash.bin').exists())
            self.assertEqual((job/'application.bin').read_bytes(),source.read_bytes())
            for name in ('request.json','preflight.json','result.json'):
                report=json.loads((job/name).read_text(encoding='utf-8'));self.assertFalse(report['backup_retained'])
            self.assertEqual(report['status'],'programmed_and_verified');self.assertTrue(report['boot_unchanged'])
            self.assertEqual(report['transport']['break_mode'],'native')
        self.assertEqual(sum(event[0]=='dtr' for event in serial.events),1);self.assertTrue(serial.closed)

    def test_default_backups_and_repeated_write_counts_are_per_job(self):
        serial=ConsoleIO()
        with tempfile.TemporaryDirectory() as folder:
            source=self.input(folder)
            self.run_cli(self.args([f'-Uflash:w:{source}:r',f'-Uflash:w:{source}:r']),serial,folder)
            reports=[]
            for job in (Path(folder)/'jobs').iterdir():
                self.assertEqual(len((job/'before.flash.bin').read_bytes()),32768)
                self.assertEqual(len((job/'after.flash.bin').read_bytes()),32768)
                reports.append(json.loads((job/'result.json').read_text(encoding='utf-8')))
            self.assertEqual(sorted(report['writes_attempted'] for report in reports),[0,4])
            self.assertTrue(all(report['backup_retained'] for report in reports))

    def test_no_write_mode_probes_but_never_calls_flash_or_creates_jobs(self):
        serial=ConsoleIO();before=bytes(serial.flash)
        with tempfile.TemporaryDirectory() as folder:
            source=self.input(folder)
            with patch.object(cli.Session,'flash',side_effect=AssertionError('WRITE forbidden')):
                code,out,err=self.run_cli(self.args(['-n',f'-Uflash:w:{source}:r','-Uflash:r:-:r']),serial,folder)
            self.assertEqual(code,0);self.assertEqual(out,before);self.assertIn('WRITE skipped',err)
            self.assertFalse((Path(folder)/'jobs').exists())
        self.assertEqual(bytes(serial.flash),before);self.assertFalse(serial.writes)

    def test_discovery_requires_exactly_one_and_lists_ambiguous_ids(self):
        for ids in ([],[0x123456,0x654321],[0x123456]):
            with self.subTest(ids=ids),tempfile.TemporaryDirectory() as folder:
                serial=ConsoleIO();args=self.args();args.x=[];args=cli.prepare(args)
                self.environment(serial,folder)
                with patch.object(cli,'discover',return_value=ids) as discover:
                    if len(ids)==1:cli.execute(args,io.BytesIO(),io.StringIO())
                    else:
                        with self.assertRaisesRegex(RuntimeError,'Expected exactly one') as error:
                            cli.execute(args,io.BytesIO(),io.StringIO())
                        for value in ids:self.assertIn(f'{value:06X}',str(error.exception))
                    discover.assert_called_once()
                self.assertFalse(serial.writes);self.assertTrue(serial.closed)

    def test_dtr_failure_or_wrong_profile_stops_before_any_write(self):
        for mode in ('dtr','profile'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as folder:
                serial=ConsoleIO();serial.dtr_failure=mode=='dtr'
                if mode=='profile':serial.flash[0x7fff]^=1
                source=self.input(folder);self.environment(serial,folder)
                with self.assertRaises((RuntimeError,ValueError)):
                    cli.execute(cli.prepare(self.args([f'-Uflash:w:{source}:r'])),io.BytesIO(),io.StringIO())
                self.assertFalse(serial.writes);self.assertTrue(serial.closed)

    def test_no_backup_still_requires_two_matching_reads(self):
        serial=ConsoleIO();original=serial.write
        def unstable(data):
            if serial.selects==3 and data[:4]==b'\x03\x00\x00\x00':serial.flash[128]^=1
            original(data)
        serial.write=unstable
        with tempfile.TemporaryDirectory() as folder:
            source=self.input(folder);self.environment(serial,folder)
            with self.assertRaisesRegex(ProtocolError,'Two complete Flash reads'):
                cli.execute(cli.prepare(self.args(['-xbackup=none',f'-Uflash:w:{source}:r'])),io.BytesIO(),io.StringIO())
        self.assertFalse(serial.writes)

    def test_verify_only_compares_supplied_addresses(self):
        serial=ConsoleIO()
        with tempfile.TemporaryDirectory() as folder:
            source=self.input(folder,bytes(serial.flash[:4]))
            self.run_cli(self.args([f'-Uflash:v:{source}:r']),serial,folder)
            source.write_bytes(b'\0'*4)
            serial=ConsoleIO();self.environment(serial,folder)
            with self.assertRaisesRegex(cli.VerifyMismatch,'0x0000'):
                cli.execute(cli.prepare(self.args([f'-Uflash:v:{source}:r'])),io.BytesIO(),io.StringIO())
        self.assertFalse(serial.writes)

    def test_prompt_pipe_accepts_confirmation_and_rejects_eof_before_probe(self):
        for response in ('\n',''):
            with self.subTest(response=response),tempfile.TemporaryDirectory() as folder:
                serial=ConsoleIO();self.environment(serial,folder)
                args=cli.prepare(self.args(['-xreset=prompt']))
                with patch.object(cli.sys,'stdin',io.StringIO(response)):
                    if response:cli.execute(args,io.BytesIO(),io.StringIO())
                    else:
                        with self.assertRaisesRegex(RuntimeError,'EOF'):cli.execute(args,io.BytesIO(),io.StringIO())
                        self.assertFalse(serial.wire)
                self.assertTrue(serial.closed);self.assertFalse(serial.writes)

    def test_exit_codes_are_script_friendly(self):
        for error,expected in ((cli.VerifyMismatch('bad'),3),(RuntimeError('driver'),1),(cli.Cancelled('cancel'),4),(KeyboardInterrupt(),130)):
            with self.subTest(expected=expected),patch.object(cli,'execute',side_effect=error),redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(['-pm328pb','-PCOM22']),expected)
