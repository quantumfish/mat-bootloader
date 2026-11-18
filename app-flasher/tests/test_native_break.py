"""Native hold controller with callback fakes only; no COM or HID access."""
import threading
import time
import unittest
from unittest.mock import patch

from mat_flasher.native_break import NativePulseHold


class NativeBreakTests(unittest.TestCase):
    def test_stop_immediately_after_assertion_finishes_last_low_pulse(self):
        hold,events=self.controller();hold.start();hold.stop()
        last_on=next(event for event in reversed(events) if event[0])
        self.assertGreaterEqual(events[-1][2]-last_on[2],hold.MIN_LOW)
        self.assertTrue(hold.restored);self.assertIsNone(hold.error)

    def test_stop_racing_next_assertion_finishes_that_pulse_too(self):
        hold,events=self.controller()
        original=hold.assert_break
        def send():
            original()
            if sum(item[0] for item in events)==2:hold.stopping.set()
        hold.assert_break=send;hold.start();hold.thread.join(1);hold.stop()
        self.assertEqual(sum(item[0] for item in events),2)
        last_on=next(event for event in reversed(events) if event[0])
        self.assertGreaterEqual(events[-1][2]-last_on[2],hold.MIN_LOW)
        self.assertTrue(hold.restored);self.assertIsNone(hold.error)

    def controller(self,assert_break=None,clear_break=None,cancel_io=None,clock=time.monotonic):
        events=[]
        def record(value):events.append((value,threading.get_ident(),clock()))
        hold=NativePulseHold(assert_break or (lambda:record(True)),clear_break or (lambda:record(False)),
                             cancel_io or (lambda native_id:None),threading.Event(),clock)
        self.addCleanup(lambda:hold.stop(check=False))
        return hold,events

    def test_periodic_edges_are_off_thread_and_stop_joins_before_normal_io(self):
        hold,events=self.controller();hold.start();thread=hold.thread
        self.assertTrue(hold.held);self.assertFalse(hold.restored)
        end=time.monotonic()+.6
        while sum(item[0] for item in events)<3 and time.monotonic()<end:time.sleep(.005)
        self.assertGreaterEqual(sum(item[0] for item in events),3)
        hold.stop();self.assertFalse(thread.is_alive());self.assertIsNone(hold.thread)
        self.assertTrue(hold.restored);self.assertFalse(hold.held)
        self.assertFalse(events[-1][0])
        for before,after in zip(events,events[1:]):
            if after[0]:
                self.assertFalse(before[0]);self.assertGreaterEqual(after[2]-before[2],.004)
                self.assertNotEqual(after[1],threading.get_ident())
        before=len(events);time.sleep(.09);self.assertEqual(len(events),before)

    def test_stop_without_start_clears_break_and_cancel_cleans_running_worker(self):
        hold,events=self.controller();hold.stop()
        self.assertEqual([x[0] for x in events],[False]);self.assertTrue(hold.restored)
        hold.start();thread=hold.thread;hold.cancel.set();hold.stop()
        self.assertFalse(thread.is_alive());self.assertTrue(hold.restored)
        self.assertFalse(events[-1][0]);self.assertIsNone(hold.error)

    def test_cancellation_during_high_interval_never_asserts_after_cancel(self):
        hold,events=self.controller()
        hold.clear_break=lambda:(events.append(False),hold.cancel.set())
        hold.started=hold.clock();hold.held=True;hold.restored=False;hold.work()
        self.assertEqual(events,[False,False]);self.assertTrue(hold.restored)
        self.assertFalse(hold.held)

    def test_assert_failure_is_sticky_and_guard_rejects_restart(self):
        calls=[]
        def fail():calls.append(True);raise RuntimeError('SetCommBreak failed')
        hold,_=self.controller(assert_break=fail,clear_break=lambda:calls.append(False))
        with self.assertRaisesRegex(RuntimeError,'SetCommBreak failed'):hold.start()
        self.assertEqual(calls,[False,True,False]);self.assertTrue(hold.restored)
        self.assertIsNone(hold.thread)
        before=len(calls)
        for action in (hold.check,hold.start):
            with self.assertRaisesRegex(RuntimeError,'invalid'):action()
        self.assertEqual(len(calls),before)

    def test_clear_failure_never_reports_restored(self):
        assertions=[]
        def fail():raise RuntimeError('ClearCommBreak failed')
        hold,_=self.controller(assert_break=lambda:assertions.append(True),clear_break=fail)
        with self.assertRaisesRegex(RuntimeError,'ClearCommBreak failed'):hold.start()
        self.assertFalse(hold.restored);self.assertFalse(assertions)
        with self.assertRaises(RuntimeError):hold.stop()
        self.assertIsNone(hold.thread)

    def test_delayed_first_clear_prevents_a_late_assertion(self):
        now=[0.0];assertions=[]
        def delayed_clear():now[0]+=2
        hold,_=self.controller(assert_break=lambda:assertions.append(True),clear_break=delayed_clear,clock=lambda:now[0])
        with self.assertRaisesRegex(RuntimeError,'BREAK start'):hold.start()
        self.assertFalse(assertions);self.assertTrue(hold.restored)
        self.assertIsNone(hold.thread)

    def test_loop_budget_includes_high_wait_and_driver_duration(self):
        now=[0.0];assertions=[]
        def send():assertions.append(now[0]);now[0]+=.01 if len(assertions)==1 else .19
        def wait(duration):now[0]+=duration;return False
        hold,_=self.controller(assert_break=send,clear_break=lambda:None,clock=lambda:now[0])
        hold.started=now[0];hold.held=True;hold.restored=False
        with patch.object(hold.stopping,'wait',side_effect=wait):hold.work()
        self.assertEqual(len(assertions),2)
        with self.assertRaisesRegex(RuntimeError,'assertion interval'):hold.check()
        self.assertTrue(hold.restored)

    def test_scheduling_stall_is_detected_before_restart_or_normal_io_guard(self):
        hold,events=self.controller();hold.start()
        hold.clock=lambda:hold.last_sent+.501
        with self.assertRaisesRegex(RuntimeError,'200 ms'):hold.check()
        with self.assertRaises(RuntimeError):hold.stop()
        self.assertTrue(hold.restored);self.assertIsNone(hold.thread)
        before=len(events)
        with self.assertRaises(RuntimeError):hold.start()
        self.assertEqual(len(events),before)

    def test_late_final_clear_is_fatal_even_when_join_succeeds(self):
        offset=[0.0]
        hold,_=self.controller(clock=lambda:time.monotonic()+offset[0]);hold.start()
        clear=hold.clear_break
        def delayed_clear():
            clear()
            if hold.stopping.is_set():offset[0]+=2
        hold.clear_break=delayed_clear
        with self.assertRaisesRegex(RuntimeError,'BREAK release'):hold.stop()
        self.assertTrue(hold.restored);self.assertIsNone(hold.thread)

    def test_stop_without_worker_also_checks_clear_duration(self):
        now=[0.0]
        def clear():now[0]+=2
        hold,_=self.controller(clear_break=clear,clock=lambda:now[0])
        with self.assertRaisesRegex(RuntimeError,'BREAK release'):hold.stop()
        self.assertTrue(hold.restored)
        with self.assertRaisesRegex(RuntimeError,'invalid'):hold.start()

    def test_blocked_driver_is_cancelled_joined_and_cleared(self):
        blocked=threading.Event();unblock=threading.Event();calls=[];aborted=[]
        def send():
            calls.append(True)
            if calls.count(True)==2:blocked.set();unblock.wait(2)
        def cancel_io(native_id):aborted.append(native_id);unblock.set()
        hold,_=self.controller(assert_break=send,clear_break=lambda:calls.append(False),cancel_io=cancel_io)
        hold.JOIN_TIMEOUT=.03;hold.start();thread=hold.thread
        self.assertTrue(blocked.wait(1))
        with self.assertRaisesRegex(RuntimeError,'did not stop'):hold.stop()
        self.assertEqual(aborted,[thread.native_id]);self.assertFalse(thread.is_alive())
        self.assertIsNone(hold.thread);self.assertTrue(hold.restored);self.assertFalse(calls[-1])


if __name__=='__main__':unittest.main()
