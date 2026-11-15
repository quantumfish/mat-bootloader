import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from . import __version__
from .protocol import DEVICES, CLOCK_LABELS, allowed_clocks, allowed_bauds, load_image, validate_baud
from .maintenance import Service
from .transport import serial_ports, validate_port

TRANSPORTS={"cntr440":"CNTR440 / RS-485","serial":"USB-UART / RS-232 (BREAK)"}
ENTRY_ACTIVE="Загрузчик уже активен"
ENTRY_MANUAL="RESET / питание с BREAK"
ENTRY_DTR="Arduino USB: DTR + BREAK"


class App:
    def __init__(self,root):
        self.root=root; self.events=queue.Queue(); self.worker=None; self.service=None
        self.cancel=threading.Event(); self.entry_ready=threading.Event()
        self.nodes=[]; self.operation=None; self.busy=False; self.connected=False; self.closing=False
        self.file=tk.StringVar(); self.baud=tk.StringVar(value='115200')
        self.mcu=tk.StringVar(value=DEVICES['atmega8l'].label)
        self.clock=tk.StringVar(value=CLOCK_LABELS[7372800])
        self.transport=tk.StringVar(value=TRANSPORTS['cntr440']); self.port=tk.StringVar()
        self.entry=tk.StringVar(value=ENTRY_MANUAL)
        self.status=tk.StringVar(value='Нажмите «Найти платы», затем перезапустите питание по подсказке окна.')
        self.result=tk.StringVar()
        root.title(f'MAT App Flasher {__version__} — UART')
        root.geometry('880x890'); root.minsize(780,730)
        root.option_add('*Font','{Segoe UI} 11')
        outer=ttk.Frame(root,padding=16); outer.pack(fill='both',expand=True)
        outer.columnconfigure(1,weight=1); outer.rowconfigure(12,weight=1)
        ttk.Label(outer,text='Приложение').grid(row=0,column=0,sticky='w',pady=6)
        self.path=ttk.Entry(outer,textvariable=self.file,state='readonly')
        self.path.grid(row=0,column=1,sticky='ew',padx=10)
        self.open=ttk.Button(outer,text='Открыть…',command=self.open_file)
        self.open.grid(row=0,column=2)
        ttk.Label(outer,text='Микроконтроллер').grid(row=1,column=0,sticky='w',pady=6)
        self.mcu_choice=ttk.Combobox(outer,textvariable=self.mcu,
            values=[target.label for target in DEVICES.values()],state='readonly',width=26)
        self.mcu_choice.grid(row=1,column=1,sticky='w',padx=10)
        self.mcu_choice.bind('<<ComboboxSelected>>',self.change_mcu)
        ttk.Label(outer,text='Частота тактирования').grid(row=2,column=0,sticky='w',pady=6)
        self.clock_choice=ttk.Combobox(outer,textvariable=self.clock,
            values=[CLOCK_LABELS[hz] for hz in allowed_clocks()],state='readonly',width=39)
        self.clock_choice.grid(row=2,column=1,sticky='w',padx=10)
        self.clock_choice.bind('<<ComboboxSelected>>',self.change_clock)
        ttk.Label(outer,text='Подключение').grid(row=3,column=0,sticky='w',pady=6)
        self.transport_choice=ttk.Combobox(outer,textvariable=self.transport,values=list(TRANSPORTS.values()),state='readonly',width=26)
        self.transport_choice.grid(row=3,column=1,columnspan=2,sticky='w',padx=10)
        self.transport_choice.bind('<<ComboboxSelected>>',self.change_transport)
        ttk.Label(outer,text='COM-порт').grid(row=4,column=0,sticky='w',pady=6)
        self.port_choice=ttk.Combobox(outer,textvariable=self.port,state='disabled',width=26)
        self.port_choice.grid(row=4,column=1,sticky='w',padx=10)
        self.refresh=ttk.Button(outer,text='Обновить',command=self.refresh_ports,state='disabled')
        self.refresh.grid(row=4,column=2)
        ttk.Label(outer,text='Скорость загрузчика').grid(row=5,column=0,sticky='w',pady=6)
        self.speed=ttk.Combobox(outer,textvariable=self.baud,values=allowed_bauds(7372800),state='readonly',width=14)
        self.speed.grid(row=5,column=1,sticky='w',padx=10)
        self.find=ttk.Button(outer,text='Найти платы',command=lambda:self.start('find'))
        self.find.grid(row=5,column=2)
        ttk.Label(outer,text='Вход в загрузчик').grid(row=6,column=0,sticky='w',pady=6)
        self.entry_choice=ttk.Combobox(outer,textvariable=self.entry,values=[ENTRY_ACTIVE,ENTRY_MANUAL],state='readonly')
        self.entry_choice.grid(row=6,column=1,columnspan=2,sticky='ew',padx=(10,0))
        ttk.Label(outer,text='Плата').grid(row=7,column=0,sticky='w',pady=6)
        self.targets=ttk.Combobox(outer,state='readonly')
        self.targets.grid(row=7,column=1,columnspan=2,sticky='ew',padx=(10,0))
        self.targets.bind('<<ComboboxSelected>>',self.select_target)
        buttons=ttk.Frame(outer); buttons.grid(row=8,column=0,columnspan=3,sticky='w',pady=14)
        self.program=ttk.Button(buttons,text='Прошить и проверить',command=lambda:self.start('program'))
        self.program.pack(side='left')
        self.verify=ttk.Button(buttons,text='Проверить',command=lambda:self.start('verify'))
        self.verify.pack(side='left',padx=10)
        self.release=ttk.Button(buttons,text='Запустить приложение',command=lambda:self.start('release'),state='disabled')
        self.release.pack(side='left',padx=(0,10))
        self.stop=ttk.Button(buttons,text='Отмена',command=self.cancel.set,state='disabled')
        self.stop.pack(side='left')
        ttk.Label(outer,textvariable=self.result).grid(row=9,column=0,columnspan=3,sticky='w')
        self.bar=ttk.Progressbar(outer,maximum=100)
        self.bar.grid(row=10,column=0,columnspan=3,sticky='ew',pady=8)
        ttk.Label(outer,textvariable=self.status,wraplength=800).grid(row=11,column=0,columnspan=3,sticky='w',pady=(0,10))
        self.log=tk.Text(outer,height=16,wrap='word',state='disabled')
        self.log.grid(row=12,column=0,columnspan=3,sticky='nsew')
        ttk.Label(outer,text='Выбранная плата мигает. После поиска, Program и Verify загрузчик остаётся активным.\n«Запустить приложение» или закрытие окна освобождает соединение.',wraplength=800).grid(row=13,column=0,columnspan=3,sticky='w',pady=(12,0))
        self.controls()
        root.protocol('WM_DELETE_WINDOW',self.close); root.after(60,self.poll)

    def log_line(self,text):
        self.log.configure(state='normal'); self.log.insert('end',text+'\n')
        self.log.see('end'); self.log.configure(state='disabled')

    def controls(self):
        idle=not self.busy and not self.closing
        for widget in (self.open,self.find):
            widget.configure(state='normal' if idle else 'disabled')
        for widget in (self.program,self.verify):
            widget.configure(state='normal' if idle and self.connected and self.nodes else 'disabled')
        self.release.configure(state='normal' if idle and self.connected else 'disabled')
        self.targets.configure(state='readonly' if idle and self.connected and self.nodes else 'disabled')
        for widget in (self.speed,self.entry_choice,self.mcu_choice,self.clock_choice,self.transport_choice):
            widget.configure(state='readonly' if idle and not self.connected else 'disabled')
        ports_enabled=idle and not self.connected and self.transport.get()==TRANSPORTS['serial']
        self.port_choice.configure(state='readonly' if ports_enabled else 'disabled')
        self.refresh.configure(state='normal' if ports_enabled else 'disabled')
        self.stop.configure(state='normal' if self.busy and not self.closing else 'disabled')

    def chosen_transport(self):
        for name,label in TRANSPORTS.items():
            if label==self.transport.get():return name
        raise ValueError('Выберите способ подключения')

    def refresh_ports(self):
        if self.connected or self.busy:return
        try:
            ports=[item['port'] for item in serial_ports()]
            self.port_choice['values']=ports
            if self.port.get() not in ports:self.port.set(ports[0] if len(ports)==1 else '')
        except Exception as exc:
            messagebox.showerror('COM-порты',str(exc),parent=self.root)

    def change_transport(self,event=None):
        serial=self.chosen_transport()=='serial'
        self.entry_choice['values']=[ENTRY_ACTIVE,ENTRY_MANUAL,ENTRY_DTR] if serial else [ENTRY_ACTIVE,ENTRY_MANUAL]
        if not serial and self.entry.get()==ENTRY_DTR:self.entry.set(ENTRY_MANUAL)
        if serial:self.refresh_ports()
        self.result.set(''); self.controls()
        self.status.set('Выберите COM-порт с поддержкой BREAK.' if self.chosen_transport()=='serial' else 'CNTR440 будет найден автоматически.')

    def chosen_mcu(self):
        for name,target in DEVICES.items():
            if target.label==self.mcu.get():return name
        raise ValueError('Выберите поддерживаемый микроконтроллер')

    def change_mcu(self,event=None):
        values=[self.clock_label(hz) for hz in allowed_clocks(self.chosen_mcu())]
        self.clock_choice['values']=values
        if self.clock.get() not in values:self.clock.set(CLOCK_LABELS[7372800])
        self.change_clock()
        self.file.set(''); self.result.set('')
        self.status.set('Выбран '+self.mcu.get()+'. Откройте приложение, собранное для этого MCU.')
        if self.chosen_mcu()=='atmega328pb':
            self.status.set('Выбран ATmega328PB. Нужна сборка приложения для PB; по UART тип кристалла не определяется.')

    def clock_label(self,hz):
        suffix=' (внешний тактовый сигнал)' if hz==20000000 and self.chosen_mcu()=='atmega328pb' else ''
        return CLOCK_LABELS[hz]+suffix

    def chosen_clock(self):
        for hz in allowed_clocks(self.chosen_mcu()):
            if self.clock_label(hz)==self.clock.get():return hz
        raise ValueError('Выберите допустимую частоту тактирования')

    def change_clock(self,event=None):
        rates=allowed_bauds(self.chosen_clock());self.speed['values']=rates
        if self.baud.get() not in tuple(map(str,rates)):
            self.baud.set(str(115200 if 115200 in rates else rates[0]))
        self.file.set('');self.result.set('')
        self.status.set('Частота выбрана вручную; приложение должно быть собрано для той же частоты.')
        if self.chosen_mcu()=='atmega328pb' and self.chosen_clock()==20000000:
            self.status.set('ATmega328PB: 20 MHz требует внешнего тактового сигнала, не кварца. Источник по UART не измеряется.')

    def open_file(self):
        path=filedialog.askopenfilename(title='Приложение '+self.mcu.get(),filetypes=[('AVR firmware','*.hex *.bin'),('Все файлы','*.*')])
        if path:
            try: load_image(path,self.chosen_mcu())
            except Exception as exc:
                messagebox.showerror('Образ не принят',str(exc),parent=self.root); return
            self.file.set(path); self.result.set('')

    def wait_for_reset(self):
        self.entry_ready.clear(); self.events.put(('entry',None))
        while not self.entry_ready.wait(.05):
            if self.cancel.is_set(): raise RuntimeError('Вход отменён')
        if self.cancel.is_set(): raise RuntimeError('Вход отменён')

    def select_target(self,event=None):
        self.start('select')

    def start(self,operation):
        if self.busy or self.closing: return
        identity=None
        try:
            transport=self.chosen_transport(); port=validate_port(self.port.get()) if transport=='serial' else None
            cpu_hz=self.chosen_clock();validate_baud(int(self.baud.get()),self.chosen_mcu(),cpu_hz)
        except ValueError as exc:
            messagebox.showerror('Подключение',str(exc),parent=self.root); return
        if operation in ('program','verify','select'):
            selected=self.targets.current()
            if not self.connected or not 0<=selected<len(self.nodes):
                messagebox.showinfo('Плата','Сначала найдите и выберите плату.',parent=self.root); return
            if operation!='select' and not self.file.get():
                messagebox.showinfo('Приложение','Откройте HEX/BIN приложения.',parent=self.root); return
            identity=int(self.nodes[selected]['id'],16)
        if operation=='find':
            self.nodes=[]; self.targets['values']=[]; self.targets.set('')
        self.busy=True; self.operation=operation
        if operation!='select': self.result.set(''); self.bar['value']=0
        self.status.set('Операция выполняется…'); self.controls()
        if self.service is None:
            self.service=Service(self.events,self.cancel); self.worker=self.service.thread
        self.service.submit(operation,identity=identity,image_path=self.file.get(),baud=int(self.baud.get()),
            entry=self.wait_for_reset if self.entry.get()==ENTRY_MANUAL else None,mcu=self.chosen_mcu(),transport=transport,port=port,
            reset_dtr=self.entry.get()==ENTRY_DTR,cpu_hz=cpu_hz)

    def poll(self):
        try:
            while True:
                kind,value=self.events.get_nowait()
                if self.closing: continue
                if kind=='entry':
                    self.status.set('BREAK удерживается. Теперь перезапустите питание платы или подайте RESET.')
                    if not messagebox.askokcancel('BREAK удерживается','BREAK уже включён. Теперь:\n\n1. Выключите и включите питание платы или подайте RESET.\n2. После включения платы нажмите OK.\n\nСброс питания ДО этого окна не переводит работающее приложение в загрузчик.\nЕсли программатор тоже питает плату, нужен сброс на всех источниках питания либо RESET.',parent=self.root):
                        self.cancel.set()
                    self.entry_ready.set()
                elif kind=='connection':
                    self.connected=value; self.controls()
                elif kind=='log':
                    self.log_line(value)
                elif kind=='progress':
                    stage,current,total=value; self.status.set(f'{stage}: {current}/{total}')
                    phase={'Чтение Flash':(0,15),'Повторное чтение резервной копии':(15,15),'Запись и проверка страниц':(30,50),'Итоговая проверка всей Flash':(80,18)}
                    base,weight=phase.get(stage,(0,90)) if self.operation=='program' else (0,99)
                    self.bar['value']=min(99,base+weight*current/max(1,total))
                elif kind=='fault':
                    self.nodes=[]; self.targets['values']=[]; self.targets.set(''); self.controls()
                    self.status.set('Индикация остановлена. Повторите поиск; загрузчик удерживается, пока соединение исправно.')
                    self.log_line(value)
                elif kind=='done':
                    self.done(*value)
        except queue.Empty: pass
        if self.closing and (self.service is None or self.service.closed.is_set()):
            self.root.destroy(); return
        self.root.after(60,self.poll)

    def done(self,operation,result,error):
        self.busy=False; self.controls()
        if error:
            self.status.set('Операция остановлена. Соединение не освобождается; автоматического повтора/отката нет.')
            self.log_line(error); messagebox.showerror('MAT App Flasher',error,parent=self.root); return
        if operation=='find':
            self.nodes=result
            self.targets['values']=[f"ID {x['id']}  •  EEPROM[0]: {x['address']}  •  {x['profile']['mcu']}" for x in result]
            self.controls()
            if result:
                self.targets.current(0); self.select_target()
            else:
                self.status.set('Платы не найдены. BREAK удерживается: перезапустите плату и повторите поиск.')
                self.log_line('Соединение сохраняется. Если ISP тоже питает плату, выключения одного источника недостаточно для сброса.')
        elif operation=='select':
            suffix='LED мигает' if result['profile']['led_enabled'] else 'LED отключён в профиле'
            self.status.set(f"ID {result['id']} выбран; {suffix}. Загрузчик ожидает.")
        elif operation=='release':
            self.nodes=[]; self.targets['values']=[]; self.targets.set(''); self.controls()
            self.status.set('Соединение освобождено. Приложение запускается по watchdog загрузчика.')
        else:
            self.bar['value']=100
            self.status.set('Приложение записано и проверено; загрузчик ожидает.' if operation=='program' else 'Приложение совпадает с образом; загрузчик ожидает.')
            identity=result['id'] if operation=='program' else result['info']['id']
            self.result.set(f'ID: {identity} — '+('записано и проверено' if operation=='program' else 'проверено'))

    def close(self):
        if self.closing: return
        self.closing=True; self.cancel.set(); self.entry_ready.set(); self.controls()
        self.status.set('Завершение текущей команды и освобождение соединения…')
        if self.service: self.service.close()


def main():
    root=tk.Tk(); App(root); root.mainloop()
