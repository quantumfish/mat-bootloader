import os
from pathlib import Path
import threading
from .engine import Session,discover
from .profile import ProfileInspector
from .protocol import load_image,device,baud_candidates,resolve_clock
from .baud_search import detect_baud
from .identify import identify_node
from .transport import HardwareLease,SerialTransport,cntr_devices,validate_port

def job_root():return Path(os.environ['LOCALAPPDATA'])/'MAT/AppFlasher/jobs'

def choose_adapter(uid=None):
    devices=cntr_devices()
    if uid:devices=[device for device in devices if device['uid']==uid]
    if len(devices)!=1:raise RuntimeError(f'Ожидался один CNTR440, найдено {len(devices)}. Выберите адаптер по UID.')
    return devices[0]

def validate_break_mode(transport,mode):
    """Reject unsupported line modes before enumeration or COM access."""
    if transport not in ('serial','cntr440'):raise ValueError('Неизвестный транспорт: '+str(transport))
    if mode not in ('auto','native','slow-zero'):raise ValueError('BREAK mode must be auto, native or slow-zero.')

def prepare_transport(transport='serial',port=None,uid=None,*,break_mode='auto'):
    """Resolve a COM port; the deprecated alias only enumerates VID/PID/UID."""
    validate_break_mode(transport,break_mode)
    if transport=='serial':
        if uid:raise ValueError('--uid применяется только к CNTR440.')
        return {'transport':'serial','port':validate_port(port),'uid':None,'break_mode':break_mode},None
    if transport!='cntr440':raise ValueError('Неизвестный транспорт: '+str(transport))
    if port:raise ValueError('--port применяется только к обычному COM; выберите транспорт serial.')
    adapter={**choose_adapter(uid),'transport':'cntr440','break_mode':break_mode}
    # Keep the old return shape for callers; no adapter diagnostics are required.
    return adapter,None

def transport_label(adapter):
    return adapter['port']

def validate_entry_mode(transport,entry,reset_dtr):
    """Reject incompatible reset requests before enumeration or COM access."""
    if not isinstance(reset_dtr,bool):raise ValueError('reset_dtr must be a boolean.')
    if reset_dtr and entry is not None:raise ValueError('DTR reset и ручной вход RESET / питание нельзя использовать одновременно.')

def run(operation,identity=None,image_path=None,baud=115200,uid=None,cancel=None,progress=lambda *args:None,log=lambda message:None,entry=None,mcu='atmega8l',transport='serial',port=None,*,reset_dtr=False,cpu_hz=None,break_mode='auto'):
    validate_break_mode(transport,break_mode)
    validate_entry_mode(transport,entry,reset_dtr)
    target=device(mcu);cpu_hz=resolve_clock(cpu_hz,baud,target)
    rates=baud_candidates(baud,target,cpu_hz)
    cancel=cancel or threading.Event();image=load_image(image_path,target) if operation in ('program','verify') else None
    adapter,_=prepare_transport(transport,port,uid,break_mode=break_mode)
    inspect=ProfileInspector(target,cpu_hz);log(f"{target.label}, частота {cpu_hz/1000000:g} MHz; {transport_label(adapter)}, {baud} бод")
    with HardwareLease(),SerialTransport(adapter['port'],rates[0],cancel,break_mode=break_mode) as io:
        if entry or reset_dtr:
            io.set_break(True)
            try:
                if reset_dtr:io.reset_dtr()
                else:entry()
                # Cover the configured crystal startup delay if OK follows power-on immediately.
                io.pause(1.0 if io.break_mode=='slow-zero' else .100)
            except BaseException:
                try:io.set_break(False)
                except Exception as cleanup:log('Не удалось снять BREAK после ошибки входа: '+str(cleanup))
                raise
            else:io.set_break(False)
            io.pause(.005)
        if baud=='auto':
            baud=detect_baud(io,rates,progress)
            if baud is None:
                if operation=='find':return []
                raise RuntimeError('No compatible bootloader answered at the supported UART rates.')
        if operation=='find':
            identities=discover(io,progress=progress);result=[]
            for value in identities:
                info,_=identify_node(io,value,baud,target,cpu_hz,progress,log);result.append(info)
            log(f'Найдено плат: {len(result)}');return result
        if identity is None:raise ValueError('Сначала выберите ID платы')
        session=Session(io,identity,baud,inspect,mcu=target,log=log)
        if operation=='program':
            job,report=session.flash(image,job_root(),str(image_path),progress,
                                     transport_metadata={**adapter,'baud':baud,'cpu_hz':cpu_hz,'break_mode':break_mode})
            log(f'Приложение записано и проверено. ID {identity:06X}. Загрузчик не изменён.')
            log(f'Резервная копия и журнал: {job}')
            return {'job':str(job),**report}
        info,flash=session.probe(progress)
        if operation=='verify' and flash[:target.app_size]!=image:raise RuntimeError('Область приложения не совпадает с выбранным образом')
        return {'info':info,'flash':flash}
