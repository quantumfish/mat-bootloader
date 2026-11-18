"""Rate probing, multi-node discovery and bounded boot-only verification."""
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from contextlib import nullcontext

from mat_flasher.baud_search import detect_baud
from mat_flasher.engine import Session,discover,presence
from mat_flasher.profile import ProfileInspector
from mat_flasher.protocol import BAUDS,baud_candidates,range_packet,info_packet
from mat_flasher.transport import BaudProbeNoise,Cancelled
from mat_flasher import maintenance,workflow
from test_modern import ModernIO


class SearchIO(ModernIO):
    def __init__(self,baud=4800,ids=(0x123456,)):
        path=Path(__file__).resolve().parents[1]/'build/clock-fixtures/atmega328p_1000000_4800_0_1.bin'
        super().__init__('atmega328p',path.read_bytes())
        self.baud=115200;self.target_baud=baud;self.ids=ids;self.changes=[];self.noise=None
    def set_probe_baud(self,baud):
        assert self.held
        self.baud=baud;self.changes.append(baud)
    def write(self,data):
        assert not self.held
        if len(data)==10:
            self.wire.append(data)
            lower=int.from_bytes(data[5:8],'little');upper=int.from_bytes(data[:3],'little')
            assert data==range_packet(lower,upper)
            self.reply=b'\1' if self.baud==self.target_baud and any(lower<x<=upper for x in self.ids) else b''
        else:
            assert self.baud==self.target_baud,'No SELECT or memory request on rejected rate'
            super().write(data)
    def read(self,count,timeout):
        if self.noise and self.baud!=self.target_baud:raise self.noise
        return super().read(count,timeout)


class BaudSearchTests(unittest.TestCase):
    def test_gui_connection_find_uses_boot_only_and_remembers_confirmed_rate(self):
        io=SearchIO()
        conn=maintenance.Connection(threading.Event(),lambda *a:None,lambda *a:None)
        with patch.object(maintenance,'HardwareLease',return_value=nullcontext()),patch.object(maintenance,'SerialTransport',return_value=nullcontext(io)):
            result=conn.execute('find',baud='auto',port='COM12',mcu='atmega328p',cpu_hz=1000000)
            self.assertEqual(result[0]['baud'],4800);self.assertEqual(conn.baud,4800)
            self.assertEqual(conn.baud_cache[('COM12','atmega328p',1000000)],4800)
            self.assertTrue(io.held);self.assertEqual(conn.boots[0x123456],bytes(io.flash[0x7e00:]))
            self.assertTrue(all(len(p)==10 or p[0]!=3 or (p[1]|p[2]<<8)>=0x7e00 for p in io.wire))
            self.assertFalse(io.writes);conn.release()

    def test_app_cli_find_uses_same_short_probe(self):
        io=SearchIO()
        with patch.object(workflow,'HardwareLease',return_value=nullcontext()),patch.object(workflow,'SerialTransport',return_value=nullcontext(io)):
            result=workflow.run('find',baud='auto',port='COM12',mcu='atmega328p',cpu_hz=1000000)
        self.assertEqual(result[0]['baud'],4800)
        self.assertTrue(all(len(p)==10 or p[0]!=3 or (p[1]|p[2]<<8)>=0x7e00 for p in io.wire))
        self.assertFalse(io.writes)

    def test_all_supported_rates_detected_without_memory_commands(self):
        for rate in BAUDS:
            io=SearchIO(rate)
            self.assertEqual(detect_baud(io,BAUDS),rate)
            self.assertTrue(io.held)
            self.assertTrue(all(len(packet)==10 for packet in io.wire))
            self.assertEqual(io.changes[-1],rate)
            self.assertEqual(io.wire[-2:],[range_packet(0,0xffffff)]*2)
            self.assertFalse(io.writes)

    def test_noise_rejected_but_cancel_unplug_and_driver_failure_stop(self):
        io=SearchIO();io.noise=BaudProbeNoise('framing error')
        self.assertEqual(detect_baud(io,(250000,4800)),4800)
        for error in (Cancelled('cancelled'),OSError('unplugged'),RuntimeError('driver stalled')):
            io=SearchIO();io.noise=error
            with self.assertRaises(type(error)):detect_baud(io,(250000,4800))
            self.assertEqual(io.changes,[250000]);self.assertFalse(io.writes)

    def test_no_response_leaves_break_held(self):
        io=SearchIO(ids=())
        self.assertIsNone(detect_baud(io,BAUDS));self.assertTrue(io.held)
        self.assertEqual(io.changes,list(BAUDS));self.assertFalse(io.writes)

    def test_multi_node_discovery_and_boot_only_probe(self):
        io=SearchIO(ids=(0x123456,0x765432))
        self.assertEqual(detect_baud(io,(115200,4800)),4800)
        self.assertEqual(discover(io),list(io.ids));self.assertTrue(io.held)
        io.wire.clear()
        session=Session(io,0x123456,4800,ProfileInspector('atmega328p',1000000),lambda:io.now,'atmega328p')
        info,boot=session.probe_boot()
        self.assertEqual(info['baud'],4800);self.assertEqual(info['discovery_read'],'boot_only')
        self.assertEqual(boot,io.flash[0x7e00:]);self.assertTrue(io.held)
        reads=[p for p in io.wire if p[0]==3 and p!=info_packet(io.target)]
        self.assertEqual(sum(p[3] or 256 for p in reads),512)
        self.assertTrue(all((p[1]|p[2]<<8)>=0x7e00 for p in reads))
        self.assertFalse(io.writes)

    def test_bad_boot_wrong_id_or_incomplete_boot_never_accepted(self):
        io=SearchIO();inspect=ProfileInspector('atmega328p',1000000);boot=bytes(io.flash[0x7e00:])
        for data,identity in ((boot[:-1],0x123456),(boot,0x123457),(boot[:-1]+b'X',0x123456)):
            with self.assertRaises(ValueError):inspect.boot(data,4800,identity)
        io.baud=4800;io.flash[-1]^=1
        with self.assertRaises(ValueError):Session(io,0x123456,4800,inspect,lambda:io.now,'atmega328p').probe_boot()
        self.assertTrue(io.held);self.assertFalse(io.writes)

    def test_cached_rate_first_and_clock_filters(self):
        self.assertEqual(baud_candidates('Auto','atmega328p',1000000),BAUDS)
        self.assertEqual(baud_candidates('auto','atmega328p',8000000,38400),(38400,250000,4800,9600,19200,57600,115200,230400,460800))
        self.assertEqual(baud_candidates(9600,'atmega328p',8000000),(9600,))
        with self.assertRaises(ValueError):baud_candidates(115200,'atmega328p',8000000)

    def test_presence_includes_both_directions_at_4800(self):
        io=SearchIO();io.baud=4800
        with patch.object(io,'read',wraps=io.read) as read:
            self.assertTrue(presence(io))
            self.assertGreaterEqual(read.call_args.args[1],11*10/4800+.050)

