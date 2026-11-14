"""A single worker owns COM and keeps the boot group alive between GUI actions."""
from contextlib import ExitStack
import json
import queue
import threading
import time

from .engine import Session, discover, durable_write, ProtocolError
from .profile import ProfileInspector
from .protocol import device, load_image
from .transport import HardwareLease, SerialTransport, cntr_state
from .workflow import choose_adapter, job_root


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
            if self.session.read_range(self.device.app_size,256)!=self.boot:
                raise ProtocolError('Загрузчик выбранной платы изменился; повторите поиск.')
            self.phase='on'; self.off_at=self.clock()+.24
            self.deadline=self.clock()+.075


class Connection:
    def __init__(self,cancel,progress,log,notify=lambda *args:None):
        self.cancel=cancel; self.progress=progress; self.log=log; self.notify=notify
        self.stack=None; self.io=None; self.adapter=None; self.inspect=None
        self.baud=None; self.blinker=None; self.nodes={}; self.boots={}
        self.device=device()

    @property
    def connected(self):
        return self.io is not None

    def open(self,baud,uid=None,entry=None,mcu='atmega8l'):
        target=device(mcu)
        if self.connected:
            if baud!=self.baud or target!=self.device or (uid and uid!=self.adapter['uid']):
                raise RuntimeError('Сначала запустите приложение/освободите соединение для смены MCU, адаптера или скорости.')
            return
        adapter=choose_adapter(uid); state=cntr_state(adapter['uid'])
        if state['mode']!=0:
            raise RuntimeError('CNTR440 сейчас в режиме CAN; переключите адаптер в RS-485.')
        if state['status']['version']<39:
            raise RuntimeError('Для BREAK требуется CNTR440 v39 или новее.')
        inspect=ProfileInspector(target)
        stack=ExitStack()
        try:
            stack.enter_context(HardwareLease())
            io=stack.enter_context(SerialTransport(adapter['port'],baud,self.cancel,state['status']['termination']))
            if entry:
                io.set_break(True)
                entry()
                io.pause(.100)
                # Discovery/SELECT will release this held BREAK without a human gap.
            self.stack=stack; self.io=io; self.adapter=adapter; self.baud=baud; self.inspect=inspect; self.device=target
            self.blinker=Blinker(io,baud,inspect,mcu=target)
            self.log(f"{target.label}; CNTR440 {adapter['uid']}, {adapter['port']}, {baud} бод; соединение удерживается")
            self.notify('connection',True)
        except BaseException:
            stack.close()
            raise

    def hold(self):
        if self.blinker:
            self.blinker.stop()

    def release(self):
        try:
            if self.io:
                # OFF by BREAK, then release; application starts by the boot WDT.
                self.hold()
        finally:
            try:
                if self.stack:
                    self.stack.close()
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

    def execute(self,operation,identity=None,image_path=None,baud=115200,uid=None,entry=None,mcu='atmega8l'):
        if operation=='release':
            self.release()
            return None
        if self.connected:
            self.hold()
        target=device(mcu)
        if self.connected and target!=self.device:
            raise RuntimeError('Сначала освободите соединение для смены MCU.')
        image=load_image(image_path,target) if operation in ('program','verify') else None
        self.open(baud,uid,entry,target)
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
                before=cntr_state(self.adapter['uid'])
                job,report=session.flash(image,job_root(),str(image_path),self.progress,keep_boot=True)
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
            self.hold()
            raise
        finally:
            # select/blink intentionally keeps its ON phase. Every other idle is held.
            if self.blinker and self.blinker.identity is None:
                self.io.set_break(True)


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
                                connection.release()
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
            finally:self.closed.set()
