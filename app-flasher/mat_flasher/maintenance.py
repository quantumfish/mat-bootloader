"""A single worker owns COM and keeps the boot group alive between GUI actions."""
from contextlib import ExitStack
import queue
import sys
import threading
import time

from .engine import Session, discover, ProtocolError
from .profile import ProfileInspector
from .protocol import device, load_image, baud_candidates, resolve_clock
from .baud_search import detect_baud
from .identify import identify_node,select_profile,profile_choices
from .transport import HardwareLease, SerialTransport
from .workflow import prepare_transport, transport_label, job_root, validate_entry_mode, validate_break_mode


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
                raise ProtocolError('The selected bootloader changed; repeat discovery.')
            self.phase='on'; self.off_at=self.clock()+.24
            self.deadline=self.clock()+.075


class Connection:
    def __init__(self,cancel,progress,log,notify=lambda *args:None):
        self.cancel=cancel; self.progress=progress; self.log=log; self.notify=notify
        self.stack=None; self.io=None; self.adapter=None; self.inspect=None
        self.baud=None; self.blinker=None; self.nodes={}; self.boots={}
        self.device=device(); self.cpu_hz=None
        self.transport='serial'
        self.break_mode='auto'
        self.baud_cache={}

    @property
    def connected(self):
        return self.io is not None

    def open(self,baud,uid=None,entry=None,mcu='atmega8l',transport='serial',port=None,*,reset_dtr=False,cpu_hz=None,break_mode='auto',entry_guarded=False):
        validate_break_mode(transport,break_mode)
        validate_entry_mode(transport,entry,reset_dtr)
        target=device(mcu);cpu_hz=resolve_clock(cpu_hz,baud,target)
        rates=baud_candidates(baud,target,cpu_hz,self.baud_cache.get((port,target.name,cpu_hz)))
        if self.connected:
            if (baud!='auto' and baud!=self.baud) or target!=self.device or cpu_hz!=resolve_clock(self.cpu_hz,self.baud,self.device) or transport!=self.transport or break_mode!=self.break_mode or (uid and uid!=self.adapter['uid']) or (port and port!=self.adapter['port']):
                raise RuntimeError('Disconnect before changing MCU, CPU frequency, baud, COM port or BREAK settings.')
            return
        adapter,_=prepare_transport(transport,port,uid,break_mode=break_mode)
        inspect=ProfileInspector(target,cpu_hz)
        stack=ExitStack()
        try:
            stack.enter_context(HardwareLease())
            io=stack.enter_context(SerialTransport(adapter['port'],rates[0],self.cancel,break_mode=break_mode))
            # Confirm the selected driver's BREAK support before publishing a live connection.
            io.set_break(True)
            if entry or reset_dtr:
                if reset_dtr:io.reset_dtr()
                elif entry_guarded:entry(io.check_cancel)
                else:entry()
                io.pause(1.0 if io.break_mode=='slow-zero' else .100)
                # Discovery/SELECT will release this held BREAK without a human gap.
            self.stack=stack; self.io=io; self.adapter=adapter; self.baud=rates[0]; self.inspect=inspect; self.device=target
            self.transport=transport; self.cpu_hz=cpu_hz; self.break_mode=break_mode
            self.blinker=Blinker(io,self.baud,inspect,mcu=target)
            self.log(f"{transport_label(adapter)} opened. Searching for boards; baud {'Auto' if baud=='auto' else str(baud)+' baud'}. BREAK is held.")
            self.notify('connection',True)
        except BaseException:
            error=sys.exc_info()
            try:stack.__exit__(*error)
            finally:
                self.stack=None;self.io=None;self.blinker=None
                self.nodes={};self.boots={}
                # Preserve the original exception if a UI/log callback fails.
                try:self.notify('connection',False)
                except Exception:pass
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

    def select(self,identity,mcu=None,cpu_hz=None):
        if identity not in self.nodes:
            raise RuntimeError('Board is not in this session; repeat discovery.')
        node=self.nodes[identity]
        if 'compatible_profiles' in node:
            chosen=select_profile(node,mcu or self.device,cpu_hz or self.cpu_hz)
            self.hold();node['selection_matches']=chosen is not None
            if chosen is None:return node
            node['profile']=chosen
            self.device=device(chosen['selected_mcu']);self.cpu_hz=chosen['cpu_hz']
            self.inspect=ProfileInspector(self.device,self.cpu_hz)
            self.blinker=Blinker(self.io,self.baud,self.inspect,mcu=self.device)
        if node['profile']['led_enabled']:
            self.blinker.target(identity,self.boots[identity])
            self.blinker.tick()
        else:
            self.hold()
        return node

    def execute(self,operation,identity=None,image_path=None,baud=115200,uid=None,entry=None,mcu='atmega8l',transport='serial',port=None,*,reset_dtr=False,cpu_hz=None,break_mode='auto',entry_guarded=False):
        validate_break_mode(transport,break_mode)
        validate_entry_mode(transport,entry,reset_dtr)
        if operation=='release':
            self.release()
            return None
        if self.connected and break_mode!=self.break_mode:
            raise RuntimeError('Release the connection before changing BREAK mode.')
        target=device(mcu)
        if operation=='select' and self.connected:
            if port and port!=self.adapter['port']:raise RuntimeError('Select a board on the connected COM port')
            try:return self.select(identity,target,resolve_clock(cpu_hz,baud,target))
            except BaseException:
                try:self.hold()
                except Exception as cleanup:self.log('Could not hold board after selection failure: '+str(cleanup))
                raise
        if self.connected and target!=self.device:
            raise RuntimeError('Release the connection before changing MCU.')
        if self.connected and (transport!=self.transport or (port and port!=self.adapter['port'])):
            raise RuntimeError('Release the connection before changing transport or COM port.')
        try:
            if self.connected:self.hold()
            image=load_image(image_path,target) if operation in ('program','verify') else None
            self.open(baud,uid,entry,target,transport,port,reset_dtr=reset_dtr,cpu_hz=cpu_hz,break_mode=break_mode,entry_guarded=entry_guarded)
            self.hold()
            if operation=='select':
                return self.select(identity)
            if operation=='find':
                self.nodes={}; self.boots={}
                if baud=='auto' and getattr(self.io,'break_qualification',None) is None:
                    rates=baud_candidates(baud,target,self.cpu_hz,
                        self.baud_cache.get((self.adapter['port'],target.name,self.cpu_hz)))
                    found=detect_baud(self.io,rates,self.progress)
                    self.baud=self.io.baud
                    self.blinker=Blinker(self.io,self.baud,self.inspect,mcu=target)
                    if found is None:return []
                for value in discover(self.io,progress=self.progress):
                    info,boot=identify_node(self.io,value,self.baud,self.device,self.cpu_hz,self.progress,self.log)
                    self.nodes[value]=info; self.boots[value]=boot
                    if not info['selection_matches']:
                        self.log(f"ID {info['id']}, {self.baud} baud: {profile_choices(info)}. Choose matching MCU/CPU settings before programming.")
                if any(node['compatible_profiles'] for node in self.nodes.values()):
                    self.baud_cache[(self.adapter['port'],target.name,self.cpu_hz)]=self.baud
                    self.log(f'UART: {self.baud} baud. Boot matched; only candidate boot sections inspected.')
                self.log(f'Boards found: {len(self.nodes)}. Bootloaders remain active.')
                return list(self.nodes.values())
            if identity not in self.nodes:
                raise RuntimeError('Find and select a board in this session first.')
            node=self.nodes[identity]
            if 'compatible_profiles' in node and select_profile(node,target,self.cpu_hz) is None:
                raise ValueError('Selected settings do not match this board: '+profile_choices(node))
            session=Session(self.io,identity,self.baud,self.inspect,mcu=self.device,log=self.log)
            if operation=='program':
                job,report=session.flash(image,job_root(),str(image_path),self.progress,keep_boot=True,
                                         transport_metadata={**self.adapter,'transport':self.transport,'baud':self.baud,'cpu_hz':self.cpu_hz,'break_mode':self.break_mode})
                self.log(f'Application programmed and verified. ID {identity:06X}; bootloader is held.')
                self.log(f'Backup and log: {job}')
                result={'job':str(job),**report}
            elif operation=='verify':
                info,flash=session.probe(self.progress)
                if flash[:self.device.app_size]!=image:
                    raise ProtocolError('Application does not match the selected image')
                self.nodes[identity]={**node,**info}; self.boots[identity]=flash[self.device.app_size:]
                result={'info':info}
            else:
                raise ValueError('Unknown operation')
            self.hold()
            self.select(identity)
            return result
        except BaseException:
            if self.io and getattr(self.io,'requested_break_mode',None)=='auto' and self.io.break_qualification is None:
                # A failed candidate cannot safely hold the bus for later GUI
                # operations. Closing also joins any provisional slow worker.
                try:self.release()
                except Exception as cleanup:self.log('COM cleanup after unconfirmed BREAK failed: '+str(cleanup))
                raise
            try:self.hold()
            except Exception as cleanup:self.log('Could not hold BREAK after an error: '+str(cleanup))
            raise


class Service:
    """FIFO operations and LED keepalives share one hardware-owning thread."""
    def __init__(self,events,cancel,connection_factory=None):
        if connection_factory is None:
            from .fleet import Connections
            connection_factory=Connections
        self.events=events; self.cancel=cancel; self.requests=queue.Queue()
        self.stopping=threading.Event(); self.closed=threading.Event()
        self.connection_factory=connection_factory
        self.thread=threading.Thread(target=self.work,name='MAT maintenance',daemon=False)
        self.thread.start()

    def submit(self,operation,**arguments):
        if self.stopping.is_set():
            raise RuntimeError('Session is closing')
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
                                except Exception as cleanup:self.events.put(('log','COM cleanup after indication failure: '+str(cleanup)))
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
            except Exception as cleanup:self.events.put(('fault','COM release failed: '+str(cleanup)))
            finally:self.closed.set()
