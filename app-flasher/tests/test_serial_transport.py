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
    def driver(self,termination=False):
        stack=ExitStack();self.addCleanup(stack.close)
        self.calls={name:MagicMock(return_value=True) for name in ('ReadFile','WriteFile','ClearCommError','SetCommBreak','ClearCommBreak')}
        self.close=stack.enter_context(patch.object(T.H,'close'))
        self.create=stack.enter_context(patch.object(T.H,'create',return_value=7))
        stack.enter_context(patch.object(T.H,'api',side_effect=lambda library,name,*args:self.calls[name]))
        def dirty(handle,ptr):
            dcb=C.cast(ptr,C.POINTER(T.S.DCB)).contents
            for field in ('fNull','fErrorChar','fOutxCtsFlow','fOutxDsrFlow','fDsrSensitivity','fOutX','fInX','fParity'):
                setattr(dcb,field,1)
            dcb.fDtrControl=2;dcb.fRtsControl=2
            return True
        def capture(handle,ptr):
            dcb=C.cast(ptr,C.POINTER(T.S.DCB)).contents
            self.dcb={name:getattr(dcb,name) for name in ('BaudRate','ByteSize','Parity','StopBits','fBinary','fNull','fErrorChar','fOutxCtsFlow','fOutxDsrFlow','fDsrSensitivity','fOutX','fInX','fParity','fDtrControl','fRtsControl','fAbortOnError')}
            return True
        stack.enter_context(patch.object(T.S,'GetCommState',side_effect=dirty))
        stack.enter_context(patch.object(T.S,'SetCommState',side_effect=capture))
        stack.enter_context(patch.object(T.S,'SetCommTimeouts',return_value=True))
        return T.SerialTransport('COM17',115200,threading.Event(),termination)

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

    def test_cntr_termination_remains_opt_in(self):
        io=self.driver(True);self.assertEqual(self.dcb['fRtsControl'],1)
        self.assertEqual(self.dcb['fDtrControl'],0);io.close()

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
        ports=[SimpleNamespace(device='COM22',description='B'),SimpleNamespace(device='COM3',description='A'),SimpleNamespace(device='LPT1',description='printer')]
        with patch.object(T.list_ports,'comports',return_value=ports),patch.object(T.H,'create') as create:
            self.assertEqual(T.serial_ports(),[{'port':'COM3','description':'A'},{'port':'COM22','description':'B'}])
            create.assert_not_called()


class TransportRoutingTests(unittest.TestCase):
    def test_plain_com_preflight_never_uses_cntr_hid(self):
        with patch.object(workflow,'choose_adapter') as choose,patch.object(workflow,'cntr_state') as hid:
            adapter,state=workflow.prepare_transport('serial','COM22')
            self.assertEqual(adapter,{'transport':'serial','port':'COM22','uid':None});self.assertIsNone(state)
            choose.assert_not_called();hid.assert_not_called()
            for port in (None,'','COM0','COM3;anything','\\\\.\\COM3'):
                with self.assertRaises(ValueError):workflow.prepare_transport('serial',port)
            with self.assertRaises(ValueError):workflow.prepare_transport('serial','COM22','uid')
            with self.assertRaises(ValueError):workflow.prepare_transport('cntr440','COM22')

    def test_cntr_preflight_retains_version_mode_and_termination(self):
        with patch.object(workflow,'choose_adapter',return_value={'port':'COM8','uid':'fixture'}),patch.object(workflow,'cntr_state') as hid:
            hid.return_value={'mode':0,'status':{'version':39,'termination':True}}
            adapter,state=workflow.prepare_transport()
            self.assertEqual(adapter['transport'],'cntr440');self.assertTrue(state['status']['termination'])
            hid.return_value={'mode':1,'status':{'version':39}}
            with self.assertRaisesRegex(RuntimeError,'CAN'):workflow.prepare_transport()
            hid.return_value={'mode':0,'status':{'version':38}}
            with self.assertRaisesRegex(RuntimeError,'v39'):workflow.prepare_transport()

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
                with patch.object(workflow,'cntr_state') as hid,patch.object(workflow,'choose_adapter') as choose,patch.object(workflow,'HardwareLease'),patch.object(workflow,'ProfileInspector'),patch.object(workflow,'SerialTransport',return_value=io) as serial,patch.object(workflow,'discover',return_value=[]) as discover:
                    if cancelled:
                        with self.assertRaises(T.Cancelled):workflow.run('find',entry=entry,transport='serial',port='COM22')
                        discover.assert_not_called()
                    else:self.assertEqual(workflow.run('find',entry=entry,transport='serial',port='COM22'),[])
                    self.assertEqual(serial.call_args.args[0],'COM22');self.assertFalse(serial.call_args.args[3])
                    choose.assert_not_called();hid.assert_not_called();io.__exit__.assert_called_once()
                self.assertEqual(events[:4],[('break',True),('reset',None),('pause',.1),('break',False)])

    def test_persistent_serial_open_binds_transport_port_and_cleans_failed_break(self):
        for failed in (False,True):
            with self.subTest(failed=failed):
                connection=Connection(threading.Event(),lambda *args:None,lambda *args:None)
                io=MagicMock();io.__enter__.return_value=io
                if failed:io.set_break.side_effect=RuntimeError('SetCommBreak unsupported')
                with patch.object(maintenance,'HardwareLease'),patch.object(maintenance,'ProfileInspector'),patch.object(maintenance,'SerialTransport',return_value=io),patch.object(workflow,'cntr_state') as hid:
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
