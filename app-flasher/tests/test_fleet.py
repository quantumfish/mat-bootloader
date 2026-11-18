"""Multi-COM ownership and routing without touching real ports."""
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from mat_flasher import fleet
from mat_flasher.transport import Cancelled


class FleetTests(unittest.TestCase):
    def make(self):
        self.calls=[];self.failures={};self.boards={'COM12':True,'COM14':True};self.cancel=threading.Event()
        outer=self
        class Connection:
            def __init__(self,*args):
                self.connected=False;self.port=None;self.device=SimpleNamespace(name='atmega8l');self.cpu_hz=7372800
                self.blinker=SimpleNamespace(tick=lambda:outer.calls.append(('tick',self.port)))
                self.io=SimpleNamespace(pause=lambda delay:None,check_cancel=lambda:outer.calls.append(('check',self.port)))
            def open(self,baud,**args):
                self.port=args['port'];outer.calls.append(('open',self.port));self.connected=True
            def hold(self):outer.calls.append(('hold',self.port))
            def release(self):outer.calls.append(('release',self.port));self.connected=False
            def execute(self,op,**args):
                outer.calls.append((op,self.port))
                if self.port in outer.failures:raise outer.failures[self.port]
                if op=='find':return [{'id':'123456','compatible_profiles':[]}] if outer.boards[self.port] else []
                return {'id':'123456','selection_matches':True}
        self.stack=patch.object(fleet,'Connection',Connection);self.stack.start();self.addCleanup(self.stack.stop)
        ports=patch.object(fleet,'serial_ports',return_value=[{'port':'COM1','usb':False},{'port':'COM12','usb':True},{'port':'COM14','usb':True}])
        self.ports=ports.start();self.addCleanup(ports.stop)
        return fleet.Connections(self.cancel,lambda *a:None,lambda *a:None)
    def test_all_usb_open_before_single_entry_and_same_id_routed_by_port(self):
        owner=self.make();prompts=[]
        def entry():
            self.assertEqual(self.calls,[('open','COM12'),('open','COM14')]);prompts.append(True)
        nodes=owner.execute('find',port='auto',baud='auto',entry=entry)
        self.assertEqual([x['port'] for x in nodes],['COM12','COM14']);self.assertEqual(prompts,[True])
        owner.execute('select',port='auto',board_port='COM14',identity=0x123456)
        owner.tick();self.assertEqual(self.calls[-1],('tick','COM14'))
        owner.execute('program',port='auto',board_port='COM14',identity=0x123456)
        self.assertEqual(self.calls[-1],('program','COM14'));self.assertNotIn(('program','COM12'),self.calls)
        owner.release();self.assertFalse(owner.connected)
    def test_unrelated_com_released_and_other_failure_does_not_hide_board(self):
        owner=self.make();self.failures['COM14']=OSError('unplugged')
        result=owner.execute('find',port='auto');self.assertEqual([n['port'] for n in result],['COM12'])
        self.assertIn(('release','COM14'),self.calls);owner.release()
        owner=self.make();self.boards['COM14']=False
        result=owner.execute('find',port='auto');self.assertEqual([n['port'] for n in result],['COM12'])
        self.assertIn(('release','COM14'),self.calls);owner.release()
    def test_cancel_releases_all_open_ports(self):
        owner=self.make();self.failures['COM14']=Cancelled('cancelled')
        with self.assertRaises(Cancelled):owner.execute('find',port='auto')
        self.assertFalse(owner.connected);self.assertIn(('release','COM12'),self.calls)

    def test_guarded_entry_checks_every_open_adapter_before_search(self):
        owner=self.make()
        def entry(check):
            check()
            self.assertEqual(self.calls[-2:],[('check','COM12'),('check','COM14')])
            raise RuntimeError('entry BREAK failed')
        with self.assertRaisesRegex(RuntimeError,'entry BREAK failed'):
            owner.execute('find',port='auto',entry=entry,entry_guarded=True)
        self.assertFalse(owner.connected);self.assertNotIn(('find','COM12'),self.calls)
    def test_cleanup_failure_does_not_hide_other_board(self):
        owner=self.make();self.failures['COM12']=OSError('unplugged')
        c=owner._get('COM12')
        def release():
            c.connected=False
            raise OSError('driver cleanup failed')
        c.release=release
        result=owner.execute('find',port='auto')
        self.assertEqual([n['port'] for n in result],['COM14'])
    def test_all_port_dtr_is_rejected_before_open(self):
        owner=self.make()
        with self.assertRaisesRegex(ValueError,'specific COM'):owner.execute('find',port='auto',reset_dtr=True)
        self.assertFalse(self.calls)
    def test_repeat_search_keeps_existing_connections_and_releases_disappeared(self):
        owner=self.make();owner.execute('find',port='auto')
        self.ports.return_value=[{'port':'COM12','usb':True}]
        nodes=owner.execute('find',port='auto')
        self.assertEqual([n['port'] for n in nodes],['COM12'])
        self.assertEqual(self.calls.count(('open','COM12')),1);self.assertIn(('release','COM14'),self.calls)
        owner.release()
