/* Real cross-process Windows mutex, simulated windows. No desktop input or
 * hardware is used. The same entry/activation code is compiled into the GUI. */
#include "mat_windows.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <wchar.h>
static wchar_t test_name[128];
static int mode,lookups,restores,activations,posts,flashes,dialogs;
#define MAIN_WINDOW ((HWND)(UINT_PTR)1)
#define POPUP_WINDOW ((HWND)(UINT_PTR)2)
static HWND fake_find(LPCWSTR name,LPCWSTR title) {
    assert(!wcscmp(name,L"MATBootToolWindow")&&!title);++lookups;
    return (mode>=2&&mode<=4)||(mode==1&&lookups>=3)?MAIN_WINDOW:NULL;
}
static DWORD fake_process(HWND window,LPDWORD process) {assert(window==MAIN_WINDOW);*process=GetCurrentProcessId();return 1;}
static BOOL fake_allow(DWORD process) {assert(process==GetCurrentProcessId());return TRUE;}
static BOOL fake_iconic(HWND window) {assert(window==MAIN_WINDOW);return mode==3;}
static BOOL fake_show(HWND window,int command) {assert(window==MAIN_WINDOW&&command==SW_RESTORE);++restores;return TRUE;}
static HWND fake_popup(HWND window) {assert(window==MAIN_WINDOW);return mode==4?POPUP_WINDOW:MAIN_WINDOW;}
static BOOL fake_visible(HWND window) {assert(window==MAIN_WINDOW||window==POPUP_WINDOW);return TRUE;}
static BOOL fake_post(HWND window,UINT message,WPARAM w,LPARAM l) {
    assert(window==MAIN_WINDOW&&message==WM_APP+20&&!w&&!l);++posts;return TRUE;
}
static BOOL fake_foreground(HWND window) {assert(window==(mode==4?POPUP_WINDOW:MAIN_WINDOW));++activations;return mode!=2;}
static BOOL fake_flash(PFLASHWINFO info) {assert(info->hwnd==MAIN_WINDOW);++flashes;return TRUE;}
static int fake_dialog(HWND parent,LPCWSTR text,LPCWSTR title,UINT flags) {
    (void)parent;(void)text;(void)title;(void)flags;++dialogs;return IDOK;
}
#define MAT_GUI_MUTEX_NAME test_name
#define FindWindowW fake_find
#define GetWindowThreadProcessId fake_process
#define AllowSetForegroundWindow fake_allow
#define IsIconic fake_iconic
#define ShowWindowAsync fake_show
#define GetLastActivePopup fake_popup
#define IsWindowVisible fake_visible
#define PostMessageW fake_post
#define SetForegroundWindow fake_foreground
#define FlashWindowEx fake_flash
#define MessageBoxW fake_dialog
#include "../single_instance.h"

static void child(const wchar_t *kind,DWORD owner) {
    wchar_t self[4096],command[4352];STARTUPINFOW start;PROCESS_INFORMATION process;DWORD code;
    assert(GetModuleFileNameW(NULL,self,4096));
    swprintf(command,4352,L"\"%ls\" %ls %lu",self,kind,(unsigned long)owner);
    ZeroMemory(&start,sizeof(start));start.cb=sizeof(start);
    assert(CreateProcessW(NULL,command,NULL,NULL,FALSE,CREATE_NO_WINDOW,NULL,NULL,&start,&process));
    assert(WaitForSingleObject(process.hProcess,15000)==WAIT_OBJECT_0);
    assert(GetExitCodeProcess(process.hProcess,&code)&&code==0);
    CloseHandle(process.hThread);CloseHandle(process.hProcess);
}
int wmain(int argc,wchar_t **argv) {
    HANDLE lease=NULL,reference;DWORD owner=argc==3?(DWORD)wcstoul(argv[2],NULL,10):GetCurrentProcessId();int i;
    swprintf(test_name,128,L"Local\\MATBootTool.Tests.GUI.%lu",(unsigned long)owner);
    if(argc==3) {
        if(!wcscmp(argv[1],L"--race")) {
            mode=1;assert(mat_gui_enter(&lease)==0&&!lease);
            assert(lookups>=3&&activations==1&&posts==1&&!restores&&!dialogs);return 0;
        }
        if(!wcscmp(argv[1],L"--slow")) {
            assert(mat_gui_enter(&lease)==0&&!lease&&dialogs==1&&!activations);return 0;
        }
        assert(mat_gui_enter(&lease)==1&&lease);
        if(!wcscmp(argv[1],L"--abandon")) return 0;
        mat_gui_leave(lease);return 0;
    }
    assert(mat_gui_enter(&lease)==1&&lease); /* First launch. */
    child(L"--race",owner); /* Second process while the first is creating its window. */
    child(L"--slow",owner); /* Startup timeout must never create a second GUI. */
    for(i=2;i<=4;++i) {
        HANDLE second=NULL;mode=i;restores=activations=posts=flashes=0;
        assert(mat_gui_enter(&second)==0&&!second&&activations==1&&posts==1);
        assert(restores==(i==3)&&flashes==(i==2));
    }
    mode=0;mat_gui_leave(lease);lease=NULL;child(L"--owner",owner);
    reference=CreateMutexW(NULL,FALSE,test_name);assert(reference);
    child(L"--abandon",owner);assert(mat_gui_enter(&lease)==1&&lease);
    mat_gui_leave(lease);CloseHandle(reference);
    puts("PASS single GUI instance: real cross-process mutex/startup race/slow startup/exit/recovery; simulated restore, modal focus, foreground fallback; no desktop input.");
    return 0;
}
