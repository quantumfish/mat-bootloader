import tkinter as tk
import unittest
from unittest.mock import MagicMock,patch
from mat_flasher.gui import App,BREAK_MODES,ENTRY_MANUAL
from mat_flasher.protocol import DEVICES,CLOCK_LABELS,allowed_clocks,allowed_bauds

class GUIStartup(unittest.TestCase):
    def test_disconnect_is_available_after_discovery_and_cancel_during_work(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);app.service=MagicMock();app.connected=True;app.controls()
            self.assertEqual(app.stop.cget('text'),'Disconnect')
            self.assertEqual(str(app.stop.cget('state')),'normal')
            app.stop.invoke();self.assertEqual(app.service.submit.call_args.args,('release',))
            self.assertEqual(app.stop.cget('text'),'Cancel')
            app.stop.invoke();self.assertTrue(app.cancel.is_set())
        finally:root.destroy()

    def test_led_hint_requires_confirmed_selection_and_configured_led(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);app.connected=True;app.mcu.set('ATmega328P');app.clock.set(CLOCK_LABELS[1000000])
            node={'id':'123456','port':'COM12','baud':4800,'selection_matches':True,
                  'profile':{'led_enabled':False},
                  'compatible_profiles':[{'selected_mcu':'atmega328p','cpu_hz':1000000}]}
            app.nodes=[node];app.targets['values']=['board'];app.targets.current(0)
            app.done('select',node,None)
            self.assertNotIn('blinks',app.hint.get());self.assertIn('No LED',app.hint.get())
            node['profile']['led_enabled']=True;app.done('select',node,None)
            self.assertIn('LED blinks',app.hint.get())
            app.events.put(('fault','test timeout'));app.poll()
            self.assertNotIn('blinks',app.hint.get())
        finally:root.destroy()

    def test_batch_preview_cancel_does_not_submit_write(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);app.connected=True;app.service=MagicMock()
            app.mcu.set('ATmega328P');app.clock.set(CLOCK_LABELS[1000000]);app.file.set('app.hex')
            app.nodes=[{'id':'123456','port':'COM12','baud':4800,
                        'compatible_profiles':[{'selected_mcu':'atmega328p','cpu_hz':1000000}]}]
            with patch('mat_flasher.gui.load_image',return_value=b'app'),patch('mat_flasher.gui.messagebox.askokcancel',return_value=False) as preview:
                app.start('program_all')
                self.assertIn('COM12  ID 123456',preview.call_args.args[1])
                app.service.submit.assert_not_called();self.assertFalse(app.busy)
        finally:root.destroy()

    def test_user_cancel_does_not_show_error_dialog(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);app.busy=True;app.cancel.set()
            with patch('mat_flasher.gui.messagebox.showerror') as error:
                app.done('find',None,'Entry cancelled');error.assert_not_called()
            self.assertIn('Cancelled',app.status.get())
        finally:root.destroy()

    def test_wrong_profile_blocks_program_but_settings_can_be_corrected(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);app.connected=True;app.service=MagicMock();app.file.set('fixture.hex')
            node={'id':'123456','port':'COM12','baud':4800,'selection_matches':False,
                  'profile':{'mcu':'ATmega328P','led_enabled':True},
                  'compatible_profiles':[{'mcu':'ATmega328P','selected_mcu':'atmega328p','cpu_hz':1000000}]}
            app.nodes=[node];app.targets['values']=['COM12 ID 123456'];app.targets.current(0);app.controls()
            self.assertEqual(str(app.program.cget('state')),'disabled')
            self.assertEqual(str(app.mcu_choice.cget('state')),'readonly')
            self.assertEqual(str(app.clock_choice.cget('state')),'readonly')
            with patch('mat_flasher.gui.messagebox.showerror') as error:
                app.start('program');app.service.submit.assert_not_called()
            app.mcu.set('ATmega328P');app.clock.set(CLOCK_LABELS[1000000]);app.controls()
            self.assertTrue(app.selection_valid());self.assertEqual(str(app.program.cget('state')),'disabled')
            app.start('select')
            self.assertEqual(app.service.submit.call_args.kwargs['board_port'],'COM12')
            app.done('select',{**node,'selection_matches':True},None)
            self.assertEqual(str(app.program.cget('state')),'normal')
        finally:root.destroy()

    def test_frequency_round_trip_and_background_fault_preserve_board_and_reconfirm(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);app.connected=True;app.service=MagicMock()
            app.mcu.set('ATmega328P');app.clock.set(CLOCK_LABELS[1000000])
            node={'id':'123456','port':'COM12','baud':4800,'selection_matches':True,
                  'profile':{'mcu':'ATmega328P','led_enabled':True},
                  'compatible_profiles':[{'mcu':'ATmega328P','selected_mcu':'atmega328p','cpu_hz':1000000}]}
            app.nodes=[node];app.targets['values']=['COM12 ID 123456'];app.targets.current(0)
            app.done('select',node,None)
            self.assertEqual(str(app.program.cget('state')),'normal')
            for _ in range(3):
                app.clock.set(CLOCK_LABELS[4000000]);app.change_clock()
                app.done('select',{**node,'selection_matches':False},None)
                self.assertEqual(str(app.program.cget('state')),'disabled')
                app.clock.set(CLOCK_LABELS[1000000]);app.change_clock()
                self.assertEqual(str(app.program.cget('state')),'disabled')
                app.done('select',node,None)
                self.assertEqual(str(app.program.cget('state')),'normal')
            app.events.put(('fault','SELECT timed out'));app.poll()
            self.assertEqual(len(app.nodes),1);self.assertEqual(app.targets.current(),0)
            self.assertEqual(str(app.program.cget('state')),'disabled')
            app.clock.set(CLOCK_LABELS[4000000]);app.change_clock()
            app.done('select',{**node,'selection_matches':False},None)
            app.clock.set(CLOCK_LABELS[1000000]);app.change_clock();app.done('select',node,None)
            self.assertEqual(str(app.program.cget('state')),'normal')
        finally:root.destroy()
    def setUp(self):
        ports=patch('mat_flasher.gui.serial_ports',return_value=[{'port':'COM22','description':'USB Serial Port'}])
        self.ports=ports.start();self.addCleanup(ports.stop)

    def test_hidden_form_initializes(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);root.update_idletasks()
            self.assertEqual(app.baud.get(),'Auto')
            self.assertEqual(app.entry.get(),ENTRY_MANUAL)
            self.assertEqual(app.chosen_break_mode(),'auto')
            self.assertFalse(app.advanced_panel.grid_info())
            self.assertIsNone(app.worker)
            self.assertEqual(str(app.speed.cget('state')),'readonly')
            self.assertEqual(app.chosen_mcu(),'atmega8l')
            self.assertEqual(str(app.mcu_choice.cget('state')),'readonly')
            self.assertIn('Program',app.program.cget('text'))
            self.ports.assert_called_once()
            self.assertEqual(app.port.get(),'COM22 — USB Serial Port')
            self.assertEqual(app.chosen_port(),'COM22')
            self.assertIsNone(app.service)
            self.assertEqual(str(app.port_choice.cget('state')),'readonly')
            self.assertEqual(str(app.refresh.cget('state')),'normal')
            self.assertIn('Find boards',app.status.get())
        finally:root.destroy()

    def test_mcu_change_clears_old_image_and_locks_during_connection(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);app.file.set('old-m8-image.hex')
            app.mcu.set('ATmega16');app.change_mcu()
            self.assertEqual(app.chosen_mcu(),'atmega16')
            self.assertFalse(app.file.get())
            app.connected=True;app.controls()
            self.assertEqual(str(app.mcu_choice.cget('state')),'readonly')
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
            self.assertIn('UART cannot identify the silicon variant',app.status.get())
            app.clock.set(CLOCK_LABELS[16000000]);app.change_clock()
            with patch('mat_flasher.gui.Service') as service:
                app.start('find')
                self.assertEqual(service.return_value.submit.call_args.kwargs['mcu'],'atmega328pb')
                self.assertEqual(service.return_value.submit.call_args.kwargs['cpu_hz'],16000000)
        finally:root.destroy()

    def test_all_twelve_mcus_and_allowed_crystal_rates(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root)
            self.assertEqual(len(DEVICES),12)
            for name,target in DEVICES.items():
                app.mcu.set(target.label);app.change_mcu()
                self.assertEqual(tuple(app.clock_choice['values']),tuple(app.clock_label(x) for x in allowed_clocks(name)))
                for hz in allowed_clocks(name):
                    app.clock.set(app.clock_label(hz));app.file.set('wrong-clock.hex');app.change_clock()
                    self.assertEqual(app.chosen_clock(),hz)
                    self.assertFalse(app.file.get())
                    self.assertEqual(app.speed['values'][0],'Auto')
                    self.assertEqual(tuple(map(int,app.speed['values'][1:])),allowed_bauds(hz))
                    self.assertEqual(app.baud.get(),'Auto')
            app.clock.set(app.clock_label(20000000));app.change_clock()
            app.mcu.set('ATmega16L');app.change_mcu()
            self.assertEqual(app.chosen_clock(),7372800)
            app.connected=True;app.controls()
            self.assertEqual(str(app.clock_choice.cget('state')),'readonly')
        finally:root.destroy()

    def test_serial_port_choice_refresh_and_connection_lock(self):
        root=tk.Tk();root.withdraw()
        try:
            self.ports.return_value=[{'port':'COM3','description':'Arduino Nano'},
                                     {'port':'COM22','description':'FT232 — RS-485'}]
            app=App(root)
            self.assertFalse(app.port.get())
            self.assertEqual(tuple(app.port_choice.cget('values')),('COM3 — Arduino Nano','COM22 — FT232 — RS-485'))
            app.port.set('COM22 — FT232 — RS-485')
            with patch('mat_flasher.gui.Service') as service:
                app.start('find')
                self.assertEqual(service.return_value.submit.call_args.kwargs['transport'],'serial')
                self.assertEqual(service.return_value.submit.call_args.kwargs['port'],'COM22')
                self.assertFalse(service.return_value.submit.call_args.kwargs['reset_dtr'])
                self.assertEqual(service.return_value.submit.call_args.kwargs['break_mode'],'auto')
                self.assertIn('Checking connection',app.status.get())
            for busy,connected in ((True,False),(False,True)):
                app.busy=busy;app.connected=connected;app.controls()
                for widget in (app.port_choice,app.refresh,app.break_choice):
                    self.assertEqual(str(widget.cget('state')),'disabled')
                app.refresh_ports()
            self.ports.assert_called_once()
            app.connected=False;app.controls()
            self.assertEqual(str(app.port_choice.cget('state')),'readonly')
            self.assertEqual(str(app.break_choice.cget('state')),'readonly')
        finally:root.destroy()

    def test_refresh_preserves_port_identity_but_never_guesses_among_multiple(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root)
            self.ports.return_value=[{'port':'COM3','description':'Arduino'},
                                     {'port':'COM22','description':'Updated USB description'}]
            app.refresh_ports()
            self.assertEqual(app.port.get(),'COM22 — Updated USB description')
            self.assertEqual(app.chosen_port(),'COM22')
            self.ports.return_value=[{'port':'COM3'},{'port':'COM14','description':'RS-485'}]
            app.refresh_ports();self.assertFalse(app.port.get())
            with patch('mat_flasher.gui.Service') as service,patch('mat_flasher.gui.messagebox.showerror') as error:
                app.start('find')
                service.assert_not_called();error.assert_called_once()
            self.ports.return_value=[];app.refresh_ports()
            self.assertFalse(app.port.get());self.assertFalse(app.port_choice['values'])
            self.ports.return_value=[{'port':'COM14','description':'RS-485'}];app.refresh_ports()
            self.assertEqual(app.chosen_port(),'COM14')
        finally:root.destroy()

    def test_only_usb_adapter_is_selected_without_overriding_existing_choice(self):
        root=tk.Tk();root.withdraw()
        try:
            self.ports.return_value=[{'port':'COM1','description':'Communications Port','usb':False},
                                     {'port':'COM14','description':'USB Serial Port','usb':True}]
            app=App(root)
            self.assertEqual(app.chosen_port(),'COM14')
            self.ports.return_value.append({'port':'COM27','description':'Arduino Nano','usb':True})
            app.refresh_ports();self.assertEqual(app.chosen_port(),'COM14')
            app.port.set('');app.refresh_ports()
            self.assertEqual(app.chosen_port(),'auto')
            app.port.set('COM1 — Communications Port')
            self.ports.return_value.pop();app.refresh_ports()
            self.assertEqual(app.chosen_port(),'COM1')
        finally:root.destroy()

    def test_advanced_break_choice_survives_collapse_and_is_locked_while_connected(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root)
            self.assertEqual(app.chosen_break_mode(),'auto')
            self.assertFalse(app.advanced_panel.grid_info())
            app.advanced.invoke();self.assertTrue(app.advanced_panel.grid_info())
            self.assertEqual(str(app.break_choice.cget('state')),'readonly')
            self.assertEqual(tuple(app.break_choice.cget('values')),tuple(BREAK_MODES.values()))
            app.break_mode.set(BREAK_MODES['slow-zero']);app.change_break_mode()
            self.assertEqual(app.entry.get(),ENTRY_MANUAL)
            self.assertIn('600',app.status.get())
            app.advanced.invoke();self.assertFalse(app.advanced_panel.grid_info())
            self.assertEqual(app.chosen_break_mode(),'slow-zero')
            with patch('mat_flasher.gui.Service') as service:
                app.start('find')
                self.assertEqual(service.return_value.submit.call_args.kwargs['break_mode'],'slow-zero')
                self.assertIsNotNone(service.return_value.submit.call_args.kwargs['entry'])
            app.events.put(('entry',None))
            app.poll()
            self.assertEqual(app.entry_dialog.title(),'Power-cycle the board')
            self.assertIn('power',app.entry_message);self.assertIn('RESET',app.entry_message)
            app.dismiss_entry(True)
            app.busy=False;app.connected=True;app.controls()
            self.assertEqual(str(app.break_choice.cget('state')),'disabled')
            app.advanced.invoke();self.assertTrue(app.advanced_panel.grid_info())
            self.assertEqual(str(app.break_choice.cget('state')),'disabled')
            app.connected=False;app.controls()
            self.assertEqual(app.chosen_break_mode(),'slow-zero')
            self.assertEqual(str(app.break_choice.cget('state')),'readonly')
            app.break_mode.set(BREAK_MODES['native']);app.change_break_mode()
            self.assertEqual(app.entry.get(),ENTRY_MANUAL)
            app.advanced.invoke();app.advanced.invoke()
            self.assertEqual(app.chosen_break_mode(),'native')
        finally:root.destroy()

    def test_auto_entry_requests_external_reset_without_claiming_detected_mode(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root)
            with patch('mat_flasher.gui.Service') as service:
                app.start('find')
                args=service.return_value.submit.call_args.kwargs
                self.assertEqual(args['break_mode'],'auto')
                self.assertIsNotNone(args['entry']);self.assertFalse(args['reset_dtr'])
            app.events.put(('entry',None))
            app.poll()
            self.assertEqual(app.entry_dialog.title(),'Power-cycle the board')
            self.assertIn('power',app.entry_message);self.assertIn('RESET',app.entry_message)
            self.assertNotIn('300 baud',app.entry_message)
            app.dismiss_entry(True)
            self.assertEqual(app.chosen_break_mode(),'auto')
            self.assertTrue(app.entry_ready.is_set())
        finally:root.destroy()

    def test_entry_health_failure_does_not_wait_for_user_ok(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);calls=[]
            def check():
                calls.append(True)
                if len(calls)>1:raise RuntimeError('BREAK interval exceeded 200 ms')
            with self.assertRaisesRegex(RuntimeError,'200 ms'):app.wait_for_reset(check)
            self.assertFalse(app.entry_ready.is_set());self.assertEqual(len(calls),2)
        finally:root.destroy()

    def test_entry_dialog_does_not_block_failure_events_or_leave_ok_active(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root);app.busy=True;app.events.put(('entry',None));app.poll()
            dialog=app.entry_dialog;self.assertIsNotNone(dialog)
            app.events.put(('done',('find',None,'BREAK interval exceeded 200 ms')))
            with patch('mat_flasher.gui.messagebox.showerror') as error:app.poll()
            self.assertIsNone(app.entry_dialog);self.assertFalse(dialog.winfo_exists())
            self.assertFalse(app.busy);self.assertFalse(app.entry_ready.is_set())
            self.assertIn('200 ms',app.log.get('1.0','end'));error.assert_called_once()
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
            self.assertIn('bootloader is held',app.status.get())
        finally:root.destroy()

    def test_error_status_follows_actual_connection_state(self):
        root=tk.Tk();root.withdraw()
        try:
            app=App(root)
            with patch('mat_flasher.gui.messagebox.showerror'):
                for connected,expected in ((False,'Connection closed'),(True,'Connection retained')):
                    app.connected=connected;app.busy=True
                    app.done('find',None,'BREAK verification failed')
                    self.assertIn(expected,app.status.get())
                    self.assertEqual(str(app.port_choice.cget('state')),'disabled' if connected else 'readonly')
        finally:root.destroy()
