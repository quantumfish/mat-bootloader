"""Behavioral BREAK qualification, parser state and WRITE gates; no hardware."""
from contextlib import ExitStack
from copy import deepcopy
import io as streams
import json
import math
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from mat_flasher import avrdude_cli as console,maintenance,workflow
from mat_flasher.engine import Session,ProtocolError
from mat_flasher.profile import ProfileInspector
from mat_flasher.protocol import token,write_packet
from test_modern import ModernIO,application,fixture


class AutoIO(ModernIO):
    def __init__(self,native=True,*,baud=115200,fault=None):
        before=((Path(__file__).resolve().parents[1]/'build/clock-fixtures/atmega328p_1000000_4800_1_1.bin').read_bytes()
                if baud==4800 else fixture('atmega328','noled_pb1' if baud==9600 else 'pd5'))
        super().__init__('atmega328',before)
        self.requested_break_mode='auto';self.break_mode='slow-zero'
        self.break_qualification=None;self.native=native;self.baud=baud;self.fault=fault
        self.state='id';self.partial=b'';self.events=[];self.closed=False
        self.native_pulses=0;self.oracle=False;self.guard=False;self.confirmed=0
        self.oracle_purges=0;self.deadline_injected=False;self.held=False
    def break_metadata(self):
        return dict(break_mode_requested='auto',break_mode=self.break_mode if self.break_qualification else None,
                    break_mode_effective=self.break_mode,break_qualification=deepcopy(self.break_qualification))
    def configure_break_mode(self,mode):
        assert self.break_qualification is None
        self.set_break(False)
        self.check_clean();self.events.append(('mode',mode))
        self.break_mode=mode
        if mode=='native':self.oracle=True
        if self.fault=='configure':raise RuntimeError('configure failed')
    def confirm_break_mode(self,evidence):
        assert self.break_qualification is None and self.held
        self.break_qualification=deepcopy(evidence);self.confirmed+=1
    def set_break(self,enabled):
        self.events.append(('break',self.break_mode,enabled))
        if self.break_mode=='native' and enabled:
            self.native_pulses+=1
            if self.fault=='native-api':raise RuntimeError('SetCommBreak failed')
        if self.break_mode=='slow-zero' and self.held and not enabled:self.now+=.080
        self.held=enabled
        works=(self.native if self.break_mode=='native' else not (self.fault=='slow-ignored' and self.guard))
        if enabled and works:self.state='id';self.partial=b''
    def purge(self):
        if self.oracle and self.break_qualification is None:self.oracle_purges+=1
        super().purge()
    def check_clean(self):
        self.check_cancel()
        if self.reply or self.extra:raise RuntimeError('extra input')
    def pause(self,delay):
        if self.fault=='stall' and self.oracle and not self.deadline_injected:
            self.now+=2;self.deadline_injected=True
        self.now+=delay
    def drain_output(self,timeout=.05):
        self.events.append(('drain',))
        if self.fault=='drain':raise TimeoutError('drain failed')
        if self.fault=='cancel':self.cancelled=True
    def write(self,data,timeout=.4):
        assert not self.held
        self.events.append(('wire',data));self.now+=len(data)*10/self.baud
        if data==b'\x00' and self.oracle:
            self.guard=True
            if self.state=='selected':self.state='park'
            elif self.state=='id':self.partial+=data
            return
        if self.state=='park':self.reply=b'';return
        if self.state=='id':
            data=self.partial+data;self.partial=b''
            if len(data)<4:self.partial=data;self.reply=b'';return
            if data[:4]!=token(0x123456):self.state='park';self.reply=b'';return
            self.state='selected';data=data[4:]
            if not data:return
        if self.oracle and data==b'\x30\x20' and not self.guard and self.fault=='sync-partial':
            self.reply=b'\x20';return
        if self.oracle and data==b'\x30\x20' and not self.guard and self.fault in ('lost-ack','late-ack'):
            self.reply=b''
            if self.fault=='late-ack':self.extra=True
            return
        if self.oracle and self.guard and data[:1]==b'\x03' and self.fault=='boot-mismatch':
            self.flash[-1]^=1;self.fault=None
        if data[:1]==b'\x02':
            assert self.break_qualification is not None,'WRITE before qualification'
        super().write(data)
    def read(self,count,timeout):
        self.now+=len(self.reply)*10/self.baud if self.reply else timeout
        reply=self.reply;self.reply=b'';return bytes(reply)
    def __enter__(self):return self
    def __exit__(self,*args):self.set_break(False);self.closed=True


class WindowsLatencyIO(AutoIO):
    """Wire time plus bounded USB/Windows delays observed on the CP210x bench."""
    tick=.015625
    def pause(self,delay):
        super().pause(math.ceil(delay/self.tick)*self.tick)
    def set_break(self,enabled):
        super().set_break(enabled)
        if self.break_mode=='native':self.now+=self.tick if enabled else self.tick/2
    def read(self,count,timeout):
        started=self.now
        reply=super().read(count,timeout)
        self.now=started+math.ceil((self.now-started+.002)/self.tick)*self.tick
        return reply


class AutoBreakTests(unittest.TestCase):
    def session(self,io):
        return Session(io,0x123456,io.baud,ProfileInspector(io.target,1000000 if io.baud==4800 else 7372800),lambda:io.now,io.target)

    def test_windows_latency_and_low_baud_qualify_without_memory_writes(self):
        for baud in (4800,9600,115200):
            for native in (True,False):
                with self.subTest(baud=baud,native=native):
                    io=WindowsLatencyIO(native,baud=baud);before=bytes(io.flash)
                    info,_=self.session(io).probe()
                    self.assertEqual(info['break']['break_mode'],'native' if native else 'slow-zero')
                    self.assertLess(io.break_qualification['proof_elapsed_ms'],500)
                    self.assertEqual(bytes(io.flash),before);self.assertFalse(io.writes)
                    self.assertTrue(io.held);self.assertEqual(io.confirmed,1)

    def test_lost_ack_with_windows_latency_never_qualifies_ignored_native(self):
        io=WindowsLatencyIO(False,baud=4800,fault='lost-ack')
        with self.assertRaisesRegex(ProtocolError,'повторный SELECT'):self.session(io).probe()
        self.assertEqual(io.state,'park');self.assertFalse(io.writes)
        self.assertIsNone(io.break_qualification)

    def test_qualification_stall_still_blocks_write_at_500_ms(self):
        io=WindowsLatencyIO(True,baud=4800);set_break=io.set_break
        def stalled_break(enabled):
            set_break(enabled)
            if enabled and io.break_mode=='native' and io.native_pulses==2:io.now+=.501
        io.set_break=stalled_break
        with self.assertRaisesRegex(ProtocolError,'500 мс'):self.session(io).probe()
        self.assertIsNone(io.break_qualification);self.assertFalse(io.writes)

    def test_qualification_final_clean_does_not_hide_stale_select_ack(self):
        io=WindowsLatencyIO(True,baud=4800);clean=io.check_clean
        def delayed_clean():
            clean()
            if io.oracle and io.guard and io.state=='selected' and not io.deadline_injected:
                io.now+=.201;io.deadline_injected=True
        io.check_clean=delayed_clean
        with self.assertRaisesRegex(ProtocolError,'200 мс'):self.session(io).probe()
        self.assertIsNone(io.break_qualification);self.assertFalse(io.writes)

    def test_native_and_ignored_native_are_qualified_by_positive_reselect_and_boot(self):
        for native in (True,False):
            with self.subTest(native=native):
                io=AutoIO(native);session=self.session(io);before=bytes(io.flash)
                info,_=session.probe()
                self.assertEqual(io.break_mode,'native' if native else 'slow-zero')
                self.assertEqual(io.confirmed,1);self.assertTrue(io.held)
                self.assertEqual(io.oracle_purges,0);self.assertTrue(io.guard)
                self.assertEqual(info['break']['break_mode'],io.break_mode)
                self.assertLess(io.break_qualification['proof_elapsed_ms'],200)
                self.assertEqual(bytes(io.flash),before);self.assertFalse(io.writes)
                session.probe();self.assertEqual(io.confirmed,1)

    def test_lost_negative_ack_does_not_falsely_qualify_ignored_native(self):
        io=AutoIO(False,fault='lost-ack');before=bytes(io.flash)
        with self.assertRaisesRegex(ProtocolError,'повторный SELECT'):self.session(io).probe()
        self.assertEqual(io.state,'park');self.assertTrue(io.guard)
        self.assertIsNone(io.break_qualification);self.assertFalse(io.writes)
        self.assertEqual(bytes(io.flash),before)

    def test_candidate_failure_before_first_write_is_retained_as_unresolved(self):
        for fault,native in [('native-api',True),('configure',True),('sync-partial',False),
                             ('late-ack',False),('stall',True),('drain',True),('cancel',True),
                             ('slow-ignored',False),('boot-mismatch',True)]:
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as folder:
                io=AutoIO(native,fault=fault);session=self.session(io)
                with self.assertRaises((RuntimeError,TimeoutError)):
                    session.flash(application(io.target),folder)
                result=json.loads(next(Path(folder).glob('*/result.json')).read_text(encoding='utf-8'))
                self.assertFalse(result['write_may_have_occurred']);self.assertEqual(result['writes_attempted'],0)
                self.assertEqual(result['transport']['break_mode_requested'],'auto')
                self.assertIsNone(result['transport']['break_mode']);self.assertIsNone(io.break_qualification)
                self.assertFalse(io.writes);self.assertTrue(session.poisoned)

    def test_low_baud_full_boot_read_uses_chunk_deadlines_not_oracle_deadline(self):
        io=AutoIO(True,baud=9600);info,_=self.session(io).probe()
        self.assertEqual(info['break']['break_mode'],'native')
        self.assertLess(io.break_qualification['proof_elapsed_ms'],200)
        self.assertGreater(io.now,30);self.assertFalse(io.writes)

    def test_slow_progress_callback_precedes_fresh_selected_baseline(self):
        io=AutoIO(True)
        def progress(stage,*args):
            if stage=='Автоматическая проверка BREAK':
                self.assertTrue(io.held);io.now+=2
        self.session(io).probe(progress)
        self.assertEqual(io.break_mode,'native');self.assertEqual(io.confirmed,1)

    def test_scheduling_lapse_after_baseline_ack_is_not_hidden_by_new_deadline(self):
        io=AutoIO(True);session=self.session(io);read_boot=session.read_boot
        def delayed_read():
            result=read_boot();io.now+=2;return result
        session.read_boot=delayed_read
        with self.assertRaisesRegex(ProtocolError,'200 мс'):session.probe()
        self.assertFalse(io.oracle);self.assertIsNone(io.break_qualification)
        self.assertFalse(io.writes)

    def test_final_clean_delay_does_not_refresh_received_ack_time(self):
        for delay in (.250,2):
            with self.subTest(delay=delay):
                io=AutoIO(True);session=self.session(io);clean=io.check_clean
                calls=0
                def delayed_clean():
                    nonlocal calls
                    calls+=1;clean()
                    if calls==2:io.now+=delay
                session.select();before=io.now
                io.check_clean=delayed_clean
                if delay>1:
                    with self.assertRaisesRegex(ProtocolError,'500 мс'):session.exchange(b'\x30\x20',2)
                else:
                    session.exchange(b'\x30\x20',2)
                    self.assertLess(session.last-before,.010)
                    with self.assertRaisesRegex(ProtocolError,'200 мс'):session.exchange(b'\x30\x20',2)
                self.assertFalse(io.writes)

    def test_write_guard_rejects_unqualified_auto_even_with_selected_node(self):
        io=AutoIO(True);session=self.session(io);session.select()
        with self.assertRaisesRegex(ProtocolError,'ещё не подтверждён'):
            session.exchange(write_packet(0,b'X'*io.target.page_size,io.target),2,writing=True)
        self.assertFalse(io.writes);self.assertEqual(session.write_attempts,0)

    def test_direct_flash_records_requested_and_resolved_before_writing(self):
        for native in (True,False):
            with self.subTest(native=native),tempfile.TemporaryDirectory() as folder:
                io=AutoIO(native);job,result=self.session(io).flash(application(io.target),folder,keep_boot=True)
                request=json.loads((job/'request.json').read_text(encoding='utf-8'))
                preflight=json.loads((job/'preflight.json').read_text(encoding='utf-8'))
                self.assertIsNone(request['transport']['break_mode'])
                self.assertEqual(request['transport']['break_mode_effective'],'slow-zero')
                for report in (preflight,result):
                    self.assertEqual(report['transport']['break_mode_requested'],'auto')
                    self.assertEqual(report['transport']['break_mode'],'native' if native else 'slow-zero')
                    self.assertTrue(report['transport']['break_qualification']['guard_zero_sent'])
                self.assertTrue(io.writes);self.assertEqual(io.confirmed,1)

    def test_connection_closes_failed_unqualified_candidate_and_keeps_requested_mode(self):
        for native,fault in ((True,None),(False,'lost-ack')):
            with self.subTest(fault=fault),ExitStack() as stack:
                io=AutoIO(native,fault=fault)
                stack.enter_context(patch.object(maintenance,'HardwareLease'))
                stack.enter_context(patch.object(maintenance,'SerialTransport',return_value=io))
                stack.enter_context(patch.object(maintenance,'discover',return_value=[0x123456]))
                # Use the fake wire clock for all Session deadlines.
                stack.enter_context(patch.object(maintenance,'Session',side_effect=lambda *a,**kw:Session(*a,clock=lambda:io.now,**kw)))
                conn=maintenance.Connection(threading.Event(),lambda *a:None,lambda *a:None)
                if fault:
                    with self.assertRaises(ProtocolError):conn.execute('find',mcu='atmega328',port='COM22')
                    self.assertFalse(conn.connected);self.assertTrue(io.closed)
                else:
                    conn.execute('find',mcu='atmega328',port='COM22')
                    self.assertEqual(conn.break_mode,'auto');self.assertEqual(io.break_mode,'native')
                    conn.open(115200,mcu='atmega328',port='COM22')
                    with self.assertRaisesRegex(RuntimeError,'BREAK'):conn.open(115200,mcu='atmega328',port='COM22',break_mode='native')
                    conn.release()

    def test_failed_provisional_hold_and_open_callback_clear_connection_state(self):
        for mode in ('initial-log','initial-notify','later-hold'):
            with self.subTest(mode=mode),ExitStack() as stack:
                io=AutoIO(True)
                stack.enter_context(patch.object(maintenance,'HardwareLease'))
                stack.enter_context(patch.object(maintenance,'SerialTransport',return_value=io))
                def callback(*args):raise RuntimeError('callback failed')
                conn=maintenance.Connection(threading.Event(),lambda *a:None,
                    callback if mode=='initial-log' else lambda *a:None,
                    callback if mode=='initial-notify' else lambda *a:None)
                if mode=='later-hold':
                    conn.open(115200,mcu='atmega328',port='COM22')
                    original=io.set_break
                    def fail_hold(enabled):
                        if enabled:raise RuntimeError('hold failed')
                        return original(enabled)
                    io.set_break=fail_hold
                    with self.assertRaisesRegex(RuntimeError,'hold failed'):
                        conn.execute('find',mcu='atmega328',port='COM22')
                else:
                    with self.assertRaisesRegex(RuntimeError,'callback failed'):
                        conn.open(115200,mcu='atmega328',port='COM22')
                self.assertFalse(conn.connected);self.assertIsNone(conn.stack)
                self.assertTrue(io.closed);self.assertEqual(conn.nodes,{})
                conn.notify=lambda *args:None
                conn.release()

    def test_console_default_auto_qualifies_before_direct_write_and_no_write_mode(self):
        for native in (True,False):
            for no_write in (False,True):
                with self.subTest(native=native,no_write=no_write),tempfile.TemporaryDirectory() as folder,ExitStack() as stack:
                    io=AutoIO(native);image=Path(folder)/'app.bin';image.write_bytes(application(io.target))
                    argv=['-pm328','-PCOM22','-xid=123456',f'-Uflash:w:{image}:r']+(['-n'] if no_write else [])
                    args=console.prepare(console.parser().parse_args(argv))
                    self.assertEqual(args.break_mode,'auto');self.assertEqual(args.reset,'none')
                    stack.enter_context(patch.object(console,'HardwareLease'))
                    constructor=stack.enter_context(patch.object(console,'SerialTransport',return_value=io))
                    stack.enter_context(patch.object(console,'job_root',return_value=Path(folder)/'jobs'))
                    stack.enter_context(patch.object(console,'Session',side_effect=lambda *a,**kw:Session(*a,clock=lambda:io.now,**kw)))
                    stdout,stderr=streams.BytesIO(),streams.StringIO()
                    self.assertEqual(console.execute(args,stdout,stderr),0)
                    self.assertEqual(constructor.call_args.kwargs,{'break_mode':'auto'})
                    self.assertEqual(io.confirmed,1);self.assertTrue(io.closed)
                    self.assertEqual(bool(io.writes),not no_write)
                    self.assertIn('BREAK определён автоматически',stderr.getvalue())
                    if no_write:self.assertFalse((Path(folder)/'jobs').exists())


if __name__=='__main__':unittest.main()
