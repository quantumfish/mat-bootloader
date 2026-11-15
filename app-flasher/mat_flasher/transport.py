"""Exclusive Windows COM access; never treats ReadFile as a packet boundary."""
import ctypes as C
from ctypes import wintypes as W
import struct
import time
from serial import win32 as S
from serial.tools import list_ports
from . import cntr_hid as H

class Cancelled(RuntimeError):pass

def validate_port(port):
    if not isinstance(port,str) or not port.startswith('COM') or not port[3:].isdigit() or not 1<=int(port[3:])<=99999:
        raise ValueError('Укажите COM-порт, например COM3.')
    return port

def serial_ports():
    """Enumerate Windows port names only; never open or probe an attached device."""
    ports=[]
    for item in list_ports.comports():
        try:port=validate_port(item.device)
        except ValueError:continue
        ports.append({'port':port,'description':item.description or port})
    return sorted(ports,key=lambda item:int(item['port'][3:]))

def cntr_devices():
    return [{'port':p.device,'uid':p.serial_number} for p in list_ports.comports() if p.vid==0xCAFE and p.pid==0x4403 and p.serial_number]

def cntr_state(uid):
    with H.Device(uid) as device:
        status=device.read(1);errors=device.read(2)
        data=C.create_string_buffer(129);data[0]=b'\6'
        if not H.feature(device.handle,data,len(data)):raise C.WinError(C.get_last_error())
        raw=data.raw[1:]
        if raw[:8]!=b'C44M\1\0\x40\0':raise RuntimeError('CNTR440 mode report not supported')
        mode=struct.unpack_from('<14I',raw,8)
        return {'status':status,'errors':errors,'mode':mode[0],'break_flags':mode[11],'break_duration_ms':mode[12],'break_count':mode[13]}

class HardwareLease:
    def __init__(self):self.handle=None
    def __enter__(self):
        self.handle=H.api(H.kernel,'OpenMutexW',W.HANDLE,W.DWORD,W.BOOL,W.LPCWSTR)(0x100001,False,'Global\\MATBootTool.Provisioning.v1')
        if not self.handle:
            # The common DACL allows the same serialized workflow as BootTool.
            descriptor=W.LPVOID();adv=C.WinDLL('advapi32',use_last_error=True)
            convert=H.api(adv,'ConvertStringSecurityDescriptorToSecurityDescriptorW',W.BOOL,W.LPCWSTR,W.DWORD,C.POINTER(W.LPVOID),W.LPVOID)
            if not convert('D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x00100001;;;AU)',1,C.byref(descriptor),None):raise C.WinError(C.get_last_error())
            class SA(C.Structure):_fields_=[('size',W.DWORD),('descriptor',W.LPVOID),('inherit',W.BOOL)]
            sa=SA(C.sizeof(SA),descriptor,False)
            try:self.handle=H.api(H.kernel,'CreateMutexExW',W.HANDLE,W.LPVOID,W.LPCWSTR,W.DWORD,W.DWORD)(C.byref(sa),'Global\\MATBootTool.Provisioning.v1',0,0x100001)
            finally:H.api(H.kernel,'LocalFree',W.LPVOID,W.LPVOID)(descriptor)
        if not self.handle:raise C.WinError(C.get_last_error())
        result=H.api(H.kernel,'WaitForSingleObject',W.DWORD,W.HANDLE,W.DWORD)(self.handle,0)
        if result!=0:
            if result==0x80:H.api(H.kernel,'ReleaseMutex',W.BOOL,W.HANDLE)(self.handle)
            H.close(self.handle);self.handle=None
            raise RuntimeError('Другой сеанс MAT занят или прерван. Закройте поиск/программирование BootTool и повторите.')
        return self
    def __exit__(self,*args):
        if self.handle:H.api(H.kernel,'ReleaseMutex',W.BOOL,W.HANDLE)(self.handle);H.close(self.handle);self.handle=None

class SerialTransport:
    def __init__(self,port,baud,cancel,termination=False):
        validate_port(port)
        self.cancel=cancel;self.handle=None;self.baud=baud
        self.break_held=None;self.dtr_asserted=None
        self.handle=H.create('\\\\.\\'+port,0xC0000000,0,None,3,0,None)
        if self.handle==H.INVALID:self.handle=None;raise C.WinError(C.get_last_error())
        self.readfile=H.api(H.kernel,'ReadFile',W.BOOL,W.HANDLE,W.LPVOID,W.DWORD,C.POINTER(W.DWORD),W.LPVOID)
        self.writefile=H.api(H.kernel,'WriteFile',W.BOOL,W.HANDLE,W.LPVOID,W.DWORD,C.POINTER(W.DWORD),W.LPVOID)
        self.clear=H.api(H.kernel,'ClearCommError',W.BOOL,W.HANDLE,C.POINTER(W.DWORD),C.POINTER(S.COMSTAT))
        self.break_on=H.api(H.kernel,'SetCommBreak',W.BOOL,W.HANDLE)
        self.break_off=H.api(H.kernel,'ClearCommBreak',W.BOOL,W.HANDLE)
        try:
            dcb=S.DCB();dcb.DCBlength=C.sizeof(S.DCB)
            if not S.GetCommState(self.handle,C.byref(dcb)):raise C.WinError(C.get_last_error())
            dcb.BaudRate=baud;dcb.ByteSize=8;dcb.Parity=0;dcb.StopBits=0;dcb.fBinary=1;dcb.fParity=0
            dcb.fOutxCtsFlow=dcb.fOutxDsrFlow=dcb.fDsrSensitivity=dcb.fOutX=dcb.fInX=0
            dcb.fNull=0;dcb.fErrorChar=0
            dcb.fDtrControl=0;dcb.fRtsControl=1 if termination else 0;dcb.fAbortOnError=1
            if not S.SetCommState(self.handle,C.byref(dcb)):raise C.WinError(C.get_last_error())
            self.dtr_asserted=False
            timeouts=S.COMMTIMEOUTS(0xFFFFFFFF,0,0,0,250)
            if not S.SetCommTimeouts(self.handle,C.byref(timeouts)):raise C.WinError(C.get_last_error())
        except BaseException:self.close(suppress_errors=True);raise
    def check_cancel(self):
        if self.cancel.is_set():raise Cancelled('Операция отменена; состояние записи смотрите в журнале.')
    def check_clean(self,allow_input=False):
        errors=W.DWORD();stat=S.COMSTAT()
        if not self.clear(self.handle,C.byref(errors),C.byref(stat)):raise C.WinError(C.get_last_error())
        if errors.value:raise RuntimeError(f'Ошибка линии UART: 0x{errors.value:08X}')
        if stat.cbInQue and not allow_input:raise RuntimeError(f'Лишние/запоздалые входные байты: {stat.cbInQue}')
    def purge(self):
        if not S.PurgeComm(self.handle,0x0008|0x0002):raise C.WinError(C.get_last_error())
        self.check_clean()
    def write(self,data,timeout=.4):
        self.check_cancel();end=time.monotonic()+timeout;offset=0
        while offset<len(data):
            self.check_cancel();self.check_clean(allow_input=True)
            count=W.DWORD();buffer=C.create_string_buffer(data[offset:])
            if not self.writefile(self.handle,buffer,len(data)-offset,C.byref(count),None):raise C.WinError(C.get_last_error())
            if not count.value or time.monotonic()>end:raise TimeoutError('Тайм-аут записи COM; передача могла быть частичной')
            offset+=count.value
    def read(self,count,timeout=.5):
        data=bytearray();end=time.monotonic()+timeout
        while len(data)<count:
            self.check_cancel();self.check_clean(allow_input=True)
            buffer=C.create_string_buffer(count-len(data));received=W.DWORD()
            if not self.readfile(self.handle,buffer,len(buffer),C.byref(received),None):raise C.WinError(C.get_last_error())
            data.extend(buffer.raw[:received.value])
            if len(data)==count:break
            if time.monotonic()>=end:break
            if not received.value:time.sleep(.001)
        return bytes(data)
    def set_break(self,enabled):
        # Invalidate knowledge before the call: a failed driver operation leaves
        # the physical state uncertain, even if the previous request succeeded.
        self.break_held=None
        if not (self.break_on if enabled else self.break_off)(self.handle):
            cause=C.WinError(C.get_last_error())
            raise RuntimeError('Драйвер COM не выполнил '+('SetCommBreak' if enabled else 'ClearCommBreak')+
                               '; для загрузчика необходим управляемый BREAK. '+str(cause)) from cause
        self.break_held=bool(enabled)
    def reset_dtr(self):
        """Arduino auto-reset under an already confirmed BREAK; caller settles 100 ms.

        CLRDTR lets the reset capacitor recover, then SETDTR supplies the edge.
        DTR stays asserted until COM closes; later SELECT/keepalive never pulses it.
        """
        self.check_cancel()
        if self.handle is None or self.break_held is not True:
            raise RuntimeError('DTR reset требует успешно включённого BREAK в открытом COM-порту.')
        for command,name in ((S.CLRDTR,'CLRDTR'),(S.SETDTR,'SETDTR')):
            self.check_cancel();self.dtr_asserted=None
            if not S.EscapeCommFunction(self.handle,command):
                cause=C.WinError(C.get_last_error())
                raise RuntimeError('Драйвер COM не выполнил '+name+'; сброс DTR не подтверждён. '+str(cause)) from cause
            self.dtr_asserted=command==S.SETDTR
            if command==S.CLRDTR:self.pause(.050)
        self.check_cancel()
    def pause(self,duration):
        if self.cancel.wait(duration):raise Cancelled('Операция отменена')
    def close(self,suppress_errors=False):
        if self.handle:
            failure=None
            try:
                if not self.break_off(self.handle):
                    failure=RuntimeError('Не удалось снять BREAK при закрытии COM: '+str(C.WinError(C.get_last_error())))
            except BaseException as exc:failure=exc
            finally:
                try:H.close(self.handle)
                finally:self.handle=None;self.break_held=None;self.dtr_asserted=None
            if failure and not suppress_errors:raise failure
    def __enter__(self):return self
    def __exit__(self,exc_type,exc_value,traceback):self.close(suppress_errors=exc_type is not None)
