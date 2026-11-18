"""Batch planning, ordering and first-failure/cancel boundaries; no hardware."""
import json,threading,unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
from mat_flasher.batch import matching_targets,BatchError,BatchCancelled
from mat_flasher.fleet import Connections
from mat_flasher.transport import Cancelled


def node(identity='123456',hz=1000000,mcu='atmega328p'):
    return dict(id=identity,baud=4800,compatible_profiles=[dict(selected_mcu=mcu,cpu_hz=hz)])


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.folder=Path(self.temp.name)
        self.image=self.folder/'app.bin';self.image.write_bytes(b'original application')
        self.calls=[];self.payloads=[];self.inject=lambda op,port:None
        self.owner=Connections(threading.Event(),lambda *a:None,lambda *a:None)
        for port,board in [('COM12',node()),('COM14',node()),('COM20',node(hz=8000000))]:
            c=SimpleNamespace(connected=True,nodes={int(board['id'],16):board})
            c.hold=lambda:None
            def release(c=c):c.connected=False
            c.release=release
            def execute(op,c=c,port=port,**kwargs):
                self.calls.append((op,port));self.inject(op,port)
                if op=='select':return {'selection_matches':True}
                self.payloads.append(Path(kwargs['image_path']).read_bytes())
                return {'status':'programmed_and_verified' if op=='program' else 'verified'}
            c.execute=execute;self.owner.connections[port]=c
        for name,value in [('mat_flasher.workflow.job_root',lambda:self.folder/'jobs'),
                           ('mat_flasher.batch.load_image',lambda path,mcu:Path(path).read_bytes())]:
            p=patch(name,side_effect=value);p.start();self.addCleanup(p.stop)
        nodes=[{**n,'port':port} for port,c in self.owner.connections.items() for n in c.nodes.values()]
        self.args=dict(mcu='atmega328p',cpu_hz=1000000,image_path=self.image,
                       targets=matching_targets(nodes,'atmega328p',1000000))

    def report(self):return json.loads(next((self.folder/'jobs').glob('batch-*/report.json')).read_text())

    def test_filters_wrong_clock_unknown_mcu_and_keeps_same_id_on_two_ports(self):
        nodes=[{**node(),'port':'COM12'},{**node(),'port':'COM2'},
               {**node(hz=8000000),'port':'COM3'}, {**node(mcu='atmega8l'),'port':'COM4'},
               {'port':'COM5','id':'123456','baud':4800,'compatible_profiles':[]}]
        result=matching_targets(nodes,'atmega328p',1000000)
        self.assertEqual([t['port'] for t in result],['COM2','COM12'])

    def test_sequential_program_and_verify_using_one_frozen_image(self):
        def inject(op,port):
            if op=='program' and port=='COM12':self.image.write_bytes(b'changed by another process')
        self.inject=inject
        result=self.owner.execute('program_all',**self.args)
        self.assertEqual(self.calls,[('select','COM12'),('program','COM12'),('select','COM14'),('program','COM14')])
        self.assertEqual(self.payloads,[b'original application']*2)
        self.assertEqual(result['status'],'programmed_and_verified');self.assertEqual(len(result['completed']),2)
        self.assertTrue(result['boot_retained']);self.assertEqual(self.report(),result)

    def test_verify_all_never_dispatches_program(self):
        self.owner.execute('verify_all',**self.args)
        self.assertEqual([op for op,_ in self.calls],['select','verify','select','verify'])

    def test_plan_change_is_rejected_before_any_board_operation(self):
        self.owner.connections['COM14'].nodes.clear()
        with self.assertRaisesRegex(ValueError,'list changed'):self.owner.execute('program_all',**self.args)
        self.assertEqual(self.calls,[])

    def test_first_write_failure_stops_before_next_target_and_retains_report(self):
        def inject(op,port):
            if op=='program':raise RuntimeError('page readback mismatch')
        self.inject=inject
        with self.assertRaisesRegex(BatchError,'0/2'):self.owner.execute('program_all',**self.args)
        self.assertEqual(self.calls,[('select','COM12'),('program','COM12')])
        report=self.report();self.assertEqual(report['failed_target']['port'],'COM12')
        self.assertEqual(report['status'],'failed');self.assertFalse(report['automatic_write_retry'])

    def test_cancel_between_boards_does_not_start_next_and_closes_connections(self):
        def inject(op,port):
            if op=='program':self.owner.cancel.set()
        self.inject=inject
        with self.assertRaises(BatchCancelled):self.owner.execute('program_all',**self.args)
        self.assertEqual(self.calls,[('select','COM12'),('program','COM12')])
        self.assertFalse(self.owner.connected);self.assertEqual(len(self.report()['completed']),1)
        self.assertEqual(self.report()['status'],'cancelled')

    def test_cancel_during_board_never_continues(self):
        def inject(op,port):
            if op=='program':raise Cancelled('cancelled during page write')
        self.inject=inject
        with self.assertRaises(BatchCancelled):self.owner.execute('program_all',**self.args)
        self.assertFalse(self.owner.connected);self.assertEqual(len(self.calls),2)
        self.assertEqual(self.report()['completed'],[])

    def test_changed_board_is_rejected_before_program(self):
        self.owner.connections['COM12'].execute=lambda *a,**k:{'selection_matches':False}
        with self.assertRaisesRegex(BatchError,'no longer matches'):self.owner.execute('program_all',**self.args)
        self.assertEqual(self.calls,[]);self.assertEqual(self.report()['completed'],[])

    def test_invalid_image_does_not_start_board_operation(self):
        self.image.unlink()
        with self.assertRaises(FileNotFoundError):self.owner.execute('program_all',**self.args)
        self.assertEqual(self.calls,[])
