import queue
import os
from datetime import datetime
from pathlib import Path
import uuid
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from . import __version__
from .protocol import DEVICES, CLOCK_LABELS, allowed_clocks, allowed_bauds, load_image, parse_baud, baud_candidates
from .maintenance import Service
from .transport import serial_ports, validate_port, Cancelled
from .workflow import validate_break_mode
from .identify import select_profile,profile_choices
from .batch import matching_targets

BREAK_MODES={"auto":"Automatic","native":"Native BREAK","slow-zero":"600-baud zero stream"}
ENTRY_ACTIVE="Bootloader already active"
ENTRY_MANUAL="RESET / power cycle with BREAK"
ENTRY_RESET="Hardware RESET with BREAK"
ENTRY_DTR="Arduino USB: DTR + BREAK"
ALL_USB_PORTS='All USB-COM adapters'


class App:
    def __init__(self,root,log_path=None):
        self.root=root; self.events=queue.Queue(); self.worker=None; self.service=None
        self.cancel=threading.Event(); self.entry_ready=threading.Event()
        self.nodes=[]; self.operation=None; self.busy=False; self.connected=False; self.closing=False
        self.confirmed_selection=None
        self.entry_dialog=None;self.entry_message=None;self.log_path=log_path
        self.file=tk.StringVar(); self.baud=tk.StringVar(value='Auto')
        self.mcu=tk.StringVar(value=DEVICES['atmega8l'].label)
        self.clock=tk.StringVar(value=CLOCK_LABELS[7372800])
        self.port=tk.StringVar(); self.port_names={}
        self.break_mode=tk.StringVar(value=BREAK_MODES['auto']); self.advanced_visible=False
        self.entry=tk.StringVar(value=ENTRY_RESET)
        self.status=tk.StringVar(value='Select a COM port and click Find boards.')
        self.result=tk.StringVar()
        self.hint=tk.StringVar()
        root.title(f'MAT App Flasher {__version__} — UART')
        root.geometry('880x890'); root.minsize(780,730)
        root.option_add('*Font','{Segoe UI} 11')
        outer=ttk.Frame(root,padding=16); outer.pack(fill='both',expand=True)
        outer.columnconfigure(1,weight=1); outer.rowconfigure(12,weight=1)
        ttk.Label(outer,text='Application').grid(row=0,column=0,sticky='w',pady=6)
        self.path=ttk.Entry(outer,textvariable=self.file,state='readonly')
        self.path.grid(row=0,column=1,sticky='ew',padx=10)
        self.open=ttk.Button(outer,text='Open...',command=self.open_file)
        self.open.grid(row=0,column=2)
        ttk.Label(outer,text='MCU').grid(row=1,column=0,sticky='w',pady=6)
        self.mcu_choice=ttk.Combobox(outer,textvariable=self.mcu,
            values=[target.label for target in DEVICES.values()],state='readonly',width=26)
        self.mcu_choice.grid(row=1,column=1,sticky='w',padx=10)
        self.mcu_choice.bind('<<ComboboxSelected>>',self.change_mcu)
        ttk.Label(outer,text='CPU frequency').grid(row=2,column=0,sticky='w',pady=6)
        self.clock_choice=ttk.Combobox(outer,textvariable=self.clock,
            values=[CLOCK_LABELS[hz] for hz in allowed_clocks()],state='readonly',width=39)
        self.clock_choice.grid(row=2,column=1,sticky='w',padx=10)
        self.clock_choice.bind('<<ComboboxSelected>>',self.change_clock)
        ttk.Label(outer,text='COM port').grid(row=3,column=0,sticky='w',pady=6)
        self.port_choice=ttk.Combobox(outer,textvariable=self.port,state='readonly',width=48)
        self.port_choice.grid(row=3,column=1,sticky='ew',padx=10)
        self.refresh=ttk.Button(outer,text='Refresh',command=self.refresh_ports)
        self.refresh.grid(row=3,column=2)
        ttk.Label(outer,text='Bootloader baud').grid(row=4,column=0,sticky='w',pady=6)
        speed_controls=ttk.Frame(outer); speed_controls.grid(row=4,column=1,sticky='w',padx=10)
        self.speed=ttk.Combobox(speed_controls,textvariable=self.baud,values=('Auto',*allowed_bauds(7372800)),state='readonly',width=14)
        self.speed.pack(side='left')
        self.advanced=ttk.Button(speed_controls,text='Advanced...',command=self.toggle_advanced)
        self.advanced.pack(side='left',padx=(16,0))
        self.find=ttk.Button(outer,text='Find boards',command=lambda:self.start('find'))
        self.find.grid(row=4,column=2)
        ttk.Label(outer,text='Bootloader entry').grid(row=5,column=0,sticky='w',pady=6)
        self.entry_choice=ttk.Combobox(outer,textvariable=self.entry,values=[ENTRY_ACTIVE,ENTRY_RESET,ENTRY_DTR],state='readonly')
        self.entry_choice.grid(row=5,column=1,columnspan=2,sticky='ew',padx=(10,0))
        self.advanced_panel=ttk.Frame(outer,padding=(0,4))
        self.advanced_panel.grid(row=6,column=0,columnspan=3,sticky='ew')
        self.break_label=ttk.Label(self.advanced_panel,text='BREAK mode')
        self.break_label.grid(row=0,column=0,sticky='w',pady=6)
        self.break_choice=ttk.Combobox(self.advanced_panel,textvariable=self.break_mode,values=list(BREAK_MODES.values()),state='readonly',width=31)
        self.break_choice.grid(row=0,column=1,sticky='w',padx=10)
        self.break_choice.bind('<<ComboboxSelected>>',self.change_break_mode)
        self.advanced_panel.grid_remove()
        ttk.Label(outer,text='Board').grid(row=7,column=0,sticky='w',pady=6)
        self.targets=ttk.Combobox(outer,state='readonly')
        self.targets.grid(row=7,column=1,columnspan=2,sticky='ew',padx=(10,0))
        self.targets.bind('<<ComboboxSelected>>',self.select_target)
        buttons=ttk.Frame(outer); buttons.grid(row=8,column=0,columnspan=3,sticky='w',pady=14)
        self.program=ttk.Button(buttons,text='Program and verify',command=lambda:self.start('program'))
        self.program.pack(side='left')
        self.verify=ttk.Button(buttons,text='Verify',command=lambda:self.start('verify'))
        self.verify.pack(side='left',padx=10)
        self.batch=ttk.Button(buttons,text='Program matching boards...',command=lambda:self.start('program_all'),state='disabled')
        self.batch.pack(side='left',padx=(0,10))
        self.stop=ttk.Button(buttons,text='Disconnect',command=self.cancel_or_disconnect,state='disabled')
        self.stop.pack(side='left')
        self.release=self.stop
        ttk.Label(outer,textvariable=self.result).grid(row=9,column=0,columnspan=3,sticky='w')
        self.bar=ttk.Progressbar(outer,maximum=100)
        self.bar.grid(row=10,column=0,columnspan=3,sticky='ew',pady=8)
        ttk.Label(outer,textvariable=self.status,wraplength=800).grid(row=11,column=0,columnspan=3,sticky='w',pady=(0,10))
        self.log=tk.Text(outer,height=16,wrap='word',state='disabled')
        self.log.grid(row=12,column=0,columnspan=3,sticky='nsew')
        ttk.Label(outer,textvariable=self.hint,wraplength=800).grid(row=13,column=0,columnspan=3,sticky='w',pady=(12,0))
        self.refresh_entry_modes(); self.refresh_ports(); self.controls()
        root.protocol('WM_DELETE_WINDOW',self.close); root.after(60,self.poll)

    def log_line(self,text):
        self.log.configure(state='normal'); self.log.insert('end',text+'\n')
        self.log.see('end'); self.log.configure(state='disabled')
        if self.log_path:
            try:
                self.log_path.parent.mkdir(parents=True,exist_ok=True)
                with self.log_path.open('a',encoding='utf-8') as file:
                    file.write(datetime.now().isoformat(timespec='milliseconds')+' '+text+'\n')
            except OSError:self.log_path=None

    def controls(self):
        idle=not self.busy and not self.closing
        for widget in (self.open,self.find):
            widget.configure(state='normal' if idle else 'disabled')
        for widget in (self.program,self.verify):
            widget.configure(state='normal' if idle and self.connected and self.selection_valid() and
                             self.confirmed_selection==self.selection_key() else 'disabled')
        self.batch.configure(state='normal' if idle and self.connected and self.batch_targets() else 'disabled')
        self.targets.configure(state='readonly' if idle and self.connected and self.nodes else 'disabled')
        for widget in (self.speed,self.entry_choice):
            widget.configure(state='readonly' if idle and not self.connected else 'disabled')
        for widget in (self.mcu_choice,self.clock_choice):
            widget.configure(state='readonly' if idle else 'disabled')
        ports_enabled=idle and not self.connected
        self.port_choice.configure(state='readonly' if ports_enabled else 'disabled')
        self.refresh.configure(state='normal' if ports_enabled else 'disabled')
        self.break_choice.configure(state='readonly' if ports_enabled else 'disabled')
        self.advanced.configure(state='disabled' if self.closing else 'normal')
        self.stop.configure(text='Cancel' if self.busy else 'Disconnect',
                            state='normal' if (self.busy or self.connected) and not self.closing else 'disabled')
        text='Bootloaders remain active after Find, Program and Verify. Disconnect releases them and starts the applications.'
        index=self.targets.current()
        if self.confirmed_selection and self.confirmed_selection==self.selection_key() and 0<=index<len(self.nodes):
            text=('The selected board LED blinks. ' if self.nodes[index]['profile'].get('led_enabled') else
                  'No LED is configured on the selected board. ')+text
        self.hint.set(text)

    def batch_targets(self):
        return matching_targets(self.nodes,self.chosen_mcu(),self.chosen_clock())

    def cancel_or_disconnect(self):
        if self.busy:
            self.cancel.set();self.dismiss_entry(False)
        elif self.connected:self.start('release')

    def selection_valid(self):
        index=self.targets.current()
        if not 0<=index<len(self.nodes):return False
        node=self.nodes[index]
        return ('compatible_profiles' not in node or
                select_profile(node,self.chosen_mcu(),self.chosen_clock()) is not None)

    def selection_key(self):
        index=self.targets.current()
        if not 0<=index<len(self.nodes):return None
        node=self.nodes[index]
        return (node.get('port'),node['id'],self.chosen_mcu(),self.chosen_clock())

    def toggle_advanced(self):
        self.advanced_visible=not self.advanced_visible
        if self.advanced_visible:self.advanced_panel.grid()
        else:self.advanced_panel.grid_remove()
        self.advanced.configure(text='Hide advanced' if self.advanced_visible else 'Advanced...')

    def chosen_port(self):
        port=self.port_names.get(self.port.get())
        if port is None:raise ValueError('Select a COM port from the list.')
        return port if port=='auto' else validate_port(port)

    def chosen_break_mode(self):
        for name,label in BREAK_MODES.items():
            if label==self.break_mode.get():return name
        raise ValueError('Select a BREAK mode')

    def refresh_ports(self):
        if self.connected or self.busy or self.closing:return
        try:
            selected=self.port_names.get(self.port.get())
            ports={}; usb_ports=[]
            for item in serial_ports():
                port=validate_port(item['port'])
                description=(item.get('description') or '').strip()
                label=f'{port} — {description}' if description and description!=port else port
                ports[label]=port
                if item.get('usb') is True:usb_ports.append(label)
            if usb_ports:ports={ALL_USB_PORTS:'auto',**ports}
            self.port_names=ports
            self.port_choice['values']=list(ports)
            current=next((label for label,port in ports.items() if port==selected),'')
            automatic=usb_ports[0] if len(usb_ports)==1 else ALL_USB_PORTS if usb_ports else (next(iter(ports)) if len(ports)==1 else '')
            self.port.set(current or automatic)
            if self.port.get():self.status.set(f'Selected {self.port.get()}. Click Find boards.')
            elif ports:self.status.set('Several COM ports found. Select an adapter and click Find boards.')
            else:self.status.set('No COM ports found. Connect an adapter and click Refresh.')
        except Exception as exc:
            messagebox.showerror('COM ports',str(exc),parent=self.root)

    def refresh_entry_modes(self):
        self.entry_choice['values']=[ENTRY_ACTIVE,ENTRY_MANUAL,ENTRY_DTR]
        if self.entry.get()==ENTRY_RESET:self.entry.set(ENTRY_MANUAL)

    def change_break_mode(self,event=None):
        self.refresh_entry_modes();self.result.set('');self.controls()
        mode=self.chosen_break_mode()
        self.status.set('BREAK mode will be checked against the board response.' if mode=='auto' else
                        '600-baud entry: start discovery, then power-cycle the board.'
                        if mode=='slow-zero' else 'Native BREAK selected.')

    def chosen_mcu(self):
        for name,target in DEVICES.items():
            if target.label==self.mcu.get():return name
        raise ValueError('Select a supported MCU')

    def change_mcu(self,event=None):
        values=[self.clock_label(hz) for hz in allowed_clocks(self.chosen_mcu())]
        self.clock_choice['values']=values
        if self.clock.get() not in values:self.clock.set(CLOCK_LABELS[7372800])
        self.change_clock()
        self.file.set(''); self.result.set('')
        self.status.set('Selected '+self.mcu.get()+'. Open an application built for this MCU.')
        if self.chosen_mcu()=='atmega328pb':
            self.status.set('Selected ATmega328PB. Use an application built for PB; UART cannot identify the silicon variant.')

    def clock_label(self,hz):
        suffix=' (external clock input)' if hz==20000000 and self.chosen_mcu()=='atmega328pb' else ''
        return CLOCK_LABELS[hz]+suffix

    def chosen_clock(self):
        for hz in allowed_clocks(self.chosen_mcu()):
            if self.clock_label(hz)==self.clock.get():return hz
        raise ValueError('Select a supported CPU frequency')

    def change_clock(self,event=None):
        rates=allowed_bauds(self.chosen_clock());self.speed['values']=('Auto',*rates)
        if self.baud.get() not in ('Auto',*map(str,rates)):
            self.baud.set('Auto')
        self.file.set('');self.result.set('')
        self.status.set('The application must be built for the selected CPU frequency.')
        if self.chosen_mcu()=='atmega328pb' and self.chosen_clock()==20000000:
            self.status.set('ATmega328PB: 20 MHz requires an external clock signal. UART does not measure the clock source.')
        if self.connected and self.nodes:self.select_target()
        else:self.controls()

    def open_file(self):
        path=filedialog.askopenfilename(title='Application '+self.mcu.get(),filetypes=[('AVR firmware','*.hex *.bin'),('All files','*.*')])
        if path:
            try: load_image(path,self.chosen_mcu())
            except Exception as exc:
                messagebox.showerror('Invalid application image',str(exc),parent=self.root); return
            self.file.set(path); self.result.set('')

    def wait_for_reset(self,check=lambda:None):
        check()
        self.entry_ready.clear(); self.events.put(('entry',None))
        while not self.entry_ready.wait(.05):
            if self.cancel.is_set(): raise Cancelled('Entry cancelled')
            check()
        if self.cancel.is_set(): raise Cancelled('Entry cancelled')
        check()

    def dismiss_entry(self,confirmed=None):
        if self.entry_dialog is not None:
            self.entry_dialog.destroy();self.entry_dialog=None
        if confirmed is not None:
            if not confirmed:self.cancel.set()
            self.entry_ready.set()

    def show_entry(self):
        signal='BREAK' if self.chosen_break_mode()=='native' else '600-baud zero stream'
        self.status.set(signal+' is active. Power-cycle or RESET the board.')
        self.dismiss_entry()
        self.entry_dialog=dialog=tk.Toplevel(self.root)
        dialog.title('Power-cycle the board');dialog.transient(self.root)
        self.entry_message=(signal+' is active.\n\n1. Power-cycle or RESET the board.\n2. Click OK after the board restarts.\n\nKeep the USB adapter connected and powered.')
        ttk.Label(dialog,text=self.entry_message,wraplength=480,padding=20).pack()
        buttons=ttk.Frame(dialog,padding=(20,0,20,16));buttons.pack(fill='x')
        ttk.Button(buttons,text='OK',command=lambda:self.dismiss_entry(True)).pack(side='left')
        ttk.Button(buttons,text='Cancel',command=lambda:self.dismiss_entry(False)).pack(side='right')
        dialog.protocol('WM_DELETE_WINDOW',lambda:self.dismiss_entry(False))
        dialog.grab_set()

    def select_target(self,event=None):
        self.start('select')

    def start(self,operation):
        if self.busy or self.closing: return
        identity=None;board_port=None;targets=None
        try:
            port=self.chosen_port()
            break_mode=self.chosen_break_mode();validate_break_mode('serial',break_mode)
            cpu_hz=self.chosen_clock();baud=parse_baud(self.baud.get())
            baud_candidates(baud,self.chosen_mcu(),cpu_hz)
        except ValueError as exc:
            messagebox.showerror('Connection',str(exc),parent=self.root); return
        if operation=='program_all':
            targets=self.batch_targets()
            if not self.connected or not targets:
                messagebox.showinfo('Batch','Find compatible boards first.',parent=self.root);return
            try:load_image(self.file.get(),self.chosen_mcu())
            except Exception as exc:messagebox.showerror('Application image',str(exc),parent=self.root);return
            listing='\n'.join(f"{t['port']}  ID {t['id']}  ({t['baud']} baud)" for t in targets)
            if not messagebox.askokcancel('Program matching boards',
                f"Program and verify {len(targets)} board(s) for {self.mcu.get()} / {cpu_hz/1000000:g} MHz?\n\n{listing}\n\n"
                'Application Flash will be replaced. Each board is verified before the next starts. The batch stops on the first error.',parent=self.root):return
        if operation in ('program','verify','select'):
            selected=self.targets.current()
            if not self.connected or not 0<=selected<len(self.nodes):
                messagebox.showinfo('Board','Find and select a board first.',parent=self.root); return
            if operation!='select' and not self.file.get():
                messagebox.showinfo('Application','Open an application HEX/BIN file.',parent=self.root); return
            identity=int(self.nodes[selected]['id'],16)
            board_port=self.nodes[selected].get('port',port)
            if operation in ('program','verify') and not self.selection_valid():
                messagebox.showerror('Board settings','Choose settings matching the detected board: '+profile_choices(self.nodes[selected]),parent=self.root);return
        if operation=='find':
            self.nodes=[]; self.targets['values']=[]; self.targets.set('')
        if operation in ('find','select','release','program_all'):self.confirmed_selection=None
        self.busy=True; self.operation=operation
        if operation!='select': self.result.set(''); self.bar['value']=0
        self.status.set('Checking connection...' if operation=='find' and break_mode=='auto' and not self.connected else 'Working...')
        self.controls()
        if self.service is None:
            self.service=Service(self.events,self.cancel); self.worker=self.service.thread
        arguments=dict(identity=identity,image_path=self.file.get(),baud=baud,
            entry=self.wait_for_reset if self.entry.get() in (ENTRY_MANUAL,ENTRY_RESET) else None,mcu=self.chosen_mcu(),transport='serial',port=port,
            reset_dtr=self.entry.get()==ENTRY_DTR,cpu_hz=cpu_hz,break_mode=break_mode,board_port=board_port,entry_guarded=True)
        if targets is not None:arguments['targets']=targets
        self.service.submit(operation,**arguments)

    def poll(self):
        try:
            while True:
                kind,value=self.events.get_nowait()
                if self.closing: continue
                if kind=='entry':
                    self.show_entry()
                elif kind=='connection':
                    self.connected=value; self.controls()
                elif kind=='log':
                    self.log_line(value)
                elif kind=='progress':
                    stage,current,total=value; self.status.set(f'{stage}: {current}/{total}')
                    phase={'Reading Flash':(0,15),'Checking backup again':(15,15),'Programming and verifying pages':(30,50),'Final full Flash verification':(80,18)}
                    base,weight=phase.get(stage,(0,90)) if self.operation=='program' else (0,99)
                    self.bar['value']=min(99,base+weight*current/max(1,total))
                elif kind=='fault':
                    self.confirmed_selection=None; self.controls()
                    self.status.set('Indication stopped. Select the board again to check the connection; discovered boards are retained.')
                    self.log_line(value)
                elif kind=='done':
                    self.done(*value)
        except queue.Empty: pass
        if self.closing and (self.service is None or self.service.closed.is_set()):
            self.root.destroy(); return
        self.root.after(60,self.poll)

    def done(self,operation,result,error):
        self.dismiss_entry()
        self.busy=False; self.controls()
        if error:
            if self.cancel.is_set():
                self.confirmed_selection=None
                if not self.connected:
                    self.nodes=[];self.targets['values']=[];self.targets.set('')
                self.controls();self.log_line(error)
                self.status.set('Cancelled. '+('Click Disconnect to release the boards.' if self.connected else
                    'Connection closed. If programming was interrupted, repeat Program to restore the application.'))
                return
            self.status.set('Operation stopped. '+
                            ('Connection retained; no automatic retry or rollback.' if self.connected else
                             'Connection closed. Repeat discovery; no automatic retry or rollback.'))
            self.log_line(error)
            details=error+(f'\n\nLog: {self.log_path}' if self.log_path else '')
            messagebox.showerror('MAT App Flasher',details,parent=self.root); return
        if operation=='find':
            self.nodes=result
            self.targets['values']=[f"{x.get('port','')}  •  ID {x['id']}  •  {x['baud']} baud  •  {profile_choices(x)}" for x in result]
            self.controls()
            if result:
                self.targets.current(0); self.select_target()
            else:
                self.status.set('No boards found. Reset the board under BREAK and repeat discovery.')
                self.log_line('If ISP also powers the board, disconnecting only one supply does not reset it.')
        elif operation=='select':
            selected=self.targets.current()
            if 0<=selected<len(self.nodes):self.nodes[selected]=result
            self.confirmed_selection=self.selection_key() if result.get('selection_matches',True) else None
            self.controls()
            if result.get('selection_matches') is False:
                self.status.set(f"ID {result['id']} found at {result['baud']} baud. Compatible profiles: {profile_choices(result)}. Choose matching MCU and CPU frequency; loader is held.")
                return
            suffix='LED indication active' if result['profile']['led_enabled'] else 'No LED configured'
            self.status.set(f"ID {result['id']} selected; {result['profile'].get('baud','')} baud; {suffix}. Bootloader is held.")
        elif operation=='release':
            self.confirmed_selection=None
            self.nodes=[]; self.targets['values']=[]; self.targets.set(''); self.controls()
            self.status.set('Connection released. The application starts with watchdog disabled.')
        elif operation=='program_all':
            self.bar['value']=100
            self.result.set(f"{len(result['completed'])} board(s) programmed and verified.")
            self.log_line('Batch report: '+result['job'])
            self.status.set('Batch complete. Bootloaders are held; select a board or Disconnect.')
        else:
            self.bar['value']=100
            self.status.set('Application programmed and verified; bootloader is held.' if operation=='program' else 'Application matches the image; bootloader is held.')
            identity=result['id'] if operation=='program' else result['info']['id']
            self.result.set(f'ID: {identity} — '+('programmed and verified' if operation=='program' else 'verified'))

    def close(self):
        if self.closing: return
        self.dismiss_entry(False)
        self.closing=True; self.cancel.set(); self.entry_ready.set(); self.controls()
        self.status.set('Finishing the current command and releasing the connection...')
        if self.service: self.service.close()


def main():
    path=Path(os.environ['LOCALAPPDATA'])/'MAT/AppFlasher/logs'/f'{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.log'
    root=tk.Tk();app=App(root,path);app.log_line(f'MAT App Flasher {__version__}; session opened.');root.mainloop()
