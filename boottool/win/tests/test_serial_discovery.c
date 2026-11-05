/* Run the production Win32 serial probing code with a simulated UART/clock.
 * Assert that only identity requests are sent and DTR/RTS stay disabled. */
#include "mat_windows.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
static ULONGLONG ticks;
static unsigned baud,expected_baud,queries,closes,scenario,rx_at,rx_length;
static unsigned ready_after,byte_delay=5;
static uint8_t rx[128];static int cancel_now,port_busy,expected_native;
static HANDLE fake_open(LPCWSTR path,DWORD access,DWORD share,LPSECURITY_ATTRIBUTES security,DWORD disposition,DWORD flags,HANDLE template_file)
{
    (void)security;(void)template_file;assert(!wcscmp(path,L"\\\\.\\COM21")&&access==(GENERIC_READ|GENERIC_WRITE)&&!share&&disposition==OPEN_EXISTING&&!flags);
    if(port_busy){SetLastError(ERROR_ACCESS_DENIED);return INVALID_HANDLE_VALUE;}
    return (HANDLE)(INT_PTR)1;
}
static BOOL fake_close(HANDLE h){assert(h==(HANDLE)(INT_PTR)1);++closes;return TRUE;}
static BOOL fake_timeouts(HANDLE h,LPCOMMTIMEOUTS timeouts){(void)h;assert(timeouts->ReadTotalTimeoutConstant<=20&&timeouts->WriteTotalTimeoutConstant<=250);return TRUE;}
static BOOL fake_get(HANDLE h,LPDCB state){(void)h;memset(state,0,sizeof(*state));state->DCBlength=sizeof(*state);return TRUE;}
static BOOL fake_set(HANDLE h,LPDCB state){(void)h;assert(state->fDtrControl==(expected_native?DTR_CONTROL_ENABLE:DTR_CONTROL_DISABLE)&&state->fRtsControl==RTS_CONTROL_DISABLE&&state->BaudRate!=1200&&state->ByteSize==8&&!state->Parity);baud=state->BaudRate;return TRUE;}
static DWORD fake_wait(HANDLE h,DWORD duration){(void)h;if(cancel_now)return WAIT_OBJECT_0;ticks+=duration;return WAIT_TIMEOUT;}
static void fake_sleep(DWORD duration){ticks+=duration;}
static ULONGLONG fake_ticks(void){return ticks;}
static BOOL fake_purge(HANDLE h,DWORD flags){(void)h;if(flags&PURGE_RXCLEAR){rx_at=0;rx_length=0;}return TRUE;}
static void queue(const uint8_t *bytes,unsigned length){memcpy(rx,bytes,length);rx_length=length;rx_at=0;}
static BOOL fake_write(HANDLE h,LPCVOID data,DWORD length,LPDWORD written,LPOVERLAPPED overlapped)
{
    const uint8_t *p=(const uint8_t*)data;(void)h;(void)overlapped;*written=length;++queries;
    assert((length==7&&p[0]==0x1b&&p[5]==1)||(length==2&&(p[0]==0x30||p[0]==0x31)&&p[1]==0x20)||(length==3&&p[0]==0x41&&p[1]>=0x80&&p[1]<=0x82&&p[2]==0x20));
    if(baud!=expected_baud||!scenario||ticks<ready_after)return TRUE;
    if(length==7&&(scenario==1||scenario==5)){
        uint8_t reply[]={0x1b,1,0,11,0x0e,1,0,8,'S','T','K','5','0','0','_','2',0};unsigned i;
        for(i=0;i<sizeof(reply)-1;++i)reply[sizeof(reply)-1]^=reply[i];
        if(scenario==5)reply[sizeof(reply)-1]^=1;
        queue(reply,sizeof(reply));
    }else if(scenario>=2&&scenario<=4&&length==2&&p[0]==0x30)queue((uint8_t[]){0x14,0x10},2);
    else if(scenario>=2&&scenario<=4&&length==2&&p[0]==0x31){
        if(scenario==4)queue((uint8_t[]){0x14,'S','T','K','5','0','0',0x10},8);
        else queue((uint8_t[]){0x14,'A','V','R',' ','I','S','P',0x10},9);
    }else if(scenario>=2&&scenario<=4&&length==3){
        uint8_t v=p[1]==0x80?2:p[1]==0x81?1:18;if(scenario==3)v=4;
        queue((uint8_t[]){0x14,v,0x10},3);
    }
    return TRUE;
}
static BOOL fake_read(HANDLE h,LPVOID data,DWORD capacity,LPDWORD count,LPOVERLAPPED overlapped)
{
    (void)h;(void)overlapped;assert(capacity);
    if(rx_at<rx_length){*(uint8_t*)data=rx[rx_at++];*count=1;ticks+=byte_delay;}else{*count=0;ticks+=20;}return TRUE;
}
int mat_win_wide_to_utf8(const wchar_t *text,char *out,size_t capacity){size_t i;for(i=0;text[i]&&i+1<capacity;++i){assert(text[i]<128);out[i]=(char)text[i];}out[i]=0;return !text[i];}
int mat_win_utf8_to_wide(const char *text,wchar_t *out,size_t capacity){size_t i;for(i=0;text[i]&&i+1<capacity;++i)out[i]=(unsigned char)text[i];out[i]=0;return !text[i];}
#define CreateFileW fake_open
#define CloseHandle fake_close
#define SetCommTimeouts fake_timeouts
#define GetCommState fake_get
#define SetCommState fake_set
#define WaitForSingleObject fake_wait
#define Sleep fake_sleep
#define GetTickCount64 fake_ticks
#define PurgeComm fake_purge
#define WriteFile fake_write
#define ReadFile fake_read
#include "../serial_discovery.c"
static void reset(unsigned kind,unsigned speed){ticks=queries=closes=rx_at=rx_length=0;cancel_now=port_busy=expected_native=0;scenario=kind;expected_baud=speed;ready_after=0;byte_delay=5;}
int main(void)
{
    mat_programmer_device device;unsigned cases=0;
    reset(1,115200);assert(mat_win_probe_serial(L"COM21",0,NULL,&device)==1&&!strcmp(device.type,"stk500v2")&&device.serial_baud==115200&&closes==1);++cases;
    reset(1,57600);assert(mat_win_probe_serial(L"COM21",0,NULL,&device)==1&&device.serial_baud==57600);++cases;
    reset(2,19200);assert(mat_win_probe_serial(L"COM21",0,NULL,&device)==1&&!strcmp(device.type,"arduino_as_isp")&&device.serial_baud==19200);++cases;
    reset(2,115200);expected_native=1;assert(mat_win_probe_serial(L"COM21",1,NULL,&device)==1&&device.native_usb&&device.serial_baud==115200);++cases;
    reset(2,1000000);expected_native=1;assert(mat_win_probe_serial(L"COM21",1,NULL,&device)==1&&device.serial_baud==1000000);++cases;
    reset(3,19200);assert(!mat_win_probe_serial(L"COM21",0,NULL,&device));++cases;
    reset(4,19200);assert(mat_win_probe_serial(L"COM21",0,NULL,&device)==1&&!strcmp(device.type,"stk500v1"));++cases;
    reset(5,115200);assert(!mat_win_probe_serial(L"COM21",0,NULL,&device));++cases;
    reset(0,0);assert(!mat_win_probe_serial(L"COM21",0,NULL,&device)&&ticks<20000);++cases;
    reset(1,115200);port_busy=1;assert(!mat_win_probe_serial(L"COM21",0,NULL,&device)&&!queries&&!closes&&device.connection_error==ERROR_ACCESS_DENIED);++cases;
    reset(1,115200);cancel_now=1;assert(mat_win_probe_serial(L"COM21",0,(HANDLE)(INT_PTR)2,&device)==-1&&!queries&&closes==1);++cases;
    reset(1,115200);assert(mat_win_probe_serial_fast(L"COM21",0,NULL,&device,0)==1&&ticks<200&&queries==1);++cases;
    reset(2,19200);assert(mat_win_probe_serial_fast(L"COM21",0,NULL,&device,19200)==1&&ticks<200&&queries==5);++cases;
    reset(2,1000000);expected_native=1;assert(mat_win_probe_serial_fast(L"COM21",1,NULL,&device,1000000)==1&&ticks<400);++cases;
    reset(2,19200);ready_after=2000;assert(!mat_win_probe_serial_fast(L"COM21",0,NULL,&device,0));
    assert(mat_win_probe_serial(L"COM21",0,NULL,&device)==1&&ticks>=2000);++cases;
    reset(1,115200);byte_delay=20;assert(!mat_win_probe_serial_fast(L"COM21",0,NULL,&device,0));
    assert(mat_win_probe_serial(L"COM21",0,NULL,&device)==1);++cases;
    reset(5,115200);assert(!mat_win_probe_serial_fast(L"COM21",0,NULL,&device,0));++cases;
    reset(3,19200);assert(!mat_win_probe_serial_fast(L"COM21",0,NULL,&device,0));++cases;
    reset(0,0);assert(!mat_win_probe_serial_fast(L"COM21",0,NULL,&device,0)&&ticks<1000);++cases;
    printf("PASS production serial discovery: %u cases, fragmented replies, automatic baud/type, bootloader/CRC rejection, busy/cancel, identity-only requests, no DTR/RTS pulses; simulated UART, no hardware.\n",cases);
    return 0;
}
