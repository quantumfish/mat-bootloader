"""Modern MCU sessions use the real generated boot profiles and guarded wire I/O."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock

from mat_flasher.engine import Session,ProtocolError
from mat_flasher.maintenance import Blinker,Connection
from mat_flasher.profile import ProfileInspector
from mat_flasher.protocol import device,read_packet,write_packet,info_packet,validate_image,load_image
from test_engine import FakeIO

FAMILIES=('atmega88','atmega168','atmega328')
FIXTURES=Path(__file__).parent/'fixtures'

def fixture(mcu,variant='pd5'):
    return (FIXTURES/f'{mcu}_{variant}_123456.flash.bin').read_bytes()

def application(target):
    data=bytearray(b'\xff'*target.app_size)
    data[:2]=b'\x00\xc0'
    data[target.page_size:2*target.page_size]=bytes(range(target.page_size))
    middle=(target.app_size//2//target.page_size)*target.page_size
    data[middle:middle+target.page_size]=b'M'*target.page_size
    data[-target.page_size:]=b'E'*target.page_size
    return bytes(data)

class ModernIO(FakeIO):
    def __init__(self,mcu,flash=None):
        super().__init__()
        self.target=device(mcu);self.flash=bytearray(flash or fixture(mcu))
        self.wire=[];self.selects=0;self.mutate_before_write=None
        self.read_delay=.001
    def write(self,data):
        self.now+=.001;self.wire.append(data)
        if len(data)==6:
            self.selects+=1
            if self.selects==4 and self.mutate_before_write is not None:
                self.flash[self.mutate_before_write]^=1
            self.reply=b'\x20\x2e'
        elif data==b'\x30\x20':self.reply=b'\x20\x2e'
        elif data==info_packet(self.target):self.reply=b'\x20\x42\x2e'
        elif data[0]==3:
            at=data[1]|data[2]<<8;count=data[3] or 256
            assert 0<=at<self.target.flash_size and at+count<=self.target.flash_size
            self.reads+=1;block=bytearray(self.flash[at:at+count])
            if self.bad_readback and self.writes and at==self.writes[-1]:block[0]^=1
            self.reply=b'\x20'+block+b'\x2e'
        elif data[0]==2:
            at=data[1]|data[2]<<8;page=self.target.page_size
            assert len(data)==page+5 and data[3]==page and at%page==0 and at+page<=self.target.app_size
            self.writes.append(at);self.flash[at:at+page]=data[4:-1]
            self.reply=b'' if self.drop_ack else b'\x20\x2e'
        else:raise AssertionError(data)
    def read(self,count,timeout):
        self.now+=self.read_delay;reply=self.reply;self.reply=b'';return bytes(reply)

class ModernTests(unittest.TestCase):
    def session(self,io,mcu=None):
        target=device(mcu or io.target)
        return Session(io,0x123456,115200,ProfileInspector(target),lambda:io.now,target)

    def test_native_exact_profiles_and_every_boot_byte(self):
        for mcu in FAMILIES:
            target=device(mcu);inspect=ProfileInspector(target)
            for variant,baud,de,led,enabled,level in (
                ('pd5',115200,'PD2','PD5',True,1),
                ('pc5_low_pb2',57600,'PB2','PC5',True,0),
                ('noled_pb1',9600,'PB1',None,False,1)):
                with self.subTest(mcu=mcu,variant=variant):
                    original=fixture(mcu,variant);profile=inspect(original,baud,0x123456)
                    self.assertTrue(profile['de_enabled'])
                    self.assertEqual(profile['de'],de);self.assertEqual(profile['led_enabled'],enabled)
                    self.assertEqual(profile['boot_bytes'],target.boot_bytes)
                    if enabled:
                        self.assertEqual(profile['led'],led);self.assertEqual(profile['led_active_level'],level)
                    for address in range(target.app_size,target.flash_size):
                        altered=bytearray(original);altered[address]^=1
                        with self.assertRaises(ValueError,msg=f'{mcu}/{variant} {address:04X}'):
                            inspect(altered,baud,0x123456)
                    with self.assertRaises(ValueError):inspect(original,baud,0x123457)
                    with self.assertRaises(ValueError):inspect(original,19200,0x123456)

    def test_every_family_programs_full_backup_and_zero_page_last(self):
        for mcu in FAMILIES:
            with self.subTest(mcu=mcu),tempfile.TemporaryDirectory() as folder:
                target=device(mcu);io=ModernIO(mcu);before=bytes(io.flash);image=application(target)
                job,result=self.session(io).flash(image,folder,keep_boot=True)
                self.assertEqual((job/'before.flash.bin').read_bytes(),before)
                self.assertEqual((job/'after.flash.bin').read_bytes(),bytes(io.flash))
                self.assertEqual(len((job/'after.flash.bin').read_bytes()),target.flash_size)
                middle=(target.app_size//2//target.page_size)*target.page_size
                self.assertEqual(io.writes,[target.page_size,middle,target.app_size-target.page_size,0])
                self.assertEqual(io.flash[:target.app_size],image)
                self.assertEqual(io.flash[target.app_size:],before[target.app_size:])
                self.assertEqual(result['boot_bytes'],target.boot_bytes)
                self.assertEqual(result['pages_skipped'],target.app_size//target.page_size-4)
                self.assertTrue(io.held);self.assertIn(info_packet(target),io.wire)

    def test_flash_end_first_last_pages_and_info_are_separate(self):
        for mcu in FAMILIES:
            with self.subTest(mcu=mcu):
                target=device(mcu);io=ModernIO(mcu);session=self.session(io);session.select()
                self.assertEqual(session.read_range(target.flash_size-1,1),bytes(io.flash[-1:]))
                self.assertEqual(session.info(),0x42)
                self.assertEqual(info_packet(target),b'\x03\x00\x80\x01\x20')
                for at in (0,target.app_size-target.page_size):
                    self.assertEqual(len(write_packet(at,b'X'*target.page_size,target)),target.page_size+5)
                for at in (-target.page_size,1,target.app_size,target.flash_size,0x8000):
                    with self.assertRaises(ValueError):write_packet(at,b'X'*target.page_size,target)
                for at,count in ((target.flash_size-1,2),(target.flash_size,1),(0x8000,1)):
                    with self.assertRaises(ValueError):read_packet(at,count,target)
                for at in (target.app_size,target.flash_size):
                    image=bytearray(application(target));image[:4]=b'\x0c\x94'+(at//2).to_bytes(2,'little')
                    with self.assertRaises(ValueError):validate_image(image,target)
                with tempfile.TemporaryDirectory() as folder:
                    path=Path(folder)/'app.bin';path.write_bytes(b'\x00\xc0')
                    self.assertEqual(len(load_image(path,target)),target.app_size)

    def test_same_geometry_wrong_mcu_never_writes(self):
        old8=(FIXTURES/'r2_pd3_115200_123456.flash.bin').read_bytes()
        old16=(FIXTURES/'m16_pd5_115200_123456.flash.bin').read_bytes()
        for physical,selected,flash in (
            ('atmega88','atmega8l',fixture('atmega88')),('atmega8l','atmega88',old8),
            ('atmega168','atmega16',fixture('atmega168')),('atmega16','atmega168',old16)):
            with self.subTest(physical=physical,selected=selected),tempfile.TemporaryDirectory() as folder:
                io=ModernIO(physical,flash)
                with self.assertRaises(ValueError):self.session(io,selected).flash(application(device(selected)),folder)
                self.assertFalse(io.writes);self.assertTrue(io.held)

    def test_328_gap_changes_before_write_are_detected(self):
        io=ModernIO('atmega328');io.mutate_before_write=0x7f20
        self.assertEqual(io.flash[0x7f20],0xff)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ProtocolError,'before the first WRITE'):
                self.session(io).flash(application(io.target),folder)
        self.assertFalse(io.writes)
        self.assertIn(b'\x03\x00\x7e\x00\x20',io.wire)
        self.assertIn(b'\x03\x00\x7f\x00\x20',io.wire)

    def test_328_boot_reads_are_two_transactions_with_fresh_deadline(self):
        io=ModernIO('atmega328');io.read_delay=.27 # 256 bytes at 9600 baud, still within command deadline.
        session=self.session(io);session.select()
        self.assertEqual(session.read_boot(),fixture('atmega328')[0x7e00:])
        self.assertEqual(io.wire[-2:],[read_packet(0x7e00,256,io.target),read_packet(0x7f00,256,io.target)])
        self.assertFalse(session.poisoned);self.assertFalse(io.writes)

    def test_lost_ack_does_not_retry_modern_page(self):
        for mcu in FAMILIES:
            with self.subTest(mcu=mcu),tempfile.TemporaryDirectory() as folder:
                io=ModernIO(mcu);io.drop_ack=True
                with self.assertRaises(ProtocolError):self.session(io).flash(application(io.target),folder)
                report=json.loads(next(Path(folder).glob('*/result.json')).read_text(encoding='utf-8'))
                self.assertEqual(report['writes_attempted'],1);self.assertFalse(report['automatic_retry'])
                self.assertEqual(io.writes,[io.target.page_size])

    def test_blink_checks_second_boot_chunk_and_never_writes(self):
        io=ModernIO('atmega328');blink=Blinker(io,115200,None,lambda:io.now,io.target)
        blink.target(0x123456,bytes(io.flash[io.target.app_size:]));blink.tick()
        self.assertIn(read_packet(0x7f00,256,io.target),io.wire)
        for _ in range(100):io.now+=.015;blink.tick()
        blink.stop();self.assertTrue(io.held);self.assertFalse(io.writes)
        blink.target(0x123456,bytes(io.flash[io.target.app_size:]));io.flash[0x7f20]^=1
        with self.assertRaisesRegex(ProtocolError,'changed'):blink.tick()
        self.assertFalse(io.writes)

    def test_verify_repeats_with_bound_mcu_and_retains_connection(self):
        for mcu in FAMILIES:
            with self.subTest(mcu=mcu),tempfile.TemporaryDirectory() as folder:
                io=ModernIO(mcu);target=io.target;io.flash[:target.app_size]=application(target)
                inspect=ProfileInspector(target);profile=inspect(io.flash,115200,0x123456)
                connection=Connection(threading.Event(),lambda *args:None,lambda *args:None)
                connection.io=io;connection.baud=115200;connection.device=target;connection.inspect=inspect
                connection.adapter={'uid':'fixture'};connection.stack=MagicMock();connection.open=MagicMock()
                connection.blinker=Blinker(io,115200,inspect,lambda:io.now,target)
                connection.nodes={0x123456:{'id':'123456','address':66,'profile':profile}}
                connection.boots={0x123456:bytes(io.flash[target.app_size:])}
                path=Path(folder)/'app.bin';path.write_bytes(application(target))
                for _ in range(2):
                    connection.execute('verify',0x123456,path,mcu=mcu)
                    for _ in range(100):io.now+=.015;connection.blinker.tick()
                self.assertTrue(connection.connected);self.assertFalse(io.writes)
                connection.stack.close.assert_not_called()
                with self.assertRaisesRegex(RuntimeError,'MCU'):connection.execute('find',mcu='atmega8l')
                self.assertTrue(io.held)
