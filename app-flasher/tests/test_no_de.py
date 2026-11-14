"""No-DE boot code is identified exactly; COM still uses the full guarded protocol."""
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import MagicMock,patch

from mat_flasher import maintenance,workflow
from mat_flasher.engine import Session
from mat_flasher.maintenance import Connection,Blinker
from mat_flasher.profile import ProfileInspector
from mat_flasher.protocol import device
from test_modern import ModernIO,application

FIXTURES=Path(__file__).parent/'fixtures'
FAMILIES=('atmega8l','atmega16','atmega88','atmega168','atmega328')

def fixture(mcu,led=True):
    return (FIXTURES/f'{mcu}_no_de_{"pd2_low" if led else "noled"}_123456.flash.bin').read_bytes()


class NoDETests(unittest.TestCase):
    def test_exact_no_de_profiles_led_collision_and_every_boot_byte(self):
        for mcu in FAMILIES:
            for led in (False,True):
                with self.subTest(mcu=mcu,led=led):
                    target=device(mcu);inspect=ProfileInspector(target);original=fixture(mcu,led)
                    profile=inspect(original,115200,0x123456)
                    self.assertFalse(profile['de_enabled']);self.assertIsNone(profile['de'])
                    self.assertEqual(profile['led_enabled'],led)
                    if led:self.assertEqual((profile['led'],profile['led_active_level']),('PD2',0))
                    for address in range(target.app_size,target.flash_size):
                        altered=bytearray(original);altered[address]^=1
                        with self.assertRaises(ValueError,msg=f'{mcu}/{led}/{address:04X}'):
                            inspect(altered,115200,0x123456)

    def test_no_de_program_preserves_full_boot_for_all_families(self):
        for mcu in FAMILIES:
            with self.subTest(mcu=mcu),tempfile.TemporaryDirectory() as folder:
                target=device(mcu);before=fixture(mcu);io=ModernIO(mcu,before)
                session=Session(io,0x123456,115200,ProfileInspector(target),lambda:io.now,target)
                job,result=session.flash(application(target),folder,keep_boot=True,
                    transport_metadata={'transport':'serial','port':'COM22','baud':115200})
                self.assertFalse(result['info']['profile']['de_enabled']);self.assertEqual(io.writes[-1],0)
                self.assertEqual(bytes(io.flash[target.app_size:]),before[target.app_size:])
                self.assertEqual((job/'before.flash.bin').read_bytes(),before)
                self.assertEqual(json.loads((job/'request.json').read_text())['transport'],result['transport'])
                self.assertEqual(json.loads((job/'result.json').read_text())['transport']['port'],'COM22')
                self.assertTrue(io.held)

    def connection(self,led=True):
        target=device('atmega328');io=ModernIO('atmega328',fixture('atmega328',led))
        inspect=ProfileInspector(target);profile=inspect(io.flash,115200,0x123456)
        connection=Connection(threading.Event(),lambda *args:None,MagicMock())
        connection.io=io;connection.baud=115200;connection.inspect=inspect;connection.device=target
        connection.transport='serial';connection.adapter={'transport':'serial','uid':None,'port':'COM22'}
        connection.stack=MagicMock();connection.open=MagicMock()
        connection.blinker=Blinker(io,115200,inspect,lambda:io.now,target)
        connection.nodes={0x123456:{'id':'123456','address':66,'profile':profile}}
        connection.boots={0x123456:bytes(io.flash[target.app_size:])}
        return connection,io

    def test_persistent_serial_program_verify_and_blink_never_use_hid(self):
        for led in (False,True):
            with self.subTest(led=led),tempfile.TemporaryDirectory() as folder:
                connection,io=self.connection(led);path=Path(folder)/'app.bin';path.write_bytes(application(io.target))
                with patch.object(maintenance,'cntr_state') as hid,patch.object(workflow,'cntr_state') as other_hid,patch.object(maintenance,'job_root',return_value=Path(folder)/'jobs'):
                    result=connection.execute('program',0x123456,path,mcu='atmega328',transport='serial',port='COM22')
                    count=len(io.writes);self.assertGreater(count,0)
                    for _ in range(2):
                        connection.execute('verify',0x123456,path,mcu='atmega328',transport='serial',port='COM22')
                        for _ in range(100):io.now+=.015;connection.blinker.tick()
                    self.assertEqual(len(io.writes),count);self.assertTrue(connection.connected)
                    self.assertEqual(result['transport']['port'],'COM22')
                    self.assertFalse((Path(result['job'])/'transport-after.json').exists())
                    hid.assert_not_called();other_hid.assert_not_called()
                    connection.stack.close.assert_not_called()

    def test_disconnect_keeps_original_write_error_and_retained_transport(self):
        connection,io=self.connection();write=io.write;set_break=io.set_break;failed=False
        def disconnect(data):
            nonlocal failed
            if data[0]==2:failed=True;raise OSError('primary WRITE disconnect')
            return write(data)
        def hold(enabled):
            if failed:raise RuntimeError('secondary BREAK disconnect')
            return set_break(enabled)
        io.write=disconnect;io.set_break=hold
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'app.bin';path.write_bytes(application(io.target))
            with patch.object(maintenance,'job_root',return_value=Path(folder)/'jobs'):
                with self.assertRaisesRegex(OSError,'primary WRITE disconnect'):
                    connection.execute('program',0x123456,path,mcu='atmega328',transport='serial',port='COM22')
            result=json.loads(next((Path(folder)/'jobs').glob('*/result.json')).read_text())
            self.assertEqual(result['writes_attempted'],1);self.assertFalse(result['automatic_retry'])
            self.assertIn('primary WRITE disconnect',result['error']);self.assertEqual(result['transport']['port'],'COM22')
            connection.log.assert_called_with('Не удалось удержать BREAK после ошибки: secondary BREAK disconnect')
