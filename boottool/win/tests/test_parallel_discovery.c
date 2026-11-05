/* Real Windows threads/events, simulated UARTs. A barrier requires all ports
 * to be queried concurrently; ISP callbacks must remain on the caller thread. */
#include "mat_windows.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
typedef int (*mat_discovery_visitor)(void*,mat_programmer_device*);
static volatile LONG entered,active,attempts,fast_calls[4],full_calls[4];
static unsigned expected_workers,fail_thread,busy_mask,delay_ms,match_mask,visited,callbacks;
static int quick_result[4],full_result[4],quick_exit,visitor_fail,skip_barrier;
static HANDLE gate;static DWORD caller;
static int discovery_error(mat_error *error,const char *message){snprintf(error->message,sizeof(error->message),"%s",message);return 0;}
static int discovery_cancelled(HANDLE event){return event&&WaitForSingleObject(event,0)==WAIT_OBJECT_0;}
static int append_device(mat_programmer_list *list,const mat_programmer_device *device,mat_error *error){(void)error;assert(list->count<MAT_PROGRAMMER_LIMIT);list->devices[list->count++]=*device;return 1;}
static void append_port_error(mat_programmer_list *list,const wchar_t *port,DWORD code){swprintf(list->diagnostics,2048,L"%ls %lu",port,(unsigned long)code);}
static HANDLE fake_create(LPSECURITY_ATTRIBUTES a,SIZE_T size,LPTHREAD_START_ROUTINE start,LPVOID context,DWORD flags,LPDWORD id) {
    LONG number=InterlockedIncrement(&attempts);
    if(fail_thread&&(unsigned)number==fail_thread)return NULL;
    return CreateThread(a,size,start,context,flags,id);
}
static int simulated_probe(const wchar_t *port,HANDLE stop,mat_programmer_device *device,int fast) {
    unsigned index=(unsigned)wcstoul(port+3,NULL,10)-10u;int result;
    assert(index<4);InterlockedIncrement(&active);memset(device,0,sizeof(*device));
    if(fast) {
        InterlockedIncrement(&fast_calls[index]);
        if((unsigned)InterlockedIncrement(&entered)==expected_workers)SetEvent(gate);
        if(!skip_barrier)assert(WaitForSingleObject(gate,3000)==WAIT_OBJECT_0);
    }else InterlockedIncrement(&full_calls[index]);
    if(WaitForSingleObject(stop,delay_ms)==WAIT_OBJECT_0)result=-1;
    else if(busy_mask&(1u<<index)){device->connection_error=ERROR_ACCESS_DENIED;result=0;}
    else result=fast?quick_result[index]:full_result[index];
    if(result>0){strcpy(device->type,"stk500v2");snprintf(device->port,sizeof(device->port),"COM%u",index+10);device->serial_baud=115200;}
    InterlockedDecrement(&active);return result;
}
int mat_win_probe_serial_fast(const wchar_t *p,int native,HANDLE event,mat_programmer_device *d,unsigned baud){(void)native;assert(!baud||baud==115200);return simulated_probe(p,event,d,1);}
int mat_win_probe_serial(const wchar_t *p,int native,HANDLE event,mat_programmer_device *d){(void)native;return simulated_probe(p,event,d,0);}
#define CreateThread fake_create
#include "../serial_scan.h"
static int visit(void *context,mat_programmer_device *device) {
    unsigned index=(unsigned)strtoul(device->port+3,NULL,10)-10u;(void)context;
    assert(GetCurrentThreadId()==caller);++callbacks;visited|=1u<<index;
    device->target_checked=1;device->target_matches=(match_mask&(1u<<index))!=0;
    if(visitor_fail)return -1;
    return quick_exit&&device->target_matches;
}
static void reset(unsigned count) {
    unsigned i;expected_workers=count;entered=active=attempts=0;fail_thread=busy_mask=delay_ms=match_mask=visited=callbacks=0;
    quick_exit=visitor_fail=skip_barrier=0;
    for(i=0;i<4;++i){fast_calls[i]=full_calls[i]=0;quick_result[i]=full_result[i]=0;}
    gate=CreateEventW(NULL,TRUE,FALSE,NULL);assert(gate);caller=GetCurrentThreadId();
}
static int scan(mat_programmer_list *list,unsigned count,HANDLE cancel) {
    mat_serial_candidate candidates[4];mat_error error;unsigned i;int result;
    memset(list,0,sizeof(*list));memset(candidates,0,sizeof(candidates));
    for(i=0;i<count;++i){swprintf(candidates[i].port,64,L"COM%u",10+i);swprintf(candidates[i].instance_id,256,L"USB-device-%u",i);candidates[i].preferred_baud=115200;}
    result=mat_scan_serial_candidates(list,candidates,count,cancel,&error,visit,NULL);
    assert(!active);CloseHandle(gate);return result;
}
static DWORD WINAPI cancel_after_start(void *event){assert(WaitForSingleObject(gate,3000)==WAIT_OBJECT_0);SetEvent((HANDLE)event);return 0;}
int main(void) {
    mat_programmer_list list;unsigned cases=0;HANDLE cancel,thread;DWORD before,after;
    reset(4);quick_result[0]=quick_result[1]=quick_result[2]=quick_result[3]=1;match_mask=4;quick_exit=1;
    assert(scan(&list,4,NULL)&&entered==4&&(visited&4));++cases;
    reset(4);quick_result[0]=quick_result[1]=quick_result[2]=quick_result[3]=1;match_mask=5;
    assert(scan(&list,4,NULL)&&list.count==4&&callbacks==4&&visited==15);++cases;
    reset(3);full_result[1]=1;match_mask=2;quick_exit=1;
    assert(scan(&list,3,NULL)&&entered==3&&full_calls[1]==1&&(visited&2));++cases;
    reset(2);busy_mask=1;
    assert(scan(&list,2,NULL)&&!list.count&&!full_calls[0]&&full_calls[1]==1&&*list.diagnostics);++cases;
    reset(3);quick_result[0]=quick_result[1]=quick_result[2]=1;
    assert(scan(&list,3,NULL)&&list.count==3&&callbacks==3&&!list.devices[0].target_matches);++cases;
    reset(3);delay_ms=2000;cancel=CreateEventW(NULL,TRUE,FALSE,NULL);assert(cancel);
    thread=CreateThread(NULL,0,cancel_after_start,cancel,0,NULL);assert(thread);
    assert(!scan(&list,3,cancel)&&!callbacks);assert(WaitForSingleObject(thread,3000)==WAIT_OBJECT_0);CloseHandle(thread);CloseHandle(cancel);++cases;
    reset(3);fail_thread=2;skip_barrier=1;delay_ms=100;
    assert(!scan(&list,3,NULL)&&!callbacks);++cases;
    reset(2);quick_result[0]=quick_result[1]=1;visitor_fail=1;
    assert(!scan(&list,2,NULL)&&callbacks==1);++cases;
    reset(0);assert(scan(&list,0,NULL)&&!list.count);++cases;
    assert(GetProcessHandleCount(GetCurrentProcess(),&before));
    reset(2);quick_result[0]=quick_result[1]=1;assert(scan(&list,2,NULL));
    assert(GetProcessHandleCount(GetCurrentProcess(),&after)&&before==after);++cases;
    printf("PASS parallel discovery: %u cases, real worker threads/barrier, sequential caller-thread ISP visits, early stop, full fallback, busy/cancel/thread failure and handle cleanup; simulated UARTs.\n",cases);
    return 0;
}
