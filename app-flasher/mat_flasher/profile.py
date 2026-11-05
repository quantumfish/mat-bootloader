import ctypes as C
import json
import sys
from pathlib import Path

def library_path():
    if getattr(sys,'frozen',False):return Path(sys._MEIPASS)/'mat_profile.dll'
    return Path(__file__).resolve().parents[1]/'build/mat_profile.dll'

class ProfileInspector:
    def __init__(self):
        self.dll=C.CDLL(str(library_path()))
        self.inspect=self.dll.inspect_flash
        self.inspect.argtypes=[C.c_void_p,C.c_uint,C.c_uint,C.c_uint,C.c_void_p,C.c_uint]
        self.inspect.restype=C.c_int
    def __call__(self,flash,baud,identity):
        if len(flash)!=8192:raise ValueError('Full Flash read required')
        data=C.create_string_buffer(flash,len(flash));out=C.create_string_buffer(1024)
        if not self.inspect(data,len(flash),baud,identity,out,len(out)):raise ValueError(out.value.decode('utf-8','replace'))
        return json.loads(out.value)
