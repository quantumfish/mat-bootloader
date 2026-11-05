"""One interactive GUI per Windows session; CLI stays available for scripts."""
import ctypes as C
from ctypes import wintypes as W
import time
from .cntr_hid import api,kernel,close

class GUILease:
    def __init__(self):self.handle=None
    def acquire(self):
        create=api(kernel,'CreateMutexW',W.HANDLE,W.LPVOID,W.BOOL,W.LPCWSTR)
        self.handle=create(None,True,'Local\\MAT.AppFlasher.GUI.v1')
        if not self.handle:raise C.WinError(C.get_last_error())
        if C.get_last_error()!=183:return True
        user=C.WinDLL('user32',use_last_error=True);callback_type=C.WINFUNCTYPE(W.BOOL,W.HWND,W.LPARAM)
        text=api(user,'GetWindowTextW',C.c_int,W.HWND,W.LPWSTR,C.c_int)
        found=[]
        @callback_type
        def visit(window,param):
            title=C.create_unicode_buffer(256);text(window,title,256)
            if title.value.startswith('MAT App Flasher '):found.append(window);return False
            return True
        enum=api(user,'EnumWindows',W.BOOL,callback_type,W.LPARAM)
        for _ in range(100):
            enum(visit,0)
            if found:break
            time.sleep(.05)
        if found:
            window=found[0]
            if api(user,'IsIconic',W.BOOL,W.HWND)(window):api(user,'ShowWindowAsync',W.BOOL,W.HWND,C.c_int)(window,9)
            popup=api(user,'GetLastActivePopup',W.HWND,W.HWND)(window)
            api(user,'SetForegroundWindow',W.BOOL,W.HWND)(popup or window)
        close(self.handle);self.handle=None;return False
    def release(self):
        if self.handle:api(kernel,'ReleaseMutex',W.BOOL,W.HANDLE)(self.handle);close(self.handle);self.handle=None
