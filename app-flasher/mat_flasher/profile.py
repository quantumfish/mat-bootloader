import ctypes as C
import json
import sys
from pathlib import Path
from .protocol import device

def library_path():
    if getattr(sys,'frozen',False):return Path(sys._MEIPASS)/'mat_profile.dll'
    return Path(__file__).resolve().parents[1]/'build/mat_profile.dll'

class ProfileInspector:
    def __init__(self,mcu='atmega8l'):
        self.device=device(mcu)
        self.dll=C.CDLL(str(library_path()))
        self.inspect=self.dll.inspect_flash_mcu
        self.inspect.argtypes=[C.c_char_p,C.c_void_p,C.c_uint,C.c_uint,C.c_uint,C.c_void_p,C.c_uint]
        self.inspect.restype=C.c_int
    def __call__(self,flash,baud,identity):
        if len(flash)!=self.device.flash_size:raise ValueError(f'Full {self.device.flash_size}-byte Flash read required')
        data=C.create_string_buffer(bytes(flash),len(flash));out=C.create_string_buffer(1024)
        if not self.inspect(self.device.name.encode('ascii'),data,len(flash),baud,identity,out,len(out)):
            raise ValueError(out.value.decode('utf-8','replace'))
        result=json.loads(out.value)
        # Refuse a stale DLL before any programming; geometry must agree end to end.
        for key,value in (('flash_bytes',self.device.flash_size),('boot_start',self.device.app_size),
                          ('page_bytes',self.device.page_size),('info_address',self.device.info_address),
                          ('boot_bytes',self.device.boot_bytes)):
            if result.get(key)!=value:raise ValueError('Profile DLL MCU geometry mismatch: '+key)
        return result
