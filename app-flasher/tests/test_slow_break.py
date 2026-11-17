"""Actual hold threads with an in-memory Win32 driver; no real COM calls."""
from contextlib import ExitStack
import ctypes as C
from ctypes import wintypes as W
import threading
import time
import unittest
from unittest.mock import patch

from mat_flasher import transport as T


class Driver:
    def __init__(self,test,*,mode='slow-zero'):
        self.events=[];self.zero_count=0;self.fail_zero=None;self.block_zero=None
        self.blocked=threading.Event();self.unblock=threading.Event();self.fail_restore=False
        self.dcb=T.S.DCB();self.dcb.DCBlength=C.sizeof(T.S.DCB)
        self.stack=ExitStack();test.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(T.H,'create',return_value=7))
        self.stack.enter_context(patch.object(T.H,'close',side_effect=lambda handle:self.events.append(('close',handle))))
        self.stack.enter_context(patch.object(T.H,'api',side_effect=self.api))
        self.stack.enter_context(patch.object(T.S,'GetCommState',side_effect=self.get_state))
        self.stack.enter_context(patch.object(T.S,'SetCommState',side_effect=self.set_state))
        self.stack.enter_context(patch.object(T.S,'SetCommTimeouts',return_value=True))
        self.stack.enter_context(patch.object(T.S,'PurgeComm',side_effect=lambda *args:self.events.append(('purge',)) or True))
        self.stack.enter_context(patch.object(T.S,'EscapeCommFunction',side_effect=lambda handle,command:self.events.append(('dtr',command)) or True))
        self.io=T.SerialTransport('COM14',115200,threading.Event(),break_mode=mode)
        test.addCleanup(lambda:self.io.close(suppress_errors=True))

    def api(self,library,name,*signature):
        return {'ReadFile':self.read,'WriteFile':self.write,'ClearCommError':self.status,
                'SetCommBreak':lambda handle:self.events.append(('native',True)) or True,
                'ClearCommBreak':lambda handle:self.events.append(('native',False)) or True,
                'FlushFileBuffers':lambda handle:self.events.append(('flush',)) or True,
                'OpenThread':lambda *args:8,'CancelSynchronousIo':self.abort}[name]
    def get_state(self,handle,pointer):
        C.memmove(pointer,C.byref(self.dcb),C.sizeof(self.dcb));return True
    def set_state(self,handle,pointer):
        state=C.cast(pointer,C.POINTER(T.S.DCB)).contents
        self.events.append(('baud',state.BaudRate,state.fDtrControl,time.monotonic()))
        if self.fail_restore and state.BaudRate==115200:return False
        C.memmove(C.byref(self.dcb),pointer,C.sizeof(self.dcb));return True
    def status(self,handle,error,stat):
        C.cast(error,C.POINTER(W.DWORD)).contents.value=0
        self.events.append(('status',))
        return True
    def write(self,handle,buffer,count,written,overlapped):
        data=C.string_at(buffer,count)
        self.events.append(('write',data,self.dcb.BaudRate,threading.get_ident(),time.monotonic()))
        if data==b'\0\0' and self.dcb.BaudRate==600:
            self.zero_count+=1
            if self.block_zero==self.zero_count:
                self.blocked.set();self.unblock.wait(2)
            if self.fail_zero==self.zero_count:return False
        C.cast(written,C.POINTER(W.DWORD)).contents.value=count
        return True
    def read(self,handle,buffer,count,received,overlapped):
        self.events.append(('read',self.dcb.BaudRate))
        C.memmove(buffer,b'X',1);C.cast(received,C.POINTER(W.DWORD)).contents.value=1
        return True
    def abort(self,thread):
        self.events.append(('abort',thread));self.unblock.set();return True


class SlowBreakDriverTests(unittest.TestCase):
    def test_partial_pair_is_not_retried_and_invalidates_session(self):
        driver=Driver(self);io=driver.io
        def partial(handle,buffer,count,written,overlapped):
            driver.events.append(('partial',C.string_at(buffer,count)))
            C.cast(written,C.POINTER(W.DWORD)).contents.value=1
            return True
        io.writefile=partial
        with self.assertRaisesRegex(RuntimeError,'Неполная передача'):io.set_break(True)
        self.assertEqual([e for e in driver.events if e[0]=='partial'],[('partial',b'\0\0')])
        self.assertEqual(driver.dcb.BaudRate,115200)
        with self.assertRaises(RuntimeError):io.write(b'SELECT')

    def test_reset_noise_is_retained_but_overrun_is_fatal(self):
        driver=Driver(self);io=driver.io
        errors=[0x18,2]
        def status(handle,error,stat):
            C.cast(error,C.POINTER(W.DWORD)).contents.value=errors.pop(0)
            return True
        io.clear=status
        io._slow_status()
        self.assertEqual(io.break_metadata()['slow_zero_rx_errors'],[0x18])
        with self.assertRaisesRegex(RuntimeError,'0x00000002'):io._slow_status()
        self.assertEqual(io.break_metadata()['slow_zero_rx_errors'],[0x18,2])

    def test_unresponsive_worker_handle_is_quarantined_until_process_restart(self):
        driver=Driver(self);io=driver.io
        worker=threading.Thread(target=lambda:driver.unblock.wait(2))
        worker.start();io._slow.thread=worker;io._slow.JOIN_TIMEOUT=.001
        io._slow.cancel_io=lambda native_id:None
        try:
            with self.assertRaisesRegex(RuntimeError,'изолирован'):io.close()
            self.assertEqual(io.handle,7)
            self.assertNotIn(('close',7),driver.events)
            with self.assertRaisesRegex(RuntimeError,'перезапустите'):T.HardwareLease().__enter__()
        finally:
            driver.unblock.set();worker.join(2)
            T._quarantined.clear()
            io.close(suppress_errors=True)

    def test_interframe_budget_includes_wait_and_driver_duration(self):
        now=[0.0];sent=[];bauds=[]
        def send():
            sent.append(now[0]);now[0]+=.01 if len(sent)==1 else .201
        def wait(duration):now[0]+=duration;return False
        hold=T.SlowZeroHold(115200,bauds.append,send,lambda:None,lambda native_id:None,
                            threading.Event(),clock=lambda:now[0])
        hold.held=True;hold.started=now[0]
        with patch('mat_flasher.slow_break.time.sleep',side_effect=wait):hold.work()
        self.assertEqual(len(sent),2)
        with self.assertRaisesRegex(RuntimeError,'Передача нуля'):hold.check()
        self.assertEqual(bauds,[600,115200]);self.assertTrue(hold.restored)

    def test_delayed_start_never_reports_held_or_sends_late_zero(self):
        driver=Driver(self);io=driver.io;offset=[0.0]
        io._slow.clock=lambda:time.monotonic()+offset[0]
        set_baud=io._slow.set_baud
        def delayed(baud):
            set_baud(baud)
            if baud==600:offset[0]+=2
        io._slow.set_baud=delayed
        with self.assertRaisesRegex(RuntimeError,'Начало BREAK'):io.set_break(True)
        self.assertEqual(driver.zero_count,0)
        self.assertIsNone(io._slow.thread);self.assertTrue(io._slow.restored)
        self.assertEqual(driver.dcb.BaudRate,115200)
        with self.assertRaises(RuntimeError):io.write(b'SELECT')

    def test_cleanup_oversleep_invalidates_release_after_restoring_baud(self):
        driver=Driver(self);io=driver.io;offset=[0.0]
        io._slow.clock=lambda:time.monotonic()+offset[0]
        io.set_break(True)
        def oversleep(duration):offset[0]+=2
        with patch('mat_flasher.slow_break.time.sleep',side_effect=oversleep):
            with self.assertRaisesRegex(RuntimeError,'Снятие BREAK'):io.set_break(False)
        self.assertIsNone(io._slow.thread);self.assertTrue(io._slow.restored)
        self.assertEqual(driver.dcb.BaudRate,115200)
        with self.assertRaises(RuntimeError):io.write(b'SELECT')

    def test_hold_is_periodic_off_thread_and_release_joins_before_select(self):
        driver=Driver(self);io=driver.io
        io.set_break(True);thread=io._slow.thread
        self.assertTrue(io.break_held);self.assertEqual(io.baud,115200)
        end=time.monotonic()+.5
        while driver.zero_count<3 and time.monotonic()<end:time.sleep(.005)
        self.assertGreaterEqual(driver.zero_count,3)
        for operation in (lambda:io.write(b'SELECT'),lambda:io.read(1),io.purge,io.check_clean):
            with self.assertRaisesRegex(RuntimeError,'READ/WRITE'):operation()
        io.set_break(False)
        self.assertFalse(thread.is_alive());self.assertIsNone(io._slow.thread)
        self.assertTrue(io._slow.restored);self.assertEqual(driver.dcb.BaudRate,115200)
        zeros=[item for item in driver.events if item[0]=='write']
        self.assertTrue(all(item[1:3]==(b'\0\0',600) and item[3]!=threading.get_ident() for item in zeros))
        self.assertTrue(all(b[4]-a[4]>=20/600 for a,b in zip(zeros,zeros[1:])))
        self.assertGreaterEqual(sum(item[0]=='flush' for item in driver.events),len(zeros))
        self.assertGreaterEqual(time.monotonic()-zeros[-1][4],.075)
        before=driver.zero_count;io.write(b'SELECT');self.assertEqual(io.read(1),b'X')
        time.sleep(.09);self.assertEqual(driver.zero_count,before)
        io.close();self.assertFalse(any(item[0]=='native' for item in driver.events))
        self.assertEqual([item[2] for item in driver.events if item[:2]==('write',b'SELECT')],[115200])

    def test_close_and_cancel_restore_speed_without_native_break_calls(self):
        for cancel in (False,True):
            with self.subTest(cancel=cancel):
                driver=Driver(self);io=driver.io;io.set_break(True);thread=io._slow.thread
                if cancel:
                    io.cancel.set()
                    with self.assertRaises(T.Cancelled):io.check_cancel()
                io.close()
                self.assertFalse(thread.is_alive());self.assertIsNone(io.handle)
                self.assertEqual(driver.dcb.BaudRate,115200)
                self.assertFalse(any(event[0]=='native' for event in driver.events))

    def test_background_error_invalidates_all_api_and_never_retries_packet(self):
        driver=Driver(self);io=driver.io;driver.fail_zero=3
        io.set_break(True)
        end=time.monotonic()+1
        while io._slow.error is None and time.monotonic()<end:time.sleep(.005)
        self.assertIsNotNone(io._slow.error)
        for operation in (lambda:io.write(b'WRITE'),lambda:io.read(1),io.purge,io.check_clean,
                          io.check_cancel,lambda:io.pause(0),lambda:io.set_break(True),io.reset_dtr):
            with self.assertRaisesRegex(RuntimeError,'недействительно'):operation()
        with self.assertRaises(RuntimeError):io.set_break(False)
        with self.assertRaises(RuntimeError):io.close()
        self.assertEqual(driver.zero_count,3);self.assertIsNone(io.handle)
        self.assertEqual(driver.dcb.BaudRate,115200)
        self.assertFalse(any(event[:2]==('write',b'WRITE') for event in driver.events))

    def test_scheduling_gap_latches_error_before_any_normal_io(self):
        driver=Driver(self);io=driver.io;io.set_break(True)
        io._slow.clock=lambda:io._slow.last_sent+.501
        with self.assertRaisesRegex(RuntimeError,'200 мс'):io.write(b'WRITE')
        with self.assertRaises(RuntimeError):io.set_break(False)
        self.assertEqual(driver.dcb.BaudRate,115200)
        self.assertFalse(any(event[:2]==('write',b'WRITE') for event in driver.events))

    def test_restoring_baud_preserves_confirmed_dtr_assertion(self):
        driver=Driver(self);io=driver.io;io.set_break(True);io.reset_dtr()
        self.assertTrue(io.dtr_asserted)
        # Driver DCB is stale: EscapeCommFunction did not update fDtrControl.
        self.assertEqual(driver.dcb.fDtrControl,0)
        io.set_break(False)
        self.assertEqual(driver.dcb.fDtrControl,1)
        self.assertEqual(driver.dcb.BaudRate,115200)
        self.assertEqual([item[1] for item in driver.events if item[0]=='dtr'],[T.S.CLRDTR,T.S.SETDTR])

    def test_baud_restore_failure_is_terminal_but_handle_is_closed(self):
        driver=Driver(self);io=driver.io;io.set_break(True);driver.fail_restore=True
        with self.assertRaises(RuntimeError):io.set_break(False)
        self.assertFalse(io._slow.restored)
        with self.assertRaises(RuntimeError):io.write(b'WRITE')
        with self.assertRaises(RuntimeError):io.close()
        self.assertIsNone(io.handle);self.assertIsNone(io._slow.thread)

    def test_stuck_write_is_cancelled_joined_then_baud_restored(self):
        driver=Driver(self);io=driver.io;driver.block_zero=2
        io._slow.JOIN_TIMEOUT=.120
        io.set_break(True);self.assertTrue(driver.blocked.wait(1))
        thread=io._slow.thread
        with self.assertRaises(RuntimeError):io.close()
        self.assertFalse(thread.is_alive());self.assertIsNone(io.handle)
        self.assertEqual(driver.dcb.BaudRate,115200)
        self.assertIn(('abort',8),driver.events)

    def test_mode_validation_precedes_open_and_native_default_is_unchanged(self):
        with patch.object(T.H,'create') as create:
            with self.assertRaises(ValueError):T.SerialTransport('COM14',115200,threading.Event(),break_mode='automatic')
            create.assert_not_called()
        driver=Driver(self,mode='native');io=driver.io
        io.set_break(True);io.set_break(False);io.close()
        self.assertEqual(driver.zero_count,0)
        self.assertEqual([event for event in driver.events if event[0]=='native'],
                         [('native',True),('native',False),('native',False)])
