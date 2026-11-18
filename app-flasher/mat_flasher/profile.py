import ctypes as C
import json
import sys
from pathlib import Path
from .protocol import device,resolve_clock,validate_baud

def library_path():
    if getattr(sys,'frozen',False):return Path(sys._MEIPASS)/'mat_profile.dll'
    return Path(__file__).resolve().parents[1]/'build/mat_profile.dll'

class ProfileInspector:
    def __init__(self,mcu='atmega8l',cpu_hz=None):
        self.device=device(mcu)
        self.cpu_hz=cpu_hz
        self.dll=C.CDLL(str(library_path()))
        self.inspect=self.dll.inspect_flash_profile
        self.inspect.argtypes=[C.c_char_p,C.c_void_p,C.c_uint,C.c_uint,C.c_uint,C.c_uint,C.c_void_p,C.c_uint]
        self.inspect.restype=C.c_int
        self.inspect_boot=self.dll.inspect_boot_profile
        self.inspect_boot.argtypes=self.inspect.argtypes
        self.inspect_boot.restype=C.c_int
    def __call__(self,flash,baud,identity):
        if len(flash)!=self.device.flash_size:raise ValueError(f'Full {self.device.flash_size}-byte Flash read required')
        return self._inspect(flash,baud,identity,self.inspect)
    def boot(self,boot,baud,identity):
        if len(boot)!=self.device.boot_bytes:raise ValueError('Complete boot section required')
        return self._inspect(boot,baud,identity,self.inspect_boot)
    def _inspect(self,flash,baud,identity,inspect):
        hz=resolve_clock(self.cpu_hz,baud,self.device);validate_baud(baud,self.device,hz)
        data=C.create_string_buffer(bytes(flash),len(flash));out=C.create_string_buffer(1024)
        if not inspect(self.device.name.encode('ascii'),data,len(flash),baud,hz,identity,out,len(out)):
            raise ValueError(out.value.decode('utf-8','replace'))
        result=json.loads(out.value)
        if result.get('power_entry_supported') is not True or result.get('entry_zero_baud')!=600:
            raise ValueError('Profile DLL initial power-entry contract mismatch')
        if result.get('selected_mcu')!=self.device.name or result.get('silicon_identified') is not False:
            raise ValueError('Profile DLL selected MCU contract mismatch')
        if result.get('cpu_hz')!=hz or result.get('clock_measured') is not False:
            raise ValueError('Profile DLL selected clock contract mismatch')
        if (result.get('watchdog_on_in_boot') is not True or
                result.get('watchdog_on_at_application') is not False or
                result.get('watchdog_fuse_checked') is not False or
                result.get('wdton_must_be_unprogrammed') is not
                (self.device.name not in ('atmega16','atmega16l','atmega16a'))):
            raise ValueError('Profile DLL watchdog handoff contract mismatch')
        # Refuse a stale DLL before any programming; geometry must agree end to end.
        for key,value in (('flash_bytes',self.device.flash_size),('boot_start',self.device.app_size),
                          ('page_bytes',self.device.page_size),('info_address',self.device.info_address),
                          ('boot_bytes',self.device.boot_bytes)):
            if result.get(key)!=value:raise ValueError('Profile DLL MCU geometry mismatch: '+key)
        return result
