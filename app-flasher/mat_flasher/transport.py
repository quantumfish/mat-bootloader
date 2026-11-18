"""Exclusive Windows COM access; never treats ReadFile as a packet boundary."""
import ctypes as C
from copy import deepcopy
from ctypes import wintypes as W
import struct
import threading
import time
from functools import wraps
from serial import win32 as S
from serial.tools import list_ports
from . import cntr_hid as H
from .slow_break import SlowZeroHold

class Cancelled(RuntimeError):pass
class BaudProbeNoise(RuntimeError):pass
_quarantined=[]  # Retain handles/owners after a driver refuses cancellation.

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
        ports.append({'port':port,'description':item.description or port,
                      'usb':getattr(item,'vid',None) is not None and getattr(item,'pid',None) is not None})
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
        if _quarantined:raise RuntimeError('Драйвер COM не завершил обмен; перезапустите программу перед новым сеансом.')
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
        if _quarantined:return False
        if self.handle:H.api(H.kernel,'ReleaseMutex',W.BOOL,W.HANDLE)(self.handle);H.close(self.handle);self.handle=None

def exclusive_operation(method):
    @wraps(method)
    def call(self,*args,**kwargs):
        with self._mode_lock:return method(self,*args,**kwargs)
    return call

class SerialTransport:
    def __init__(self,port,baud,cancel,termination=None,*,break_mode='native'):
        validate_port(port)
        if break_mode not in ('auto','native','slow-zero'):raise ValueError('Неизвестный режим BREAK.')
        self.cancel=cancel;self.handle=None;self.baud=baud
        self._requested_break_mode=break_mode;self._break_qualification=None;self._mode_error=None
        self.break_mode='slow-zero' if break_mode=='auto' else break_mode
        self._slow=None;self._slow_controller=None;self._native_controller=None;self._mode_lock=threading.RLock()
        self._rts_control=None
        self._slow_rx=bytearray();self._slow_rx_errors=[]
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
            # Keep a configured static RTS level: adapters may use it for a
            # function other than flow control. Handshake/toggle modes cannot
            # be retained for this protocol. The old explicit override remains
            # available to callers that deliberately control this output.
            self._rts_control=(dcb.fRtsControl if dcb.fRtsControl in (0,1) else 0) if termination is None else int(bool(termination))
            dcb.BaudRate=baud;dcb.ByteSize=8;dcb.Parity=0;dcb.StopBits=0;dcb.fBinary=1;dcb.fParity=0
            dcb.fOutxCtsFlow=dcb.fOutxDsrFlow=dcb.fDsrSensitivity=dcb.fOutX=dcb.fInX=0
            dcb.fNull=0;dcb.fErrorChar=0
            dcb.fDtrControl=0;dcb.fRtsControl=self._rts_control;dcb.fAbortOnError=1
            if not S.SetCommState(self.handle,C.byref(dcb)):raise C.WinError(C.get_last_error())
            self.dtr_asserted=False
            timeouts=S.COMMTIMEOUTS(0xFFFFFFFF,0,0,0,250)
            if not S.SetCommTimeouts(self.handle,C.byref(timeouts)):raise C.WinError(C.get_last_error())
            if self.break_mode=='slow-zero':
                self._slow_controller=SlowZeroHold(baud,self._change_baud,self._send_zero,self._drain_zero,self._cancel_slow_io,cancel)
                self._slow=self._slow_controller
            if self.requested_break_mode=='auto':
                from .native_break import NativePulseHold
                self._native_controller=NativePulseHold(lambda:self._native_break(True),lambda:self._native_break(False),self._cancel_slow_io,cancel)
        except BaseException:self.close(suppress_errors=True);raise
    @property
    def _holder(self):
        return self._native_controller if self.break_mode=='native' and self.requested_break_mode=='auto' else self._slow
    @property
    def requested_break_mode(self):return self._requested_break_mode
    @property
    def break_qualification(self):return deepcopy(self._break_qualification)
    @exclusive_operation
    def break_metadata(self):
        resolved=self.break_mode if self.requested_break_mode!='auto' or self._break_qualification is not None else None
        return {'break_mode_requested':self.requested_break_mode,'break_mode':resolved,
                'break_mode_effective':self.break_mode,'break_qualification':self.break_qualification,
                'slow_zero_baud':600,'slow_zero_burst_bytes':2,'physical_drain_measured':False,
                'slow_zero_rx_hex':self._slow_rx.hex(),'slow_zero_rx_errors':list(self._slow_rx_errors)}
    @exclusive_operation
    def configure_break_mode(self,mode):
        """Switch only during the read-only auto probe, without reopening COM.

        A failed stop/drain/driver operation invalidates the connection. In
        particular, never hide an uncertain native BREAK by starting slow-zero.
        """
        if mode not in ('native','slow-zero'):raise ValueError('Неизвестный режим BREAK.')
        if self.requested_break_mode!='auto' or self._break_qualification is not None:
            raise RuntimeError('Режим BREAK уже выбран; откройте новое соединение для изменения.')
        self.check_cancel()
        if self.handle is None:raise RuntimeError('COM-порт закрыт.')
        if mode==self.break_mode:return
        try:
            self.set_break(False)
            holder=self._holder
            if holder and (holder.thread is not None or not holder.restored):
                raise RuntimeError('Смена BREAK запрещена: прежняя скорость COM не восстановлена.')
            self.check_clean()
            self.check_cancel()
            self._slow=self._slow_controller if mode=='slow-zero' else None
            self.break_mode=mode
        except BaseException as error:
            self._mode_error=error
            raise
    @exclusive_operation
    def confirm_break_mode(self,evidence):
        self.check_cancel()
        if self.requested_break_mode!='auto' or self._break_qualification is not None:
            raise RuntimeError('Режим BREAK уже выбран.')
        if self.handle is None or self.break_held is None:
            raise RuntimeError('Состояние BREAK не подтверждено.')
        if not isinstance(evidence,dict) or not evidence:
            raise ValueError('Нет результата проверки BREAK загрузчиком.')
        self._break_qualification=deepcopy(evidence)
    def _check_mode(self):
        if self._mode_error is not None:
            raise RuntimeError('Ошибка смены BREAK; соединение недействительно: '+str(self._mode_error)) from self._mode_error
    def _change_baud(self,baud):
        dcb=S.DCB();dcb.DCBlength=C.sizeof(S.DCB)
        if not S.GetCommState(self.handle,C.byref(dcb)):raise C.WinError(C.get_last_error())
        dcb.BaudRate=baud
        # EscapeCommFunction may not be reflected by a driver's DCB snapshot.
        # Preserve the last confirmed modem-line policy when changing baud.
        if self.dtr_asserted is not None:dcb.fDtrControl=1 if self.dtr_asserted else 0
        dcb.fRtsControl=self._rts_control
        if not S.SetCommState(self.handle,C.byref(dcb)):raise C.WinError(C.get_last_error())
    @exclusive_operation
    def set_probe_baud(self,baud):
        """Change a provisional search rate with the COM handle/reset lines kept.

        While the slow worker holds the line at 600, change only its eventual
        restore rate. Its normal stop/drain barrier applies before Discovery.
        A failed transition poisons the connection; never retry driver errors.
        """
        from .protocol import BAUDS
        if baud not in BAUDS:raise ValueError('Unsupported boot baud')
        self.check_cancel()
        if baud==self.baud:return
        if self.break_held is not True:raise RuntimeError('Baud search requires held BREAK')
        if self._break_qualification is not None:raise RuntimeError('Release the confirmed session before changing baud')
        try:
            holder=self._holder
            if holder is self._slow_controller and holder is not None and holder.thread is not None:
                # The worker reads baud only on exit. No DCB or reset-line
                # operation and no interruption of the 600-baud hold here.
                with holder.lock:
                    if holder.error or not holder.held or holder.stopping.is_set():
                        raise RuntimeError('BREAK worker is stopping; baud change refused')
                    holder.baud=baud
                    self.baud=baud
                self.check_cancel()
                return
            started=time.monotonic()
            self.set_break(False)
            if self._holder and (self._holder.thread is not None or not self._holder.restored):
                raise RuntimeError('BREAK worker did not restore the UART')
            self._change_baud(baud)
            self.baud=baud
            if self._slow_controller:self._slow_controller.baud=baud
            if time.monotonic()-started>.200:raise TimeoutError('Baud change exceeded the held-session time budget')
            self.set_break(True)
            if time.monotonic()-started>.200:raise TimeoutError('Baud change exceeded the held-session time budget')
        except BaseException as error:
            self._mode_error=error
            raise
    def _status(self):
        errors=W.DWORD();stat=S.COMSTAT()
        if not self.clear(self.handle,C.byref(errors),C.byref(stat)):raise C.WinError(C.get_last_error())
        if errors.value:
            error=BaudProbeNoise if not errors.value&~0x18 else RuntimeError
            raise error(f'Ошибка линии UART: 0x{errors.value:08X}')
        return stat
    def _send_zero(self):
        self._wait_slow_output()
        count=W.DWORD();buffer=C.create_string_buffer(b'\x00\x00')
        if not self.writefile(self.handle,buffer,2,C.byref(count),None):raise C.WinError(C.get_last_error())
        if count.value!=2:raise RuntimeError('Неполная передача нулей BREAK; автоматического повтора нет.')
    def _drain_zero(self):
        self._slow_status()
        if not H.api(H.kernel,'FlushFileBuffers',W.BOOL,W.HANDLE)(self.handle):raise C.WinError(C.get_last_error())
        self._wait_slow_output()
    def _wait_slow_output(self):
        # Some USB drivers report a transient nonempty queue after Flush or
        # at the next pair boundary. Wait without adding bytes to that queue.
        # The worker still enforces its independent 200-ms inter-pair limit.
        end=time.monotonic()+.150
        while self._slow_status().cbOutQue:
            if time.monotonic()>=end:raise TimeoutError('BREAK output queue did not drain; next command forbidden')
            time.sleep(.001)
    def _slow_status(self):
        """Only the slow-stream owner may consume reset noise; retain evidence."""
        errors=W.DWORD();stat=S.COMSTAT()
        if not self.clear(self.handle,C.byref(errors),C.byref(stat)):raise C.WinError(C.get_last_error())
        if errors.value:
            self._slow_rx_errors.append(errors.value)
            if errors.value&~0x18:raise RuntimeError(f'Ошибка линии UART при BREAK: 0x{errors.value:08X}')
        count=stat.cbInQue
        if count>4096 or len(self._slow_rx)+count>65536 or len(self._slow_rx_errors)>4096:
            raise RuntimeError('Слишком много входных данных при BREAK; сеанс остановлен.')
        if count:
            buffer=C.create_string_buffer(count);received=W.DWORD()
            if not self.readfile(self.handle,buffer,count,C.byref(received),None):raise C.WinError(C.get_last_error())
            self._slow_rx.extend(buffer.raw[:received.value])
        return stat
    def _cancel_slow_io(self,native_id):
        thread=H.api(H.kernel,'OpenThread',W.HANDLE,W.DWORD,W.BOOL,W.DWORD)(0x0001,False,native_id)
        if not thread:raise C.WinError(C.get_last_error())
        try:
            if not H.api(H.kernel,'CancelSynchronousIo',W.BOOL,W.HANDLE)(thread):
                error=C.get_last_error()
                if error!=1168:raise C.WinError(error) # completed between join and cancellation
        finally:H.close(thread)
    def _regular_io(self):
        self._check_mode()
        holder=self._holder
        if holder:
            holder.check()
            if holder.thread is not None:
                raise RuntimeError('READ/WRITE запрещены при удержании BREAK; сначала снимите BREAK.')
    def check_cancel(self):
        self._check_mode()
        holder=self._holder
        if holder:holder.check()
        if self.cancel.is_set():
            if holder:holder.stop(check=False)
            raise Cancelled('Операция отменена; состояние записи смотрите в журнале.')
    @exclusive_operation
    def check_clean(self,allow_input=False):
        self._regular_io();stat=self._status()
        if stat.cbInQue and not allow_input:raise BaudProbeNoise(f'Лишние/запоздалые входные байты: {stat.cbInQue}')
    @exclusive_operation
    def drain_output(self,timeout=.05):
        """Bounded driver queue drain; callers also allow the final UART frame."""
        self.check_cancel();self._regular_io();end=time.monotonic()+timeout
        while True:
            self.check_cancel();stat=self._status()
            if time.monotonic()>end:raise TimeoutError('Очередь COM не опустела в срок.')
            if not stat.cbOutQue:return
            self.pause(.001)
    @exclusive_operation
    def purge(self):
        self.check_cancel();self._regular_io()
        if not S.PurgeComm(self.handle,0x0008|0x0002):raise C.WinError(C.get_last_error())
        self.check_clean()
    @exclusive_operation
    def write(self,data,timeout=.4):
        self.check_cancel();self._regular_io();end=time.monotonic()+timeout;offset=0
        while offset<len(data):
            self.check_cancel();self.check_clean(allow_input=True)
            count=W.DWORD();buffer=C.create_string_buffer(data[offset:])
            if not self.writefile(self.handle,buffer,len(data)-offset,C.byref(count),None):raise C.WinError(C.get_last_error())
            if not count.value or time.monotonic()>end:raise TimeoutError('Тайм-аут записи COM; передача могла быть частичной')
            offset+=count.value
    @exclusive_operation
    def read(self,count,timeout=.5):
        self.check_cancel();self._regular_io()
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
    @exclusive_operation
    def set_break(self,enabled):
        if self.handle is None:raise RuntimeError('COM-порт закрыт.')
        if enabled:self.check_cancel()
        holder=self._holder
        if holder:
            self.break_held=None
            if enabled:
                self.check_cancel();holder.start();self.check_cancel();self.break_held=True
            else:
                holder.stop();self.break_held=False
            return
        # Invalidate knowledge before the call: a failed driver operation leaves
        # the physical state uncertain, even if the previous request succeeded.
        self.break_held=None
        self._native_break(enabled)
        self.break_held=bool(enabled)
    def _native_break(self,enabled):
        if not (self.break_on if enabled else self.break_off)(self.handle):
            cause=C.WinError(C.get_last_error())
            raise RuntimeError('Драйвер COM не выполнил '+('SetCommBreak' if enabled else 'ClearCommBreak')+
                               '; для загрузчика необходим управляемый BREAK. '+str(cause)) from cause
    @exclusive_operation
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
        self.check_cancel()
        self.cancel.wait(duration)
        self.check_cancel()
    @exclusive_operation
    def close(self,suppress_errors=False):
        if self.handle:
            failure=None;holder=self._holder
            try:
                if holder:holder.stop()
                elif self.break_mode=='native' and not self.break_off(self.handle):
                    failure=RuntimeError('Не удалось снять BREAK при закрытии COM: '+str(C.WinError(C.get_last_error())))
            except BaseException as exc:failure=exc
            finally:
                if holder and holder.thread is not None and holder.thread.is_alive():
                    _quarantined.append((self,holder.thread))
                    self._mode_error=failure or RuntimeError('COM worker still owns the handle')
                    raise RuntimeError('Драйвер COM не завершил отмену; порт изолирован до перезапуска программы.') from failure
                try:H.close(self.handle)
                finally:
                    self.handle=None;self.break_held=None;self.dtr_asserted=None
                    # Closing an unresponsive driver's handle is the last resort
                    # after CancelSynchronousIo; do not return with an unnoticed
                    # worker that could still touch the old COM handle.
                    if holder and holder.thread is not None:
                        thread=holder.thread;thread.join(holder.JOIN_TIMEOUT)
                        if thread.is_alive():
                            failure=failure or RuntimeError('Поток BREAK не завершился после закрытия COM.')
                        else:holder.thread=None
            if failure and not suppress_errors:raise failure
    def __enter__(self):return self
    def __exit__(self,exc_type,exc_value,traceback):self.close(suppress_errors=exc_type is not None)
