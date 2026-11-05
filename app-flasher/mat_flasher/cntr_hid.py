"""Fresh CNTR440 telemetry using Windows' built-in HID API, no third-party DLL."""
import argparse
import ctypes as C
from ctypes import wintypes as W
import json
from pathlib import Path
import struct

class GUID(C.Structure):
    _fields_=[('a',W.DWORD),('b',W.WORD),('c',W.WORD),('d',W.BYTE*8)]
class Interface(C.Structure):
    _fields_=[('size',W.DWORD),('guid',GUID),('flags',W.DWORD),('reserved',C.c_size_t)]
class Attributes(C.Structure):
    _fields_=[('size',W.DWORD),('vid',W.WORD),('pid',W.WORD),('version',W.WORD)]

def api(dll,name,result,*args):
    f=getattr(dll,name);f.restype=result;f.argtypes=args;return f
hid=C.WinDLL('hid',use_last_error=True)
setup=C.WinDLL('setupapi',use_last_error=True)
kernel=C.WinDLL('kernel32',use_last_error=True)
get_guid=api(hid,'HidD_GetHidGuid',None,C.POINTER(GUID))
get_set=api(setup,'SetupDiGetClassDevsW',W.HANDLE,C.POINTER(GUID),W.LPCWSTR,W.HWND,W.DWORD)
enum=api(setup,'SetupDiEnumDeviceInterfaces',W.BOOL,W.HANDLE,W.LPVOID,C.POINTER(GUID),W.DWORD,C.POINTER(Interface))
detail=api(setup,'SetupDiGetDeviceInterfaceDetailW',W.BOOL,W.HANDLE,C.POINTER(Interface),W.LPVOID,W.DWORD,C.POINTER(W.DWORD),W.LPVOID)
destroy=api(setup,'SetupDiDestroyDeviceInfoList',W.BOOL,W.HANDLE)
create=api(kernel,'CreateFileW',W.HANDLE,W.LPCWSTR,W.DWORD,W.DWORD,W.LPVOID,W.DWORD,W.DWORD,W.HANDLE)
close=api(kernel,'CloseHandle',W.BOOL,W.HANDLE)
attributes=api(hid,'HidD_GetAttributes',W.BOOL,W.HANDLE,C.POINTER(Attributes))
serial=api(hid,'HidD_GetSerialNumberString',W.BOOL,W.HANDLE,W.LPVOID,W.DWORD)
feature=api(hid,'HidD_GetFeature',W.BOOL,W.HANDLE,W.LPVOID,W.DWORD)
INVALID=C.c_void_p(-1).value

def devices():
    guid=GUID();get_guid(C.byref(guid));info=get_set(C.byref(guid),None,None,0x12)
    if info==INVALID:raise C.WinError(C.get_last_error())
    found=[]
    try:
        index=0
        while True:
            interface=Interface(size=C.sizeof(Interface))
            if not enum(info,None,C.byref(guid),index,C.byref(interface)):
                if C.get_last_error()==259:break
                raise C.WinError(C.get_last_error())
            index+=1;required=W.DWORD()
            detail(info,C.byref(interface),None,0,C.byref(required),None)
            if not required.value:continue
            buffer=C.create_string_buffer(required.value)
            C.cast(buffer,C.POINTER(W.DWORD))[0]=8 if C.sizeof(C.c_void_p)==8 else 6
            if not detail(info,C.byref(interface),buffer,len(buffer),None,None):raise C.WinError(C.get_last_error())
            path=C.wstring_at(C.addressof(buffer)+4)
            if 'vid_cafe&pid_4403' not in path.lower():continue
            handle=create(path,0,3,None,3,0,None)
            if handle==INVALID:continue
            try:
                attr=Attributes(size=C.sizeof(Attributes));uid=C.create_unicode_buffer(128)
                if attributes(handle,C.byref(attr)) and attr.vid==0xcafe and attr.pid==0x4403:
                    if not serial(handle,uid,C.sizeof(uid)):raise C.WinError(C.get_last_error())
                    found.append(dict(path=path,uid=uid.value.upper()))
            finally:close(handle)
    finally:destroy(info)
    return found

def parse(data,report):
    if report==5:
        from host.can_protocol import status
        return status(data)
    size,magic={1:(128,b'C440'),2:(96,b'C44E'),3:(64,b'C4DU'),4:(32,b'C44T')}[report]
    if len(data)>=size+1 and data[0]==report:data=data[1:]
    if len(data)<size or data[:4]!=magic or struct.unpack_from('<HH',data,4)!=(1,size):
        raise ValueError('Unknown HID diagnostic format')
    u=lambda at:struct.unpack_from('<I',data,at)[0]
    q=lambda at:str(struct.unpack_from('<Q',data,at)[0])
    result=dict(protocol=1,sequence=u(8))
    if report==4:
        result.update(available=bool(u(12)&1),factory_calibrated=bool(u(12)&2),
                      temperature_mc=struct.unpack_from('<i',data,16)[0] if u(12)&1 else None,
                      vdda_mv=u(20),adc_raw=struct.unpack_from('<H',data,24)[0],
                      cal30=struct.unpack_from('<H',data,26)[0],cal110=struct.unpack_from('<H',data,28)[0])
        return result
    if report==3:
        return dict(zip(('state','error','received_blocks','total_blocks','image_size','candidate_version','active_version','locked','uptime_ms','flash_operations','journal_sequence','journal_state','boot_write_protected'),(u(i) for i in range(8,60,4))))
    if report==1:
        result['flags']=u(12)
        for i,key in enumerate(('uptime_ms','tx_bytes','rx_bytes','usb_out_bytes','usb_in_bytes','usb_out_packets','usb_in_packets')):result[key]=q(16+i*8)
        for i,key in enumerate(('uart_events','rx_overflows','vdda_mv','vdda_min_mv','vdda_max_mv','baud','reset_flags','version')):result[key]=u(72+i*4)
        result.update(uid=data[104:116].hex().upper(),line_coding=u(116),termination=bool(u(120)),last_error=u(124))
    else:
        result.update(last_error=u(12),last_error_ms=q(16))
        for i,key in enumerate(('parity','framing','noise','overrun','overflow','dma','service','usb_resets','uptime_ms')):result[key]=q(24+i*8)
    return result

class Device:
    def __init__(self,uid,write=False):
        self.uid=uid;self.write=write;self.handle=None
        matches=[d for d in devices() if d['uid']==uid.upper()]
        if len(matches)!=1:raise RuntimeError(f'Expected one HID for {uid}; found {len(matches)}')
        self.handle=create(matches[0]['path'],0xc0000000 if write else 0,3,None,3,0,None)
        if self.handle==INVALID:raise C.WinError(C.get_last_error())
    def read(self,report):
        # Windows' feature-report buffer is the maximum declared report size,
        # including the report ID, also for the shorter error report.
        data=C.create_string_buffer(129);data[0]=bytes([report])
        if not feature(self.handle,data,len(data)):raise C.WinError(C.get_last_error())
        return parse(data.raw,report)
    def snapshot(self):
        result=dict(status=self.read(1),errors=self.read(2))
        if result['status']['flags']&32:result['temperature']=self.read(4)
        return result
    def close(self):
        if self.handle is not None:close(self.handle);self.handle=None
    def __enter__(self):return self
    def __exit__(self,*args):self.close()

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--uid');p.add_argument('--output',type=Path);p.add_argument('--update',action='store_true');a=p.parse_args()
    if a.uid:
        with Device(a.uid) as device:result=device.read(3) if a.update else device.snapshot()
    else:result=devices()
    text=json.dumps(result,ensure_ascii=False,indent=2)
    if a.output:a.output.parent.mkdir(parents=True,exist_ok=True);a.output.write_text(text,encoding='utf-8')
    print(text)
if __name__=='__main__':main()
