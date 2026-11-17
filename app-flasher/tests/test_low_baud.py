"""Exercise real host sessions with 4800-baud wire and Flash-write latency."""
from pathlib import Path
import tempfile
import unittest

from mat_flasher.engine import Session, ProtocolError
from mat_flasher.profile import ProfileInspector
from mat_flasher.protocol import read_packet
from test_modern import ModernIO, application


class WireIO(ModernIO):
    def write(self, data):
        self.now += len(data) * 10 / 4800
        super().write(data)
        if data[0] == 2:
            self.now += .010  # Conservative erase/write latency.

    def read(self, count, timeout):
        duration = len(self.reply) * 10 / 4800
        if duration > timeout:
            self.now += timeout
            self.reply = b''
            return b''
        self.now += duration
        return super().read(count, timeout)


class LowBaudTests(unittest.TestCase):
    def test_full_flash_and_verify_at_4800_with_wire_time(self):
        fixtures = Path(__file__).resolve().parents[1] / 'build/clock-fixtures'
        for mcu in ('atmega8l', 'atmega16', 'atmega88', 'atmega168', 'atmega328p'):
            with self.subTest(mcu=mcu), tempfile.TemporaryDirectory() as folder:
                before = (fixtures / f'{mcu}_1000000_4800_1_1.bin').read_bytes()
                io = WireIO(mcu, before)
                session = Session(io, 0x123456, 4800, ProfileInspector(mcu, 1000000),
                                  lambda: io.now, mcu)
                desired = application(io.target)
                job, report = session.flash(desired, folder, keep_boot=True)
                self.assertEqual(report['status'], 'programmed_and_verified')
                self.assertEqual(io.flash[:io.target.app_size], desired)
                self.assertEqual(io.flash[io.target.app_size:], before[io.target.app_size:])
                self.assertEqual((job/'after.flash.bin').read_bytes(), io.flash)
                self.assertEqual(io.writes[-1], 0)
                self.assertTrue(io.held)
                self.assertFalse(session.poisoned)
                self.assertTrue(all(0 < request[3] <= 128 for request in io.wire
                                    if request[0] == 3))

    def test_unsplit_256_byte_reply_exceeds_existing_deadline(self):
        io = WireIO('atmega328')
        session = Session(io, 0x123456, 4800, None, lambda: io.now, io.target)
        session.select()
        with self.assertRaises(ProtocolError):
            session.exchange(read_packet(0, 256, io.target), 258)
        self.assertTrue(session.poisoned)


if __name__ == '__main__':
    unittest.main()
