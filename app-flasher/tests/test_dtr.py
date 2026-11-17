"""Arduino DTR entry sequencing; all COM/HID calls are replaced by fakes."""
from contextlib import ExitStack
import threading
import tkinter as tk
import unittest
from unittest.mock import MagicMock, patch

from mat_flasher import transport as T, workflow, maintenance
from mat_flasher.gui import App, ENTRY_ACTIVE, ENTRY_MANUAL, ENTRY_DTR
import test_serial_transport as serial_tests


class DTRDriverTests(unittest.TestCase):
    driver=serial_tests.SerialDriverTests.driver

    def test_reset_requires_successful_current_break_and_open_handle(self):
        io=self.driver()
        with patch.object(T.S,'EscapeCommFunction') as escape:
            with self.assertRaisesRegex(RuntimeError,'BREAK'):io.reset_dtr()
            io.set_break(True);io.set_break(False)
            with self.assertRaisesRegex(RuntimeError,'BREAK'):io.reset_dtr()
            io.close()
            with self.assertRaisesRegex(RuntimeError,'BREAK'):io.reset_dtr()
            escape.assert_not_called()

    def test_failed_break_request_invalidates_prior_confirmation(self):
        for enabled in (False,True):
            with self.subTest(enabled=enabled):
                io=self.driver();io.set_break(True)
                self.calls['SetCommBreak' if enabled else 'ClearCommBreak'].return_value=False
                with self.assertRaises(RuntimeError):io.set_break(enabled)
                self.assertIsNone(io.break_held)
                with patch.object(T.S,'EscapeCommFunction') as escape:
                    with self.assertRaisesRegex(RuntimeError,'BREAK'):io.reset_dtr()
                    escape.assert_not_called()
                io.close(suppress_errors=True)

    def test_reset_order_bounded_wait_and_asserted_dtr_until_close(self):
        io=self.driver();events=[]
        def escape(handle,command):
            self.assertEqual(handle,7);self.assertTrue(io.break_held)
            events.append(command);return True
        with patch.object(T.S,'EscapeCommFunction',side_effect=escape),patch.object(io,'pause',side_effect=lambda delay:events.append(delay)):
            io.set_break(True);io.reset_dtr()
            self.assertEqual(events,[T.S.CLRDTR,.050,T.S.SETDTR])
            self.assertTrue(io.dtr_asserted);self.assertTrue(io.break_held)
            io.set_break(False);io.set_break(True)
            self.assertTrue(io.dtr_asserted)
            io.close()
            self.assertEqual(events,[T.S.CLRDTR,.050,T.S.SETDTR])
        self.assertIsNone(io.handle);self.assertIsNone(io.break_held)

    def test_dtr_driver_failure_has_no_retry_and_closes_with_primary_error(self):
        for failed in (T.S.CLRDTR,T.S.SETDTR):
            with self.subTest(failed=failed):
                io=self.driver();io.set_break(True)
                with patch.object(T.S,'EscapeCommFunction',side_effect=lambda handle,command:command!=failed) as escape,patch.object(io,'pause'):
                    with self.assertRaisesRegex(RuntimeError,'CLRDTR' if failed==T.S.CLRDTR else 'SETDTR'):
                        with io:io.reset_dtr()
                self.assertEqual([c.args[1] for c in escape.call_args_list],
                                 [T.S.CLRDTR] if failed==T.S.CLRDTR else [T.S.CLRDTR,T.S.SETDTR])
                self.assertIsNone(io.handle);self.close.assert_called_once_with(7)

    def test_cancellation_before_dtr_during_wait_and_after_assertion(self):
        for phase in ('before','wait','asserted'):
            with self.subTest(phase=phase):
                io=self.driver();io.set_break(True)
                if phase=='before':io.cancel.set()
                def escape(handle,command):
                    if phase=='asserted' and command==T.S.SETDTR:io.cancel.set()
                    return True
                def wait(delay):
                    self.assertEqual(delay,.050)
                    if phase=='wait':io.cancel.set()
                    return io.cancel.is_set()
                with patch.object(T.S,'EscapeCommFunction',side_effect=escape) as calls,patch.object(io.cancel,'wait',side_effect=wait):
                    with self.assertRaises(T.Cancelled):
                        with io:io.reset_dtr()
                self.assertEqual(calls.call_count,{'before':0,'wait':1,'asserted':2}[phase])
                self.assertIsNone(io.handle)


class DTREntryTests(unittest.TestCase):
    def connection(self):
        return maintenance.Connection(threading.Event(),lambda *args:None,lambda *args:None)

    def fake(self,module):
        stack=ExitStack();self.addCleanup(stack.close)
        io=MagicMock();io.__enter__.return_value=io
        stack.enter_context(patch.object(module,'HardwareLease'))
        stack.enter_context(patch.object(module,'ProfileInspector'))
        stack.enter_context(patch.object(module,'SerialTransport',return_value=io))
        events=[]
        io.set_break.side_effect=lambda value:events.append(('break',value))
        io.reset_dtr.side_effect=lambda:events.append(('dtr',None))
        io.pause.side_effect=lambda delay:events.append(('pause',delay))
        return io,events

    def test_invalid_combinations_fail_before_adapter_or_existing_port_access(self):
        cases=[dict(transport='serial',reset_dtr=True,entry=lambda:None),
               dict(transport='serial',reset_dtr=1),dict(transport='serial',reset_dtr='yes')]
        for args in cases:
            with self.subTest(args=args),patch.object(workflow,'prepare_transport') as prepare,patch.object(maintenance,'prepare_transport') as other:
                with self.assertRaises(ValueError):workflow.run('find',**args)
                conn=self.connection()
                with self.assertRaises(ValueError):conn.open(115200,**args)
                conn.io=MagicMock();conn.hold=MagicMock()
                with self.assertRaises(ValueError):conn.execute('find',**args)
                conn.hold.assert_not_called();prepare.assert_not_called();other.assert_not_called()

    def test_cli_reset_under_break_then_startup_before_discovery(self):
        io,events=self.fake(workflow)
        def discover(*args,**kwargs):
            self.assertEqual(events,[('break',True),('dtr',None),('pause',.100),('break',False),('pause',.005)])
            return []
        with patch.object(workflow,'discover',side_effect=discover) as found,patch.object(T,'cntr_state') as hid:
            self.assertEqual(workflow.run('find',transport='serial',port='COM22',reset_dtr=True),[])
            found.assert_called_once();hid.assert_not_called()
        io.__exit__.assert_called_once();io.write.assert_not_called()

    def test_persistent_reset_holds_break_and_never_repeats_on_existing_connection(self):
        io,events=self.fake(maintenance);conn=self.connection()
        conn.open(115200,transport='serial',port='COM22',reset_dtr=True)
        self.assertEqual(events,[('break',True),('dtr',None),('pause',.100)])
        self.assertTrue(conn.connected)
        conn.open(115200,transport='serial',port='COM22',reset_dtr=True)
        io.reset_dtr.assert_called_once()
        conn.release();io.__exit__.assert_called_once()

    def test_failed_break_dtr_or_cancelled_settle_never_reaches_discovery(self):
        for module in (workflow,maintenance):
            for phase in ('break','dtr','settle'):
                with self.subTest(module=module.__name__,phase=phase):
                    io,events=self.fake(module)
                    if phase=='break':io.set_break.side_effect=RuntimeError('BREAK refused')
                    elif phase=='dtr':io.reset_dtr.side_effect=RuntimeError('DTR refused')
                    else:io.pause.side_effect=T.Cancelled('cancel at startup')
                    with patch.object(module,'discover') as discover:
                        if module is workflow:
                            with self.assertRaisesRegex(RuntimeError,'refused|cancel at startup'):
                                workflow.run('find',transport='serial',port='COM22',reset_dtr=True)
                        else:
                            conn=self.connection()
                            with self.assertRaisesRegex(RuntimeError,'refused|cancel at startup'):
                                conn.execute('find',transport='serial',port='COM22',reset_dtr=True)
                            self.assertFalse(conn.connected)
                        discover.assert_not_called();io.write.assert_not_called()
                    io.__exit__.assert_called_once()
                    if phase=='break':io.reset_dtr.assert_not_called()


class DTRGUIChoices(unittest.TestCase):
    def test_arduino_entry_is_explicit_and_submits_no_manual_callback(self):
        root=tk.Tk();root.withdraw()
        try:
            with patch('mat_flasher.gui.serial_ports',return_value=[{'port':'COM22','description':'Arduino Nano'}]):
                app=App(root)
            self.assertEqual(app.entry.get(),ENTRY_MANUAL)
            self.assertEqual(tuple(app.entry_choice.cget('values')),(ENTRY_ACTIVE,ENTRY_MANUAL,ENTRY_DTR))
            app.entry.set(ENTRY_DTR)
            with patch('mat_flasher.gui.Service') as service:
                app.start('find')
                args=service.return_value.submit.call_args.kwargs
                self.assertTrue(args['reset_dtr']);self.assertIsNone(args['entry'])
                self.assertEqual((args['transport'],args['port']),('serial','COM22'))
                self.assertEqual(args['break_mode'],'auto')
            app.busy=False;app.entry.set(ENTRY_MANUAL)
            with patch('mat_flasher.gui.Service'):
                app.start('find')
                args=service.return_value.submit.call_args.kwargs
                self.assertFalse(args['reset_dtr']);self.assertIsNotNone(args['entry'])
        finally:root.destroy()
