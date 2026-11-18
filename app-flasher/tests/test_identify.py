"""Lost Discovery replies and wrong UI selections must not become fake IDs."""
from contextlib import nullcontext
from pathlib import Path
import threading
import unittest
from unittest.mock import patch
from test_baud_search import SearchIO
from mat_flasher.engine import discover,DiscoveryReplyError
from mat_flasher.identify import identify_node,matching_profiles,select_profile
from mat_flasher.maintenance import Connection
from mat_flasher import maintenance


class LostReplyIO(SearchIO):
    def __init__(self,losses):super().__init__();self.baud=4800;self.losses=dict(losses)
    def write(self,data):
        super().write(data)
        if len(data)==10:
            key=(int.from_bytes(data[5:8],'little'),int.from_bytes(data[:3],'little'))
            if self.losses.get(key,0)>0:
                self.losses[key]-=1;self.reply=b''


class IdentifyTests(unittest.TestCase):
    def test_single_missing_positive_answers_do_not_move_boundary(self):
        io=LostReplyIO({(0,0x1fffff):1,(0,0x27ffff):1})
        self.assertEqual(discover(io),[0x123456]);self.assertFalse(io.writes)
    def test_two_missing_answers_reject_fictitious_id_and_restart_walk(self):
        io=LostReplyIO({(0,0x1fffff):2})
        self.assertEqual(discover(io),[0x123456]);self.assertFalse(io.writes)
        self.assertTrue(all(len(p)==10 for p in io.wire))
    def test_persistent_inconsistency_is_bounded_and_does_not_select(self):
        io=LostReplyIO({(0,0x1fffff):20})
        with self.assertRaisesRegex(DiscoveryReplyError,'inconsistent'):discover(io)
        self.assertTrue(all(len(p)==10 for p in io.wire));self.assertTrue(io.held)
    def test_wrong_mcu_clock_lists_all_matches_and_reads_only_candidate_regions(self):
        io=SearchIO();io.baud=4800
        node,boot=identify_node(io,0x123456,4800,'atmega8l',7372800)
        self.assertFalse(node['selection_matches']);self.assertFalse(node['silicon_identified'])
        self.assertEqual({(p['selected_mcu'],p['cpu_hz']) for p in node['compatible_profiles']},
                         {('atmega328',1000000),('atmega328p',1000000),('atmega328pb',1000000)})
        self.assertEqual(boot,io.flash[0x7e00:]);self.assertFalse(io.writes);self.assertTrue(io.held)
        reads=[p for p in io.wire if len(p)==5 and p[0]==3 and (p[1]|p[2]<<8)<0x8000]
        self.assertEqual(sum(p[3] or 256 for p in reads),1024)
    def test_unknown_boot_is_listed_without_program_permission(self):
        io=SearchIO();io.baud=4800;io.flash[-1]^=1
        node,boot=identify_node(io,0x123456,4800,'atmega328p',1000000)
        self.assertIsNone(boot);self.assertFalse(node['compatible_profiles'])
        self.assertFalse(node['selection_matches']);self.assertFalse(io.writes)
    def test_correcting_selection_keeps_connection_and_rejects_wrong_program(self):
        io=SearchIO()
        conn=Connection(threading.Event(),lambda *a:None,lambda *a:None)
        with patch.object(maintenance,'HardwareLease',return_value=nullcontext()),patch.object(maintenance,'SerialTransport',return_value=nullcontext(io)):
            nodes=conn.execute('find',baud='auto',mcu='atmega8l',cpu_hz=7372800,port='COM12')
            self.assertFalse(nodes[0]['selection_matches'])
            wrong=conn.execute('select',identity=0x123456,baud='auto',mcu='atmega8l',cpu_hz=7372800,port='COM12')
            self.assertFalse(wrong['selection_matches']);self.assertTrue(io.held)
            with patch.object(maintenance,'load_image',return_value=b'fixture'):
                with self.assertRaisesRegex(ValueError,'do not match'):
                    conn.execute('program',identity=0x123456,image_path='unused',baud='auto',mcu='atmega8l',cpu_hz=7372800,port='COM12')
            selected=conn.execute('select',identity=0x123456,baud='auto',mcu='atmega328p',cpu_hz=1000000,port='COM12')
            self.assertTrue(selected['selection_matches']);self.assertEqual(conn.device.name,'atmega328p')
            self.assertEqual(conn.cpu_hz,1000000);self.assertTrue(conn.connected);self.assertFalse(io.writes)
            conn.release()
    def test_all_supported_families_have_honest_aliases(self):
        fixtures=Path(__file__).resolve().parents[1]/'build/clock-fixtures'
        for mcu,address,expected in (
            ('atmega8l',0x1f00,{'atmega8','atmega8l'}),
            ('atmega16',0x3f00,{'atmega16','atmega16l','atmega16a'}),
            ('atmega88',0x1f00,{'atmega88','atmega88p'}),
            ('atmega168',0x3f00,{'atmega168','atmega168p'})):
            boot=(fixtures/f'{mcu}_1000000_4800_1_1.bin').read_bytes()[address:]
            matches=matching_profiles(boot,address,4800,0x123456,'atmega8l',7372800)
            self.assertEqual({p['selected_mcu'] for p in matches},expected)
            self.assertTrue(all(p['cpu_hz']==1000000 and not p['silicon_identified'] for p in matches))
