#include "target_signature.h"
/* Check a candidate immediately; quick search never opens later COM ports
 * after a working target was found. Full search uses the same checks. */
typedef struct {
    const char *mcu;
    HANDLE event;
    mat_error *error;
    int first_match;
} mat_target_scan;

static int mat_visit_target(void *context,mat_programmer_device *device)
{
    mat_target_scan *scan=(mat_target_scan*)context;
    wchar_t label[256],target[96];int matches;ULONGLONG start;
    if(discovery_cancelled(scan->event)) {
        discovery_error(scan->error,"Programmer search cancelled.");return -1;
    }
    start=GetTickCount64();
    matches=mat_win_check_target(device,scan->mcu,scan->event,scan->error);
    device->target_ms=(DWORD)(GetTickCount64()-start);
    if(matches<0)return -1;
    device->target_checked=1;device->target_matches=matches;
    mat_target_description(device,target,96);
    swprintf(label,256,L"%.128ls — %ls%ls",device->label,target,
        matches?L"; selected MCU found":mat_target_differs(device,scan->mcu)?L"; different MCU":device->signature_valid?L"; check failed":L"");
    wcscpy(device->label,label);
    if(matches)mat_win_remember_programmer(device);
    return matches&&scan->first_match?1:0;
}

static int mat_discover_targets(mat_programmer_list *list,const char *mcu,HANDLE event,mat_error *error,int first_match)
{
    HANDLE lease;unsigned i;int ok=0,stop;
    mat_target_scan scan={mcu,event,error,first_match};
    memset(list,0,sizeof(*list));error->message[0]=0;
    if(!mat_find_mcu_profile(mcu))return discovery_error(error,"Unsupported selected MCU for target discovery.");
    if(discovery_cancelled(event))return discovery_error(error,"Programmer search cancelled.");
    if(!enumerate_usb(list,event,error)||!serial_lease(&lease,error))return 0;
    for(i=0;i<list->count;++i) {
        stop=mat_visit_target(&scan,&list->devices[i]);
        if(stop<0)goto done;
        if(stop){list->count=i+1;ok=1;goto done;}
    }
    ok=enumerate_serial(list,event,error,mat_visit_target,&scan);
done:
    ReleaseMutex(lease);CloseHandle(lease);
    if(ok)error->message[0]=0;
    return ok;
}
