#define WIN32_LEAN_AND_MEAN
#include "mat_windows.h"
#include "serial_identity.h"
#include <stdio.h>
#include <wchar.h>

static int serial_cancelled(HANDLE event)
{
    return event&&WaitForSingleObject(event,0)==WAIT_OBJECT_0;
}
static int serial_pause(HANDLE event,DWORD milliseconds)
{
    if(event)return WaitForSingleObject(event,milliseconds)==WAIT_TIMEOUT;
    Sleep(milliseconds);return 1;
}
static int serial_speed(HANDLE port,unsigned baud,int native_usb)
{
    DCB state;
    memset(&state,0,sizeof(state));state.DCBlength=sizeof(state);
    if(!GetCommState(port,&state))return 0;
    state.BaudRate=baud;state.ByteSize=8;state.Parity=NOPARITY;state.StopBits=ONESTOPBIT;
    state.fBinary=TRUE;state.fParity=FALSE;state.fOutxCtsFlow=FALSE;state.fOutxDsrFlow=FALSE;
    state.fDtrControl=native_usb?DTR_CONTROL_ENABLE:DTR_CONTROL_DISABLE;state.fRtsControl=RTS_CONTROL_DISABLE;state.fDsrSensitivity=FALSE;
    state.fOutX=FALSE;state.fInX=FALSE;state.fAbortOnError=FALSE;
    return SetCommState(port,&state)!=0;
}
enum { REPLY_SYNC, REPLY_NAME, REPLY_PARAMETER, REPLY_V2 };
static int serial_reply_complete(const uint8_t *reply,size_t length,int framing)
{
    char name[64];unsigned value;size_t i;
    if(framing==REPLY_V2)return mat_stk2_signon_response(reply,length,1,name,sizeof(name));
    if(framing==REPLY_NAME)return mat_stk1_name(reply,length,name,sizeof(name));
    if(framing==REPLY_PARAMETER)return mat_stk1_parameter(reply,length,&value);
    for(i=0;i+2<=length;++i)if(reply[i]==0x14&&reply[i+1]==0x10)return 1;
    return 0;
}
static size_t serial_exchange(HANDLE port,HANDLE cancel,const uint8_t *request,DWORD request_length,uint8_t *reply,size_t capacity,DWORD timeout,int framing)
{
    DWORD count;size_t used=0;ULONGLONG last_byte=GetTickCount64(),until=last_byte+timeout;
    if(serial_cancelled(cancel))return 0;
    PurgeComm(port,PURGE_RXCLEAR|PURGE_RXABORT);
    if(!WriteFile(port,request,request_length,&count,NULL)||count!=request_length)return 0;
    while(!serial_cancelled(cancel)&&GetTickCount64()<until&&used<capacity){
        if(!ReadFile(port,reply+used,(DWORD)(capacity-used),&count,NULL))break;
        used+=count;
        if(serial_reply_complete(reply,used,framing))break;
        if(count)last_byte=GetTickCount64();
        else if(!serial_pause(cancel,10))break;
        if(used&&count==0&&GetTickCount64()-last_byte>=75)break;
    }
    return used;
}
static int identify_v2(HANDLE port,HANDLE cancel,char *name,size_t capacity,DWORD timeout)
{
    uint8_t request[7],reply[256];size_t length;
    mat_stk2_signon_request(1,request);
    length=serial_exchange(port,cancel,request,7,reply,sizeof(reply),timeout,REPLY_V2);
    return mat_stk2_signon_response(reply,length,1,name,capacity);
}
static int identify_v1(HANDLE port,HANDLE cancel,char *name,size_t capacity,DWORD timeout)
{
    static const uint8_t sync[]={0x30,0x20},signon[]={0x31,0x20};
    uint8_t reply[128];size_t length;unsigned i,versions[3];
    length=serial_exchange(port,cancel,sync,2,reply,sizeof(reply),timeout,REPLY_SYNC);
    for(i=0;i+2<=length;++i)if(reply[i]==0x14&&reply[i+1]==0x10)break;
    if(i+2>length)return 0;
    length=serial_exchange(port,cancel,signon,2,reply,sizeof(reply),timeout,REPLY_NAME);
    if(!mat_stk1_name(reply,length,name,capacity))return 0;
    for(i=0;i<3;++i){uint8_t request[]={0x41,(uint8_t)(0x80u+i),0x20};
        length=serial_exchange(port,cancel,request,3,reply,sizeof(reply),timeout,REPLY_PARAMETER);
        if(!mat_stk1_parameter(reply,length,&versions[i]))return 0;
    }
    return mat_stk1_identity(name,versions[0],versions[1],versions[2]);
}

static int probe_serial_mode(const wchar_t *name,int native_usb,HANDLE cancel,mat_programmer_device *device,unsigned hint,int quick)
{
    /* No 1200-baud touch and no deliberate DTR/RTS reset pulse. Allow a
     * classic Arduino sketch to start if opening its USB UART caused reset. */
    static const unsigned full_rates[]={19200,115200,1000000,57600,38400,9600};
    unsigned rates[6],rate_count=0,j;
    wchar_t path[80],identity[64];char signon[64];
    HANDLE port;COMMTIMEOUTS timeouts={MAXDWORD,0,20,0,250};
    unsigned i,baud=0;int kind=0;
    if(quick) {
        if(hint>=9600u&&hint<=1000000u)rates[rate_count++]=hint;
        for(i=0;i<2;++i){unsigned rate=i?19200u:115200u;
            for(j=0;j<rate_count&&rates[j]!=rate;++j){}
            if(j==rate_count)rates[rate_count++]=rate;
        }
    } else {memcpy(rates,full_rates,sizeof(full_rates));rate_count=6;}

    memset(device,0,sizeof(*device));
    swprintf(path,80,L"\\\\.\\%ls",name);
    port=CreateFileW(path,GENERIC_READ|GENERIC_WRITE,0,NULL,OPEN_EXISTING,0,NULL);
    if(port==INVALID_HANDLE_VALUE){device->connection_error=GetLastError();return 0;}
    if(!SetCommTimeouts(port,&timeouts)||!serial_speed(port,rates[0],native_usb)) {
        device->connection_error=GetLastError();goto done;
    }
    if(!quick&&!serial_pause(cancel,2000))goto done;
    for(i=0;i<rate_count&&!serial_cancelled(cancel);++i){
        if(!serial_speed(port,rates[i],native_usb))continue;
        if(!serial_pause(cancel,quick?10:40))break;
        PurgeComm(port,PURGE_RXCLEAR|PURGE_TXCLEAR);
        if(rates[i]!=19200u&&identify_v2(port,cancel,signon,sizeof(signon),quick?150:350)){kind=3;baud=rates[i];break;}
        kind=identify_v1(port,cancel,signon,sizeof(signon),quick?150:250);
        if(kind){baud=rates[i];break;}
        if(rates[i]==19200u&&identify_v2(port,cancel,signon,sizeof(signon),quick?150:350)){kind=3;baud=rates[i];break;}
    }
    if(kind&&!serial_cancelled(cancel)){
        memset(device,0,sizeof(*device));
        strcpy(device->type,kind==3?"stk500v2":kind==2?"arduino_as_isp":"stk500v1");
        device->serial_baud=baud;device->native_usb=native_usb;
        if(!mat_win_wide_to_utf8(name,device->port,sizeof(device->port))||!mat_win_utf8_to_wide(signon,identity,64)){kind=0;goto done;}
        swprintf(device->label,256,L"%ls — %ls, %u baud (%ls)",kind==3?L"STK500v2":kind==2?L"ArduinoISP":L"STK500v1",name,baud,identity);
    }
done:
    CloseHandle(port);
    return serial_cancelled(cancel)?-1:kind?1:0;
}

int mat_win_probe_serial(const wchar_t *name,int native_usb,HANDLE cancel,mat_programmer_device *device)
{
    return probe_serial_mode(name,native_usb,cancel,device,0,0);
}
int mat_win_probe_serial_fast(const wchar_t *name,int native_usb,HANDLE cancel,mat_programmer_device *device,unsigned preferred_baud)
{
    return probe_serial_mode(name,native_usb,cancel,device,preferred_baud,1);
}
