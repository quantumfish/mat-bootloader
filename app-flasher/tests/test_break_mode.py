"""Explicit BREAK routing/preflight and session binding; never opens hardware."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
from pathlib import Path
import threading
import unittest
from unittest.mock import MagicMock, patch

import main as app_cli
from mat_flasher import avrdude_cli as console, maintenance, transport, workflow


class BreakModeTests(unittest.TestCase):
    def environment(self, module):
        stack = ExitStack()
        self.addCleanup(stack.close)
        serial = MagicMock()
        serial.__enter__.return_value = serial
        stack.enter_context(patch.object(module, 'HardwareLease'))
        stack.enter_context(patch.object(module, 'ProfileInspector'))
        constructor = stack.enter_context(patch.object(module, 'SerialTransport', return_value=serial))
        return stack, serial, constructor

    def test_invalid_mode_fails_before_enumeration_or_open(self):
        for route, mode in [('unknown','native'),('serial','automatic'),('serial',''),('serial',None)]:
            with self.subTest(transport=route, mode=mode), \
                 patch.object(workflow,'choose_adapter') as choose, patch.object(transport,'cntr_state') as hid, \
                 patch.object(workflow,'SerialTransport') as serial, patch.object(maintenance,'SerialTransport') as other:
                with self.assertRaises(ValueError):workflow.prepare_transport(route,'COM22' if route=='serial' else None,break_mode=mode)
                with self.assertRaises(ValueError):workflow.run('find',transport=route,break_mode=mode)
                connection=maintenance.Connection(threading.Event(),lambda *a:None,lambda *a:None)
                with self.assertRaises(ValueError):connection.open(115200,transport=route,break_mode=mode)
                with self.assertRaises(ValueError):connection.execute('find',transport=route,break_mode=mode)
                for operation in (choose,hid,serial,other):operation.assert_not_called()

    def test_workflow_default_and_explicit_mode_propagate_to_transport_and_journal(self):
        for mode in ('auto','native','slow-zero'):
            with self.subTest(mode=mode):
                stack,serial,constructor=self.environment(workflow)
                session=stack.enter_context(patch.object(workflow,'Session')).return_value
                session.flash.return_value=(Path('fake-job'),{'status':'programmed_and_verified'})
                stack.enter_context(patch.object(workflow,'load_image',return_value=b'fixture'))
                stack.enter_context(patch.object(workflow,'job_root',return_value=Path('fake-jobs')))
                options={} if mode=='auto' else {'break_mode':mode}
                result=workflow.run('program',identity=1,image_path=Path('fixture.hex'),transport='serial',port='COM22',**options)
                self.assertEqual(result['status'],'programmed_and_verified')
                self.assertEqual(constructor.call_args.kwargs,{'break_mode':mode})
                self.assertEqual(session.flash.call_args.kwargs['transport_metadata']['break_mode'],mode)
                serial.__exit__.assert_called_once()
                stack.close()

    def test_persistent_mode_cannot_change_before_release_or_touch_current_line(self):
        stack,serial,constructor=self.environment(maintenance)
        connection=maintenance.Connection(threading.Event(),lambda *a:None,lambda *a:None)
        connection.open(115200,transport='serial',port='COM22',break_mode='slow-zero')
        self.assertEqual(connection.break_mode,'slow-zero')
        self.assertEqual(connection.adapter['break_mode'],'slow-zero')
        self.assertEqual(constructor.call_args.kwargs,{'break_mode':'slow-zero'})
        serial.reset_mock()
        for action in (lambda:connection.open(115200,transport='serial',port='COM22'),
                       lambda:connection.execute('find',transport='serial',port='COM22')):
            with self.assertRaisesRegex(RuntimeError,'BREAK'):action()
            serial.set_break.assert_not_called()
        constructor.assert_called_once()
        connection.release()
        connection.open(115200,transport='serial',port='COM22')
        self.assertEqual(connection.break_mode,'auto')
        self.assertEqual(constructor.call_args.kwargs,{'break_mode':'auto'})
        connection.release()

    def test_persistent_program_journal_retains_mode(self):
        stack,serial,constructor=self.environment(maintenance)
        session=stack.enter_context(patch.object(maintenance,'Session')).return_value
        session.flash.return_value=(Path('fake-job'),{'status':'programmed_and_verified'})
        stack.enter_context(patch.object(maintenance,'load_image',return_value=b'fixture'))
        stack.enter_context(patch.object(maintenance,'job_root',return_value=Path('fake-jobs')))
        connection=maintenance.Connection(threading.Event(),lambda *a:None,lambda *a:None)
        connection.open(115200,transport='serial',port='COM22',break_mode='slow-zero')
        connection.nodes[1]={'profile':{'led_enabled':False}}
        connection.execute('program',identity=1,image_path='fixture.hex',transport='serial',port='COM22',break_mode='slow-zero')
        self.assertEqual(session.flash.call_args.kwargs['transport_metadata']['break_mode'],'slow-zero')
        constructor.assert_called_once()
        connection.release()

    def test_console_defaults_and_invalid_or_duplicate_modes_preflight(self):
        base=['-pm8l','-PCOM22']
        self.assertEqual(console.prepare(console.parser().parse_args(base)).break_mode,'auto')
        self.assertEqual(console.prepare(console.parser().parse_args(base+['-xbreak=slow-zero'])).break_mode,'slow-zero')
        legacy=console.prepare(console.parser().parse_args(['-pm8l','-Pcntr440','-xbreak=slow-zero']))
        self.assertEqual((legacy.break_mode,legacy.reset),('slow-zero','none'))
        for extra in (['-xbreak=automatic'],['-xbreak='],['-xbreak=native','-xbreak=slow-zero']):
            with self.subTest(extra=extra),patch.object(console,'prepare_transport') as prepare,redirect_stderr(io.StringIO()):
                self.assertEqual(console.main(base+extra),2)
                prepare.assert_not_called()

    def test_app_cli_default_explicit_invalid_duplicate_and_missing_port_preflight(self):
        base=['flasher','find','--port','COM22']
        for extra,mode in (([],'auto'),(['--break-mode','native'],'native'),(['--break-mode','slow-zero'],'slow-zero')):
            with patch('sys.argv',base+extra),patch.object(workflow,'run',return_value=[]) as run,redirect_stdout(io.StringIO()):
                self.assertEqual(app_cli.main(),0)
                self.assertEqual(run.call_args.kwargs['break_mode'],mode)
                self.assertEqual(run.call_args.kwargs['transport'],'serial')
        for command in (base+['--break-mode','automatic'],base+['--break-mode','native','--break-mode','slow-zero'],
                        ['flasher','find','--break-mode','slow-zero']):
            with self.subTest(command=command),patch('sys.argv',command),patch.object(workflow,'run') as run,redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as error:app_cli.main()
                self.assertEqual(error.exception.code,2)
                run.assert_not_called()

    def test_legacy_alias_is_only_com_enumeration_for_both_break_modes(self):
        for mode in ('native','slow-zero'):
            with self.subTest(mode=mode),patch.object(workflow,'cntr_devices',return_value=[{'port':'COM9','uid':'fixture'}]) as enumerate_ports, \
                 patch.object(transport,'cntr_state',side_effect=AssertionError('HID forbidden')) as hid:
                adapter,state=workflow.prepare_transport('cntr440',uid='fixture',break_mode=mode)
                self.assertEqual(adapter,{'port':'COM9','uid':'fixture','transport':'cntr440','break_mode':mode})
                self.assertIsNone(state)
                enumerate_ports.assert_called_once();hid.assert_not_called()

    def test_legacy_program_uses_only_com_and_never_requests_adapter_diagnostics(self):
        for module in (workflow,maintenance):
            with self.subTest(module=module.__name__):
                stack,serial,constructor=self.environment(module)
                stack.enter_context(patch.object(workflow,'cntr_devices',return_value=[{'port':'COM9','uid':'fixture'}]))
                hid=stack.enter_context(patch.object(transport,'cntr_state',side_effect=AssertionError('HID forbidden')))
                stack.enter_context(patch.object(module,'load_image',return_value=b'fixture'))
                stack.enter_context(patch.object(module,'job_root',return_value=Path('fake-jobs')))
                session=stack.enter_context(patch.object(module,'Session')).return_value
                session.flash.return_value=(Path('fake-job'),{'status':'programmed_and_verified'})
                options=dict(transport='cntr440',break_mode='slow-zero')
                if module is workflow:
                    workflow.run('program',identity=1,image_path='fixture.hex',**options)
                else:
                    connection=module.Connection(threading.Event(),lambda *a:None,lambda *a:None)
                    connection.open(115200,**options)
                    connection.nodes[1]={'profile':{'led_enabled':False}}
                    connection.execute('program',identity=1,image_path='fixture.hex',**options)
                    connection.release()
                self.assertEqual(len(constructor.call_args.args),3)
                self.assertEqual(constructor.call_args.kwargs,{'break_mode':'slow-zero'})
                hid.assert_not_called();serial.reset_dtr.assert_not_called()
                stack.close()

    def test_normal_help_names_com_without_adapter_specific_choices(self):
        self.assertNotIn('cntr440',console.parser().format_help().lower())
        output=io.StringIO()
        with patch('sys.argv',['flasher','--help']),redirect_stdout(output):
            with self.assertRaises(SystemExit) as error:app_cli.main()
        self.assertEqual(error.exception.code,0)
        self.assertIn('--port',output.getvalue())
        self.assertNotIn('cntr440',output.getvalue().lower())

    def test_slow_zero_app_prompt_allows_power_cycle(self):
        command=['flasher','find','--transport','serial','--port','COM22','--break-mode','slow-zero','--reset-prompt']
        def run(*args,**kwargs):
            kwargs['entry']()
            return []
        with patch('sys.argv',command),patch.object(workflow,'run',side_effect=run),patch('builtins.input',return_value='') as prompt,redirect_stdout(io.StringIO()):
            self.assertEqual(app_cli.main(),0)
            self.assertIn('RESET',prompt.call_args.args[0])
            self.assertIn('power',prompt.call_args.args[0].lower())


if __name__=='__main__':unittest.main()
