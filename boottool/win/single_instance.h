#ifndef MAT_GUI_MUTEX_NAME
#define MAT_GUI_MUTEX_NAME L"Local\\MATBootTool.GUI.v1"
#endif
#define WM_MAT_ACTIVATE (WM_APP+20)

static void mat_gui_activate(HWND window)
{
    HWND popup;DWORD process=0;
    GetWindowThreadProcessId(window,&process);
    if(process) AllowSetForegroundWindow(process);
    if(IsIconic(window)) ShowWindowAsync(window,SW_RESTORE);
    popup=GetLastActivePopup(window);
    if(!popup||!IsWindowVisible(popup)) popup=window;
    if(!SetForegroundWindow(popup)) {
        FLASHWINFO flash={sizeof(flash),window,FLASHW_TRAY|FLASHW_TIMERNOFG,3,0};
        FlashWindowEx(&flash);
    }
}

/* 1: own GUI lease; 0: existing GUI activated; -1: cannot acquire lease.
 * The class lookup also recognizes an already-running older BootTool. */
static int mat_gui_enter(HANDLE *lease)
{
    HWND existing;HANDLE mutex;DWORD created,wait;unsigned attempt;
    *lease=NULL;
    existing=FindWindowW(L"MATBootToolWindow",NULL);
    if(existing){PostMessageW(existing,WM_MAT_ACTIVATE,0,0);mat_gui_activate(existing);return 0;}
    mutex=CreateMutexW(NULL,TRUE,MAT_GUI_MUTEX_NAME);created=GetLastError();
    if(!mutex) {
        MessageBoxW(NULL,L"Cannot acquire the BootTool instance lock.",L"MAT BootTool",MB_OK|MB_ICONERROR);
        return -1;
    }
    if(created!=ERROR_ALREADY_EXISTS){*lease=mutex;return 1;}
    for(attempt=0;attempt<250u;++attempt) {
        existing=FindWindowW(L"MATBootToolWindow",NULL);
        if(existing){PostMessageW(existing,WM_MAT_ACTIVATE,0,0);mat_gui_activate(existing);CloseHandle(mutex);return 0;}
        wait=WaitForSingleObject(mutex,0);
        if(wait==WAIT_OBJECT_0||wait==WAIT_ABANDONED){*lease=mutex;return 1;}
        if(wait!=WAIT_TIMEOUT){CloseHandle(mutex);return -1;}
        Sleep(20);
    }
    CloseHandle(mutex);
    MessageBoxW(NULL,L"BootTool is already starting. Please wait for its window.",L"MAT BootTool",MB_OK|MB_ICONINFORMATION);
    return 0;
}

static void mat_gui_leave(HANDLE lease)
{
    if(lease){ReleaseMutex(lease);CloseHandle(lease);}
}
