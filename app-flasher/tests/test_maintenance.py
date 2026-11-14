from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

from test_engine import FakeIO, image
from mat_flasher.engine import Session, ProtocolError
from mat_flasher.maintenance import Blinker, Connection, Service
from mat_flasher.protocol import APP_SIZE


class BlinkIO(FakeIO):
    def __init__(self):
        super().__init__(); self.wire=[]; self.on_times=[]

    def set_break(self,enabled):
        super().set_break(enabled)
        if not enabled: self.on_times.append(self.now)

    def write(self,data):
        self.wire.append(data)
        if data==b'\x30\x20':
            self.now+=.001; self.reply=b'\x20\x2e'
        else: super().write(data)


class MaintenanceTests(unittest.TestCase):
    def test_program_retains_break_after_final_verify(self):
        io=FakeIO(); session=Session(io,0x123456,115200,lambda *args:{},lambda:io.now)
        with tempfile.TemporaryDirectory() as folder:
            _,report=session.flash(image(),folder,keep_boot=True)
        self.assertTrue(io.held); self.assertTrue(report['boot_retained'])
        self.assertEqual(bytes(io.flash[:APP_SIZE]),image())
        self.assertEqual(io.writes[-1],0)

    def test_blink_uses_exact_select_sync_read_and_bounded_on_time(self):
        io=BlinkIO(); blink=Blinker(io,115200,None,lambda:io.now)
        blink.target(0x123456,bytes(io.flash[APP_SIZE:]))
        for _ in range(300):
            blink.tick(); io.now+=.015
        self.assertGreater(len(io.on_times),5)
        self.assertIn(b'\x30\x20',io.wire)
        self.assertTrue(all(data[0]!=2 for data in io.wire))
        self.assertFalse(io.writes)
        blink.stop(); self.assertTrue(io.held)

    def test_changed_boot_stops_identification_without_writing(self):
        io=BlinkIO(); blink=Blinker(io,115200,None,lambda:io.now)
        blink.target(0x123456,b'X'*256)
        with self.assertRaisesRegex(ProtocolError,'изменился'): blink.tick()
        blink.stop(); self.assertTrue(io.held); self.assertFalse(io.writes)

    def test_windows_pause_does_not_send_stale_keepalive(self):
        io=BlinkIO(); blink=Blinker(io,115200,None,lambda:io.now)
        blink.target(0x123456,bytes(io.flash[APP_SIZE:])); blink.tick()
        count=len(io.wire); io.now+=.7; blink.tick()
        self.assertTrue(io.held); self.assertEqual(len(io.wire),count)

    def connection(self,led=True):
        io=BlinkIO(); io.flash[:APP_SIZE]=image()
        inspect=lambda *args:{'led_enabled':led,'mcu':'ATmega8L'}
        conn=Connection(threading.Event(),lambda *args:None,lambda *args:None)
        conn.io=io; conn.baud=115200; conn.inspect=inspect
        conn.adapter={'uid':'fixture'}; conn.stack=MagicMock()
        conn.blinker=Blinker(io,115200,inspect,lambda:io.now)
        conn.nodes={0x123456:{'id':'123456','address':1,'profile':inspect()}}
        conn.boots={0x123456:bytes(io.flash[APP_SIZE:])}; conn.open=MagicMock()
        return conn,io

    def test_verify_and_wait_and_verify_preserve_connection(self):
        conn,io=self.connection()
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'app.bin'; path.write_bytes(image())
            for _ in range(2):
                conn.execute('verify',0x123456,path)
                for _ in range(160):
                    io.now+=.015; conn.blinker.tick()
        self.assertTrue(conn.connected); conn.stack.close.assert_not_called()
        self.assertFalse(io.writes)
        conn.release(); self.assertFalse(conn.connected)

    def test_failed_verify_holds_break_and_does_not_close(self):
        conn,io=self.connection()
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'app.bin'; data=bytearray(image()); data[256]^=1; path.write_bytes(data)
            with self.assertRaisesRegex(ProtocolError,'не совпадает'):
                conn.execute('verify',0x123456,path)
        self.assertTrue(conn.connected); self.assertTrue(io.held)
        self.assertIsNone(conn.blinker.identity); conn.stack.close.assert_not_called()

    def test_no_led_keeps_break_held_after_verify(self):
        conn,io=self.connection(led=False)
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'app.bin'; path.write_bytes(image())
            conn.execute('verify',0x123456,path)
        self.assertTrue(io.held); self.assertTrue(conn.connected)

    def test_missing_image_parks_existing_blink_before_file_error(self):
        conn,io=self.connection(); conn.select(0x123456)
        with self.assertRaises(ValueError): conn.execute('verify',0x123456,'no-such-image.bin')
        self.assertTrue(io.held); conn.stack.close.assert_not_called()

    def test_single_worker_owns_all_commands_until_explicit_release(self):
        events=queue.Queue(); cancel=threading.Event(); calls=[]
        connection=MagicMock(); connection.connected=True
        connection.execute.side_effect=lambda op,**args:calls.append((op,threading.get_ident()))
        service=Service(events,cancel,connection_factory=lambda *args:connection)
        try:
            for op in ('find','select','verify'):
                service.submit(op)
                kind,value=events.get(timeout=2)
                self.assertEqual(kind,'done'); self.assertIsNone(value[2])
            connection.release.assert_not_called()
            self.assertEqual(len({value[1] for value in calls}),1)
            self.assertNotEqual(calls[0][1],threading.get_ident())
        finally:
            service.close(); self.assertTrue(service.closed.wait(2)); service.thread.join()
        connection.release.assert_called_once()

    def test_blink_disconnect_keeps_primary_fault_and_worker_can_close(self):
        events=queue.Queue();connection=MagicMock();connection.connected=True
        connection.blinker.tick.side_effect=OSError('primary blink disconnect')
        connection.hold.side_effect=RuntimeError('secondary hold failure')
        def release():
            connection.connected=False
            raise RuntimeError('secondary close failure')
        connection.release.side_effect=release
        service=Service(events,threading.Event(),connection_factory=lambda *args:connection)
        try:
            kind,value=events.get(timeout=2);self.assertEqual(kind,'log')
            kind,value=events.get(timeout=2);self.assertEqual((kind,value),('fault','primary blink disconnect'))
        finally:
            service.close();self.assertTrue(service.closed.wait(2));service.thread.join()
