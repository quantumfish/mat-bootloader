"""Ordinary COM and CNTR440 routing, with every OS/port operation replaced."""
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock,patch

from mat_flasher import transport as T,workflow,maintenance
from mat_flasher.maintenance import Connection


class SerialDriverTests(unittest.TestCase):
    def test_transient_slow_queue_is_drained_without_resubmitting_bytes(self):
        io=self.driver()
        with patch.object(io,'_slow_status',side_effect=[SimpleNamespace(cbOutQue=2),SimpleNamespace(cbOutQue=0)]),patch.object(T.time,'sleep') as sleep:
            io._wait_slow_output();sleep.assert_called_once_with(.001)
        self.calls['WriteFile'].assert_not_called();io.close()
    def test_stuck_slow_queue_is_bounded_and_never_adds_more_bytes(self):
        io=self.driver()
        with patch.object(io,'_slow_status',return_value=SimpleNamespace(cbOutQue=2)),patch.object(T.time,'monotonic',side_effect=[0,.151]):
            with self.assertRaisesRegex(TimeoutError,'did not drain'):io._wait_slow_output()
        self.calls['WriteFile'].assert_not_called();io.close()
    def test_live_slow_hold_changes_only_restore_rate_without_stopping_worker(self):
        io=self.driver(break_mode='auto');controller=io._slow_controller
        controller.thread=MagicMock();controller.held=True;io.break_held=True
        with patch.object(io,'set_break') as hold,patch.object(io,'_change_baud') as change:
            io.set_probe_baud(4800)
            hold.assert_not_called();change.assert_not_called()
        self.assertEqual(controller.baud,4800);self.assertEqual(io.baud,4800)
        controller.thread=None;controller.held=False;io.close()

    def test_probe_baud_preserves_port_lines_and_slow_restore_rate(self):
        io=self.driver(inherited_rts=1,break_mode='auto')
        events=[]
        def hold(value):io.break_held=value;events.append(('break',value))
        io.break_held=True
        with patch.object(io,'set_break',side_effect=hold),patch.object(io,'_change_baud',wraps=io._change_baud) as change:
            io.set_probe_baud(4800)
            self.assertEqual(events,[('break',False),('break',True)])
            change.assert_called_once_with(4800)
        self.assertEqual(io.baud,4800);self.assertEqual(io._slow_controller.baud,4800)
        self.assertEqual(self.dcb['fDtrControl'],0);self.assertEqual(self.dcb['fRtsControl'],1)
        self.create.assert_called_once();self.close.assert_not_called()
        io.confirm_break_mode({'boot':'matched'})
        with self.assertRaisesRegex(RuntimeError,'confirmed session'):io.set_probe_baud(9600)
        io.close()

    def test_probe_baud_driver_and_worker_faults_never_restart_or_retry(self):
        for mode in ('stop','restore','driver','delay'):
            io=self.driver(break_mode='auto');io.break_held=True
            with patch.object(io,'set_break') as hold,patch.object(io,'_change_baud') as change:
                if mode=='stop':hold.side_effect=RuntimeError('stop failed')
                if mode=='restore':io._slow.restored=False
                if mode=='driver':change.side_effect=OSError('driver failed')
                with patch.object(T.time,'monotonic',side_effect=[0,.201]):
                    with self.assertRaises((RuntimeError,OSError,TimeoutError)):io.set_probe_baud(4800)
                self.assertEqual(hold.call_args_list, [unittest.mock.call(False)])
                with self.assertRaises(RuntimeError):io.write(b'\x30\x20')
            self.calls['WriteFile'].assert_not_called();io.close(suppress_errors=True)

    def test_probe_baud_requires_break_and_cancel_prevents_change(self):
        io=self.driver();io.break_held=False
        with self.assertRaisesRegex(RuntimeError,'held BREAK'):io.set_probe_baud(4800)
        io.cancel.set()
        with patch.object(io,'_change_baud') as change:
            with self.assertRaises(T.Cancelled):io.set_probe_baud(4800)
            change.assert_not_called()
        io.close()

    def driver(self,termination=None,*,inherited_rts=2,break_mode='native'):
        stack=ExitStack();self.addCleanup(stack.close)
        self.calls={name:MagicMock(return_value=True) for name in ('ReadFile','WriteFile','ClearCommError','SetCommBreak','ClearCommBreak')}
        self.close=stack.enter_context(patch.object(T.H,'close'))
        self.create=stack.enter_context(patch.object(T.H,'create',return_value=7))
        stack.enter_context(patch.object(T.H,'api',side_effect=lambda library,name,*args:self.calls[name]))
        def dirty(handle,ptr):
            dcb=C.cast(ptr,C.POINTER(T.S.DCB)).contents
            for field in ('fNull','fErrorChar','fOutxCtsFlow','fOutxDsrFlow','fDsrSensitivity','fOutX','fInX','fParity'):
                setattr(dcb,field,1)
            dcb.fDtrControl=2;dcb.fRtsControl=inherited_rts
            return True
        def capture(handle,ptr):
            dcb=C.cast(ptr,C.POINTER(T.S.DCB)).contents
            self.dcb={name:getattr(dcb,name) for name in ('BaudRate','ByteSize','Parity','StopBits','fBinary','fNull','fErrorChar','fOutxCtsFlow','fOutxDsrFlow','fDsrSensitivity','fOutX','fInX','fParity','fDtrControl','fRtsControl','fAbortOnError')}
            return True
        stack.enter_context(patch.object(T.S,'GetCommState',side_effect=dirty))
        stack.enter_context(patch.object(T.S,'SetCommState',side_effect=capture))
        stack.enter_context(patch.object(T.S,'SetCommTimeouts',return_value=True))
        return T.SerialTransport('COM17',115200,threading.Event(),termination,break_mode=break_mode)

    def test_auto_starts_unresolved_and_changes_without_reopening_or_reset(self):
        io=self.driver(inherited_rts=1,break_mode='auto')
        self.assertEqual(io.break_metadata(),dict(break_mode_requested='auto',break_mode=None,
            break_mode_effective='slow-zero',break_qualification=None,slow_zero_baud=600,slow_zero_burst_bytes=2,
        physical_drain_measured=False,slow_zero_rx_hex="",slow_zero_rx_errors=[]))
        controller=io._slow
        io.configure_break_mode('native')
        self.assertIsNone(io._slow);self.assertFalse(io.break_held)
        self.assertIs(io._holder,io._native_controller)
        with patch.object(io._native_controller,'check',side_effect=RuntimeError('native hold interrupted')):
            with self.assertRaisesRegex(RuntimeError,'native hold interrupted'):io.write(b'\x30\x20')
        self.calls['WriteFile'].assert_not_called()
        io.configure_break_mode('slow-zero')
        self.assertIs(io._slow,controller)
        self.assertEqual(io.requested_break_mode,'auto')
        self.assertEqual(io.baud,115200);self.assertFalse(io.dtr_asserted)
        self.assertEqual(self.dcb['fRtsControl'],1)
        self.create.assert_called_once();self.close.assert_not_called()
        with self.assertRaises(AttributeError):io.requested_break_mode='native'
        evidence={'outcome':'native-ignored','proof':{'same_boot':True}}
        io.confirm_break_mode(evidence);evidence['proof']['same_boot']=False
        self.assertTrue(io.break_qualification['proof']['same_boot'])
        metadata=io.break_metadata();metadata['break_qualification']['proof']['same_boot']=False
        self.assertEqual(io.break_metadata()['break_mode'],'slow-zero')
        self.assertTrue(io.break_qualification['proof']['same_boot'])
        with self.assertRaises(RuntimeError):io.configure_break_mode('native')
        with self.assertRaises(RuntimeError):io.confirm_break_mode({'again':True})
        io.close()

    def test_auto_never_changes_mode_after_failed_cleanup(self):
        io=self.driver(break_mode='auto');io.configure_break_mode('native')
        self.calls['ClearCommBreak'].return_value=False
        with self.assertRaisesRegex(RuntimeError,'ClearCommBreak'):io.configure_break_mode('slow-zero')
        self.assertEqual(io.break_mode,'native');self.assertIsNone(io.break_qualification)
        with self.assertRaisesRegex(RuntimeError,'соединение недействительно'):io.write(b'\x30\x20')
        self.calls['WriteFile'].assert_not_called()
        with self.assertRaisesRegex(RuntimeError,'соединение недействительно'):io.set_break(True)
        self.calls['SetCommBreak'].assert_not_called()
        with self.assertRaises(RuntimeError):io.confirm_break_mode({'invalid':True})
        io.close(suppress_errors=True)

    def test_auto_requires_worker_restored_and_clean_input_before_switch(self):
        for fault in ('stop','baud','input'):
            with self.subTest(fault=fault):
                io=self.driver(break_mode='auto')
                with patch.object(io._slow,'stop') as stop,patch.object(io,'check_clean') as clean:
                    if fault=='stop':stop.side_effect=RuntimeError('worker timeout')
                    if fault=='baud':io._slow.restored=False
                    if fault=='input':clean.side_effect=RuntimeError('late input')
                    with self.assertRaises(RuntimeError):io.configure_break_mode('native')
                    self.assertEqual(io.break_mode,'slow-zero')
                    with self.assertRaises(RuntimeError):io.write(b'\x30\x20')
                self.calls['WriteFile'].assert_not_called();io.close(suppress_errors=True)

    def test_explicit_mode_is_reported_without_claiming_a_probe(self):
        io=self.driver()
        self.assertEqual(io.break_metadata(),dict(break_mode_requested='native',break_mode='native',
            break_mode_effective='native',break_qualification=None,slow_zero_baud=600,slow_zero_burst_bytes=2,
        physical_drain_measured=False,slow_zero_rx_hex="",slow_zero_rx_errors=[]))
        with self.assertRaises(RuntimeError):io.configure_break_mode('slow-zero')
        io.close()

    def test_output_drain_checks_deadline_even_when_driver_finally_reports_empty(self):
        io=self.driver()
        with patch.object(io,'_status',return_value=SimpleNamespace(cbOutQue=0)),patch.object(T.time,'monotonic',side_effect=[0,.2]):
            with self.assertRaises(TimeoutError):io.drain_output(.05)
        with patch.object(io,'_status',side_effect=[SimpleNamespace(cbOutQue=1),SimpleNamespace(cbOutQue=0)]),patch.object(io,'pause') as pause:
            io.drain_output(.05);pause.assert_called_once_with(.001)
        io.close()

    def test_binary_dcb_clears_inherited_filtering_and_modem_handshake(self):
        io=self.driver()
        self.assertEqual(self.dcb,dict(BaudRate=115200,ByteSize=8,Parity=0,StopBits=0,fBinary=1,
            fNull=0,fErrorChar=0,fOutxCtsFlow=0,fOutxDsrFlow=0,fDsrSensitivity=0,fOutX=0,fInX=0,
            fParity=0,fDtrControl=0,fRtsControl=0,fAbortOnError=1))
        self.create.assert_called_once_with('\\\\.\\COM17',0xC0000000,0,None,3,0,None)
        io.set_break(True);io.set_break(False);io.close()
        self.calls['SetCommBreak'].assert_called_once_with(7)
        self.assertEqual(self.calls['ClearCommBreak'].call_count,2)
        self.close.assert_called_once_with(7);self.assertIsNone(io.handle)

    def test_explicit_rts_override_remains_available(self):
        io=self.driver(True);self.assertEqual(self.dcb['fRtsControl'],1)
        self.assertEqual(self.dcb['fDtrControl'],0);io.close()

    def test_static_rts_is_preserved_across_open_and_baud_changes(self):
        for inherited in (0,1,2,3):
            with self.subTest(inherited=inherited):
                io=self.driver(inherited_rts=inherited)
                expected=inherited if inherited in (0,1) else 0
                self.assertEqual(self.dcb['fRtsControl'],expected)
                for baud in (300,115200):
                    io._change_baud(baud)
                    self.assertEqual(self.dcb['BaudRate'],baud)
                    self.assertEqual(self.dcb['fRtsControl'],expected)
                io.close()

    def test_unsupported_break_is_reported_and_handle_closes(self):
        io=self.driver();self.calls['SetCommBreak'].return_value=False
        with self.assertRaisesRegex(RuntimeError,'SetCommBreak'):
            with io:io.set_break(True)
        self.close.assert_called_once_with(7);self.assertIsNone(io.handle)

    def test_clear_break_failure_reports_but_does_not_mask_primary_error(self):
        io=self.driver();self.calls['ClearCommBreak'].return_value=False
        with self.assertRaisesRegex(ValueError,'primary'):
            with io:raise ValueError('primary')
        self.close.assert_called_once_with(7);self.assertIsNone(io.handle)
        io=self.driver();self.calls['ClearCommBreak'].return_value=False
        with self.assertRaisesRegex(RuntimeError,'снять BREAK'):io.close()
        self.close.assert_called_once_with(7);self.assertIsNone(io.handle)

    def test_timeout_returns_partial_frame_and_cancel_interrupts_following_read(self):
        io=self.driver();parts=[b'\x20',b'']
        def read(handle,buffer,count,received,overlapped):
            part=parts.pop(0);C.memmove(buffer,part,len(part));C.cast(received,C.POINTER(W.DWORD)).contents.value=len(part)
            return True
        io.readfile=read
        with patch.object(T.time,'monotonic',side_effect=[0,.1,.6]),patch.object(T.time,'sleep'):
            self.assertEqual(io.read(3,.5),b'\x20')
        def cancel_read(handle,buffer,count,received,overlapped):
            C.cast(received,C.POINTER(W.DWORD)).contents.value=0;io.cancel.set();return True
        io.readfile=cancel_read
        with self.assertRaises(T.Cancelled):io.read(3)
        io.close()

    def test_port_listing_never_opens_or_probes_ports(self):
        ports=[SimpleNamespace(device='COM22',description='B',vid=0x403,pid=0x6001),SimpleNamespace(device='COM3',description='A'),SimpleNamespace(device='LPT1',description='printer')]
        with patch.object(T.list_ports,'comports',return_value=ports),patch.object(T.H,'create') as create:
            self.assertEqual(T.serial_ports(),[{'port':'COM3','description':'A','usb':False},{'port':'COM22','description':'B','usb':True}])
            create.assert_not_called()


class TransportRoutingTests(unittest.TestCase):
    def test_plain_com_preflight_never_uses_cntr_hid(self):
        with patch.object(workflow,'choose_adapter') as choose,patch.object(T,'cntr_state') as hid:
            adapter,state=workflow.prepare_transport(port='COM22')
            self.assertEqual(adapter,{'transport':'serial','port':'COM22','uid':None,'break_mode':'auto'});self.assertIsNone(state)
            choose.assert_not_called();hid.assert_not_called()
            for port in (None,'','COM0','COM3;anything','\\\\.\\COM3'):
                with self.assertRaises(ValueError):workflow.prepare_transport('serial',port)
            with self.assertRaises(ValueError):workflow.prepare_transport('serial','COM22','uid')
            with self.assertRaises(ValueError):workflow.prepare_transport('cntr440','COM22')

    def test_legacy_com_alias_has_no_version_mode_or_hid_dependency(self):
        with patch.object(workflow,'choose_adapter',return_value={'port':'COM8','uid':'fixture'}) as choose,patch.object(T,'cntr_state',side_effect=OSError('HID unavailable')) as hid:
            adapter,state=workflow.prepare_transport('cntr440',break_mode='slow-zero')
            self.assertEqual(adapter['port'],'COM8');self.assertEqual(adapter['break_mode'],'slow-zero')
            self.assertIsNone(state);choose.assert_called_once_with(None);hid.assert_not_called()

    def test_cli_serial_entry_holds_break_through_reset_and_closes_on_cancel(self):
        for cancelled in (False,True):
            with self.subTest(cancelled=cancelled):
                events=[];io=MagicMock();io.__enter__.return_value=io
                io.set_break.side_effect=lambda enabled:events.append(('break',enabled))
                def entry():self.assertEqual(events,[('break',True)]);events.append(('reset',None))
                def pause(delay):
                    events.append(('pause',delay))
                    if cancelled:raise T.Cancelled('cancel')
                io.pause.side_effect=pause
                with patch.object(T,'cntr_state') as hid,patch.object(workflow,'choose_adapter') as choose,patch.object(workflow,'HardwareLease'),patch.object(workflow,'ProfileInspector'),patch.object(workflow,'SerialTransport',return_value=io) as serial,patch.object(workflow,'discover',return_value=[]) as discover:
                    if cancelled:
                        with self.assertRaises(T.Cancelled):workflow.run('find',entry=entry,transport='serial',port='COM22')
                        discover.assert_not_called()
                    else:self.assertEqual(workflow.run('find',entry=entry,transport='serial',port='COM22'),[])
                    self.assertEqual(serial.call_args.args[0],'COM22');self.assertEqual(len(serial.call_args.args),3)
                    choose.assert_not_called();hid.assert_not_called();io.__exit__.assert_called_once()
                self.assertEqual(events[:4],[('break',True),('reset',None),('pause',.1),('break',False)])

    def test_persistent_serial_open_binds_transport_port_and_cleans_failed_break(self):
        for failed in (False,True):
            with self.subTest(failed=failed):
                connection=Connection(threading.Event(),lambda *args:None,lambda *args:None)
                io=MagicMock();io.__enter__.return_value=io
                if failed:io.set_break.side_effect=RuntimeError('SetCommBreak unsupported')
                with patch.object(maintenance,'HardwareLease'),patch.object(maintenance,'ProfileInspector'),patch.object(maintenance,'SerialTransport',return_value=io),patch.object(T,'cntr_state') as hid:
                    if failed:
                        with self.assertRaisesRegex(RuntimeError,'SetCommBreak'):connection.open(115200,transport='serial',port='COM22')
                        self.assertFalse(connection.connected);io.__exit__.assert_called_once()
                        io.write.assert_not_called()
                    else:
                        connection.open(115200,transport='serial',port='COM22')
                        self.assertTrue(connection.connected);io.set_break.assert_called_once_with(True)
                        for transport,port,baud in (('cntr440',None,115200),('serial','COM23',115200),('serial','COM22',9600)):
                            with self.assertRaises(RuntimeError):connection.open(baud,transport=transport,port=port)
                        connection.release();self.assertFalse(connection.connected);io.__exit__.assert_called_once()
                    hid.assert_not_called()

    def test_reset_cancellation_is_not_masked_by_break_cleanup_failure(self):
        io=MagicMock();io.__enter__.return_value=io
        def control(enabled):
            if not enabled:raise RuntimeError('cleanup ClearCommBreak')
        def entry():raise T.Cancelled('primary reset cancellation')
        io.set_break.side_effect=control;log=MagicMock()
        with patch.object(workflow,'HardwareLease'),patch.object(workflow,'ProfileInspector'),patch.object(workflow,'SerialTransport',return_value=io),patch.object(workflow,'discover') as discover:
            with self.assertRaisesRegex(T.Cancelled,'primary reset cancellation'):
                workflow.run('find',entry=entry,log=log,transport='serial',port='COM22')
            discover.assert_not_called();io.write.assert_not_called();io.__exit__.assert_called_once()
        self.assertIn('cleanup ClearCommBreak',log.call_args.args[0])
