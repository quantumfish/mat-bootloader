"""A single worker owns COM and keeps the boot group alive between GUI actions."""
from contextlib import ExitStack
import json
import queue
import sys
import threading
import time

from .engine import Session, discover, durable_write, ProtocolError
from .profile import ProfileInspector
from .protocol import device, load_image, validate_baud, resolve_clock
from .transport import HardwareLease, SerialTransport, cntr_state
from .workflow import prepare_transport, transport_label, job_root, validate_entry_mode


class Blinker:
    """LED ON is selected SYNC; OFF is held BREAK for the whole boot group."""
    def __init__(self, io, baud, inspect, clock=time.monotonic,mcu='atmega8l'):
        self.io=io; self.baud=baud; self.inspect=inspect; self.clock=clock
        self.device=device(mcu)
        self.identity=None; self.session=None; self.boot=None
        self.phase='held'; self.deadline=0; self.off_at=0

    def stop(self):
        self.identity=None; self.session=None; self.phase='held'
        self.io.set_break(True)

    def target(self, identity, boot):
        self.stop()
        self.identity=identity; self.boot=boot; self.deadline=self.clock()

    def tick(self):
        if self.identity is None:
            return
        now=self.clock()
        if self.phase=='on':
            if now>=self.off_at:
                self.io.set_break(True); self.phase='held'
                self.deadline=self.clock()+.35
            elif now>=self.deadline:
                self.session.exchange(b'\x30\x20',2)
                self.deadline=self.clock()+.075
        elif now>=self.deadline:
            self.session=Session(self.io,self.identity,self.baud,self.inspect,self.clock,self.device)
            self.session.select()
            # A stale list entry must not silently identify a changed boot image.
            if self.session.read_boot()!=self.boot:
                raise ProtocolError('Загрузчик выбранной платы изменился; повторите поиск.')
            self.phase='on'; self.off_at=self.clock()+.24
            self.deadline=self.clock()+.075


class Connection:
    def __init__(self,cancel,progress,log,notify=lambda *args:None):
        self.cancel=cancel; self.progress=progress; self.log=log; self.notify=notify
        self.stack=None; self.io=None; self.adapter=None; self.inspect=None
        self.baud=None; self.blinker=None; self.nodes={}; self.boots={}
        self.device=device(); self.cpu_hz=None
        self.transport='cntr440'

    @property
    def connected(self):
        return self.io is not None

    def open(self,baud,uid=None,entry=None,mcu='atmega8l',transport='cntr440',port=None,*,reset_dtr=False,cpu_hz=None):
        validate_entry_mode(transport,entry,reset_dtr)
        target=device(mcu);cpu_hz=resolve_clock(cpu_hz,baud,target);validate_baud(baud,target,cpu_hz)
        if self.connected:
            if baud!=self.baud or target!=self.device or cpu_hz!=resolve_clock(self.cpu_hz,self.baud,self.device) or transport!=self.transport or (uid and uid!=self.adapter['uid']) or (port and port!=self.adapter['port']):
                raise RuntimeError('Сначала запустите приложение/освободите соединение для смены MCU, частоты, адаптера или скорости.')
            return
        adapter,state=prepare_transport(transport,port,uid)
        inspect=ProfileInspector(target,cpu_hz)
        stack=ExitStack()
        try:
            stack.enter_context(HardwareLease())
            io=stack.enter_context(SerialTransport(adapter['port'],baud,self.cancel,state['status']['termination'] if state else False))
            # Confirm the selected driver's BREAK support before publishing a live connection.
            io.set_break(True)
            if entry or reset_dtr:
                if reset_dtr:io.reset_dtr()
                else:entry()
                io.pause(.100)
                # Discovery/SELECT will release this held BREAK without a human gap.
            self.stack=stack; self.io=io; self.adapter=adapter; self.baud=baud; self.inspect=inspect; self.device=target
            self.transport=transport; self.cpu_hz=cpu_hz
            self.blinker=Blinker(io,baud,inspect,mcu=target)
            self.log(f"{target.label}, частота {cpu_hz/1000000:g} MHz; {transport_label(adapter)}, {baud} бод; соединение удерживается")
            self.notify('connection',True)
        except BaseException:
            stack.__exit__(*sys.exc_info())
            raise

    def hold(self):
        if self.blinker:
            self.blinker.stop()

    def release(self):
        try:
            if self.io:
                # OFF by BREAK, then release; application starts by the boot WDT.
                self.hold()
        except BaseException:
            if self.stack:self.stack.__exit__(*sys.exc_info())
            raise
        else:
            if self.stack:self.stack.close()
        finally:
            self.stack=None; self.io=None; self.blinker=None
            self.nodes={}; self.boots={}; self.notify('connection',False)

    def select(self,identity):
        if identity not in self.nodes:
            raise RuntimeError('Плата отсутствует в текущем сеансе; повторите поиск.')
        node=self.nodes[identity]
        if node['profile']['led_enabled']:
            self.blinker.target(identity,self.boots[identity])
            self.blinker.tick()
        else:
            self.hold()
        return node

    def execute(self,operation,identity=None,image_path=None,baud=115200,uid=None,entry=None,mcu='atmega8l',transport='cntr440',port=None,*,reset_dtr=False,cpu_hz=None):
        validate_entry_mode(transport,entry,reset_dtr)
        if operation=='release':
            self.release()
            return None
        if self.connected:
            self.hold()
        target=device(mcu)
        if self.connected and target!=self.device:
            raise RuntimeError('Сначала освободите соединение для смены MCU.')
        if self.connected and (transport!=self.transport or (port and port!=self.adapter['port'])):
            raise RuntimeError('Сначала освободите соединение для смены транспорта или COM-порта.')
        image=load_image(image_path,target) if operation in ('program','verify') else None
        self.open(baud,uid,entry,target,transport,port,reset_dtr=reset_dtr,cpu_hz=cpu_hz)
        self.hold()
        try:
            if operation=='select':
                return self.select(identity)
            if operation=='find':
                self.nodes={}; self.boots={}
                for value in discover(self.io,progress=self.progress):
                    info,flash=Session(self.io,value,self.baud,self.inspect,mcu=self.device).probe(self.progress)
                    self.nodes[value]=info; self.boots[value]=flash[self.device.app_size:]
                self.log(f'Найдено плат: {len(self.nodes)}. Загрузчики остаются активны.')
                return list(self.nodes.values())
            if identity not in self.nodes:
                raise RuntimeError('Сначала найдите и выберите плату в этом сеансе.')
            session=Session(self.io,identity,self.baud,self.inspect,mcu=self.device)
            if operation=='program':
                before=cntr_state(self.adapter['uid']) if self.transport=='cntr440' else None
                job,report=session.flash(image,job_root(),str(image_path),self.progress,keep_boot=True,
                                         transport_metadata={**self.adapter,'transport':self.transport,'baud':self.baud,'cpu_hz':self.cpu_hz})
                if before:
                    after=cntr_state(self.adapter['uid'])
                    durable_write(job/'transport-after.json',json.dumps(after,ensure_ascii=False,indent=2).encode('utf-8'))
                    for key in ('parity','framing','noise','overrun','overflow','dma'):
                        if int(after['errors'][key])!=int(before['errors'][key]):
                            raise RuntimeError(f'Счётчик CNTR440 {key} изменился; проверьте журнал {job}')
                self.log(f'Приложение записано и проверено. ID {identity:06X}; загрузчик ожидает.')
                self.log(f'Резервная копия и журнал: {job}')
                result={'job':str(job),**report}
            elif operation=='verify':
                info,flash=session.probe(self.progress)
                if flash[:self.device.app_size]!=image:
                    raise ProtocolError('Область приложения не совпадает с выбранным образом')
                self.nodes[identity]=info; self.boots[identity]=flash[self.device.app_size:]
                result={'info':info}
            else:
                raise ValueError('Неизвестная операция')
            self.hold()
            self.select(identity)
            return result
        except BaseException:
            try:self.hold()
            except Exception as cleanup:self.log('Не удалось удержать BREAK после ошибки: '+str(cleanup))
            raise


class Service:
    """FIFO operations and LED keepalives share one hardware-owning thread."""
    def __init__(self,events,cancel,connection_factory=Connection):
        self.events=events; self.cancel=cancel; self.requests=queue.Queue()
        self.stopping=threading.Event(); self.closed=threading.Event()
        self.connection_factory=connection_factory
        self.thread=threading.Thread(target=self.work,name='MAT maintenance',daemon=False)
        self.thread.start()

    def submit(self,operation,**arguments):
        if self.stopping.is_set():
            raise RuntimeError('Сеанс закрывается')
        self.cancel.clear()
        self.requests.put((operation,arguments))

    def close(self):
        self.stopping.set(); self.cancel.set(); self.requests.put(('close',{}))

    def work(self):
        connection=self.connection_factory(self.cancel,
            lambda *args:self.events.put(('progress',args)),
            lambda text:self.events.put(('log',text)),
            lambda *args:self.events.put(args))
        try:
            while not self.stopping.is_set():
                try:
                    operation,arguments=self.requests.get(timeout=.015)
                except queue.Empty:
                    if connection.connected:
                        try:
                            connection.blinker.tick()
                        except Exception as exc:
                            try:connection.hold()
                            except Exception:
                                try:connection.release()
                                except Exception as cleanup:self.events.put(('log','Ошибка закрытия COM после сбоя индикации: '+str(cleanup)))
                            self.events.put(('fault',str(exc)))
                    continue
                if operation=='close':
                    break
                try:
                    result=connection.execute(operation,**arguments)
                    self.events.put(('done',(operation,result,None)))
                except Exception as exc:
                    self.events.put(('done',(operation,None,str(exc))))
        finally:
            try:connection.release()
            except Exception as cleanup:self.events.put(('fault','Ошибка освобождения COM: '+str(cleanup)))
            finally:self.closed.set()
