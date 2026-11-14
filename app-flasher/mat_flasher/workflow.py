import json
import os
from pathlib import Path
import threading
from .engine import Session,discover,durable_write
from .profile import ProfileInspector
from .protocol import load_image,device
from .transport import HardwareLease,SerialTransport,cntr_devices,cntr_state,validate_port

def job_root():return Path(os.environ['LOCALAPPDATA'])/'MAT/AppFlasher/jobs'

def choose_adapter(uid=None):
    devices=cntr_devices()
    if uid:devices=[device for device in devices if device['uid']==uid]
    if len(devices)!=1:raise RuntimeError(f'Ожидался один CNTR440, найдено {len(devices)}. Выберите адаптер по UID.')
    return devices[0]

def prepare_transport(transport='cntr440',port=None,uid=None):
    if transport=='serial':
        if uid:raise ValueError('--uid применяется только к CNTR440.')
        return {'transport':'serial','port':validate_port(port),'uid':None},None
    if transport!='cntr440':raise ValueError('Неизвестный транспорт: '+str(transport))
    if port:raise ValueError('--port применяется только к обычному COM; выберите транспорт serial.')
    adapter={**choose_adapter(uid),'transport':'cntr440'};state=cntr_state(adapter['uid'])
    if state['mode']!=0:raise RuntimeError('CNTR440 сейчас в режиме CAN; переключите адаптер в RS-485.')
    if state['status']['version']<39:raise RuntimeError('Для BREAK требуется CNTR440 v39 или новее.')
    return adapter,state

def transport_label(adapter):
    return f"CNTR440 {adapter['uid']}, {adapter['port']}" if adapter['transport']=='cntr440' else f"COM / RS-232, {adapter['port']}"

def run(operation,identity=None,image_path=None,baud=115200,uid=None,cancel=None,progress=lambda *args:None,log=lambda message:None,entry=None,mcu='atmega8l',transport='cntr440',port=None):
    target=device(mcu)
    cancel=cancel or threading.Event();image=load_image(image_path,target) if operation in ('program','verify') else None
    adapter,before=prepare_transport(transport,port,uid)
    inspect=ProfileInspector(target);log(f"{target.label}; {transport_label(adapter)}, {baud} бод")
    with HardwareLease(),SerialTransport(adapter['port'],baud,cancel,before['status']['termination'] if before else False) as io:
        if entry:
            io.set_break(True)
            try:
                entry()
                # Cover the configured crystal startup delay if OK follows power-on immediately.
                io.pause(.100)
            except BaseException:
                try:io.set_break(False)
                except Exception as cleanup:log('Не удалось снять BREAK после ошибки входа: '+str(cleanup))
                raise
            else:io.set_break(False)
            io.pause(.005)
        if operation=='find':
            identities=discover(io,progress=progress);result=[]
            for value in identities:
                session=Session(io,value,baud,inspect,mcu=target);info,_=session.probe(progress);result.append(info)
            log(f'Найдено плат: {len(result)}');return result
        if identity is None:raise ValueError('Сначала выберите ID платы')
        session=Session(io,identity,baud,inspect,mcu=target)
        if operation=='program':
            job,report=session.flash(image,job_root(),str(image_path),progress,
                                     transport_metadata={**adapter,'baud':baud})
            log(f'Приложение записано и проверено. ID {identity:06X}. Загрузчик не изменён.')
            log(f'Резервная копия и журнал: {job}')
            if before:
                after=cntr_state(adapter['uid']);durable_write(job/'transport-after.json',json.dumps(after,ensure_ascii=False,indent=2).encode('utf-8'))
                for key in ('parity','framing','noise','overrun','overflow','dma'):
                    if int(after['errors'][key])!=int(before['errors'][key]):raise RuntimeError(f'Счётчик CNTR440 {key} изменился; проверьте журнал {job}')
            return {'job':str(job),**report}
        info,flash=session.probe(progress)
        if operation=='verify' and flash[:target.app_size]!=image:raise RuntimeError('Область приложения не совпадает с выбранным образом')
        return {'info':info,'flash':flash}
