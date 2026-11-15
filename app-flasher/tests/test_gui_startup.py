import tkinter as tk
import unittest
from unittest.mock import MagicMock,patch
from mat_flasher.gui import App,TRANSPORTS
from mat_flasher.protocol import DEVICES,CLOCK_LABELS,allowed_clocks,allowed_bauds

class GUIStartup(unittest.TestCase):
    def test_hidden_form_initializes(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);root.update_idletasks()
            self.assertEqual(app.baud.get(),'115200')
            self.assertEqual(app.entry.get(),'RESET / питание с BREAK')
            self.assertIsNone(app.worker)
            self.assertEqual(str(app.speed.cget('state')),'readonly')
            self.assertEqual(app.chosen_mcu(),'atmega8l')
            self.assertEqual(str(app.mcu_choice.cget('state')),'readonly')
            self.assertIn('Прошить',app.program.cget('text'))
        finally:root.destroy()

    def test_mcu_change_clears_old_image_and_locks_during_connection(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);app.file.set('old-m8-image.hex')
            app.mcu_choice.current(1);app.change_mcu()
            self.assertEqual(app.chosen_mcu(),'atmega16')
            self.assertFalse(app.file.get())
            app.connected=True;app.controls()
            self.assertEqual(str(app.mcu_choice.cget('state')),'disabled')
            with patch('mat_flasher.gui.Service') as factory:
                app.start('find')
                self.assertEqual(factory.return_value.submit.call_args.kwargs['mcu'],'atmega16')
        finally:root.destroy()

    def test_modern_families_are_explicit_choices(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root)
            self.assertEqual(tuple(app.mcu_choice.cget('values')),tuple(target.label for target in DEVICES.values()))
            for name in ('atmega88','atmega168','atmega328','atmega328pb'):
                app.mcu.set(DEVICES[name].label);app.file.set('previous.hex');app.change_mcu()
                self.assertEqual(app.chosen_mcu(),name);self.assertFalse(app.file.get())
            self.assertIn('по UART тип кристалла не определяется',app.status.get())
            app.clock.set(CLOCK_LABELS[16000000]);app.change_clock()
            with patch('mat_flasher.gui.Service') as service:
                app.start('find')
                self.assertEqual(service.return_value.submit.call_args.kwargs['mcu'],'atmega328pb')
                self.assertEqual(service.return_value.submit.call_args.kwargs['cpu_hz'],16000000)
        finally:root.destroy()

    def test_all_eleven_mcus_and_allowed_crystal_rates(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root)
            self.assertEqual(len(DEVICES),11)
            for name,target in DEVICES.items():
                app.mcu.set(target.label);app.change_mcu()
                self.assertEqual(tuple(app.clock_choice['values']),tuple(app.clock_label(x) for x in allowed_clocks(name)))
                for hz in allowed_clocks(name):
                    app.clock.set(app.clock_label(hz));app.file.set('wrong-clock.hex');app.change_clock()
                    self.assertEqual(app.chosen_clock(),hz)
                    self.assertFalse(app.file.get())
                    self.assertEqual(tuple(map(int,app.speed['values'])),allowed_bauds(hz))
                    self.assertIn(int(app.baud.get()),allowed_bauds(hz))
            app.clock.set(app.clock_label(20000000));app.change_clock()
            app.mcu.set('ATmega16L');app.change_mcu()
            self.assertEqual(app.chosen_clock(),7372800)
            app.connected=True;app.controls()
            self.assertEqual(str(app.clock_choice.cget('state')),'disabled')
        finally:root.destroy()

    def test_serial_port_choice_refresh_and_connection_lock(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root)
            self.assertEqual(app.chosen_transport(),'cntr440')
            self.assertEqual(str(app.port_choice.cget('state')),'disabled')
            with patch('mat_flasher.gui.serial_ports',return_value=[{'port':'COM3'},{'port':'COM22'}]) as ports:
                app.transport.set(TRANSPORTS['serial']);app.change_transport()
                ports.assert_called_once();self.assertFalse(app.port.get())
                self.assertEqual(tuple(app.port_choice.cget('values')),('COM3','COM22'))
                app.port.set('COM22')
                with patch('mat_flasher.gui.Service') as service:
                    app.start('find')
                    self.assertEqual(service.return_value.submit.call_args.kwargs['transport'],'serial')
                    self.assertEqual(service.return_value.submit.call_args.kwargs['port'],'COM22')
                app.busy=False;app.connected=True;app.controls()
                for widget in (app.transport_choice,app.port_choice,app.refresh):
                    self.assertEqual(str(widget.cget('state')),'disabled')
                app.refresh_ports();ports.assert_called_once()
        finally:root.destroy()

    def test_select_event_starts_identification_without_firmware_file(self):
        root=tk.Tk(); root.withdraw()
        try:
            with patch('mat_flasher.gui.Service') as factory:
                app=App(root); app.connected=True
                app.nodes=[{'id':'123456','address':1,'profile':{'mcu':'ATmega8L'}}]
                app.targets['values']=['ID 123456']; app.targets.current(0)
                app.targets.event_generate('<<ComboboxSelected>>')
                self.assertTrue(app.busy)
                self.assertEqual(factory.return_value.submit.call_args.args,('select',))
                self.assertEqual(factory.return_value.submit.call_args.kwargs['identity'],0x123456)
                self.assertFalse(app.file.get())
        finally:root.destroy()

    def test_verify_result_leaves_connection_and_run_button_available(self):
        root=tk.Tk(); root.withdraw()
        try:
            app=App(root); app.connected=True; app.busy=True
            app.nodes=[{'id':'123456'}]; app.service=MagicMock()
            app.done('verify',{'info':{'id':'123456'}},None)
            self.assertTrue(app.connected); app.service.close.assert_not_called()
            self.assertEqual(str(app.release.cget('state')),'normal')
            self.assertIn('загрузчик ожидает',app.status.get())
        finally:root.destroy()
