"""Power-on entry must hold BREAK through the human step and startup delay."""
import threading
import unittest
from unittest.mock import MagicMock, patch
from mat_flasher import workflow
from mat_flasher.transport import Cancelled


class EntryTests(unittest.TestCase):
    def exercise(self, cancelled=False):
        events=[]
        io=MagicMock()
        io.__enter__.return_value=io
        io.set_break.side_effect=lambda value: events.append(('break',value))
        def pause(delay):
            events.append(('pause',delay))
            if cancelled: raise Cancelled('cancelled during startup')
        io.pause.side_effect=pause
        def entry():
            self.assertEqual(events,[('break',True)])
            events.append(('human_reset',None))
        state={'mode':0,'status':{'version':39,'termination':False}}
        with patch.object(workflow,'choose_adapter',return_value={'port':'COM9','uid':'fixture'}), \
             patch.object(workflow,'cntr_state',return_value=state), \
             patch.object(workflow,'ProfileInspector'), \
             patch.object(workflow,'HardwareLease'), \
             patch.object(workflow,'SerialTransport',return_value=io), \
             patch.object(workflow,'discover',return_value=[]) as discover:
            if cancelled:
                with self.assertRaises(Cancelled):
                    workflow.run('find',cancel=threading.Event(),entry=entry)
                discover.assert_not_called()
            else:
                self.assertEqual(workflow.run('find',entry=entry),[])
                discover.assert_called_once()
        return events

    def test_break_spans_reset_and_startup_before_discovery(self):
        self.assertEqual(self.exercise(),[('break',True),('human_reset',None),
                         ('pause',.100),('break',False),('pause',.005)])

    def test_cancel_during_startup_releases_break_without_discovery(self):
        self.assertEqual(self.exercise(cancelled=True),[('break',True),('human_reset',None),
                         ('pause',.100),('break',False)])
