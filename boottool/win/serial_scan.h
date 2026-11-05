typedef struct {
    wchar_t port[64],instance_id[256];
    int native_usb;
    unsigned preferred_baud;
} mat_serial_candidate;
typedef struct {
    mat_serial_candidate candidate;
    mat_programmer_device device;
    HANDLE stop,thread;
    int identified;
    DWORD elapsed_ms;
} mat_serial_task;

static DWORD WINAPI mat_serial_worker(void *context)
{
    mat_serial_task *task=(mat_serial_task*)context;ULONGLONG start=GetTickCount64();
    task->identified=mat_win_probe_serial_fast(task->candidate.port,task->candidate.native_usb,task->stop,&task->device,task->candidate.preferred_baud);
    if(task->identified==0&&!task->device.connection_error&&!discovery_cancelled(task->stop))
        task->identified=mat_win_probe_serial(task->candidate.port,task->candidate.native_usb,task->stop,&task->device);
    task->elapsed_ms=(DWORD)(GetTickCount64()-start);
    if(task->identified>0) {
        wcscpy(task->device.instance_id,task->candidate.instance_id);
        task->device.identity_ms=task->elapsed_ms;
    }
    return 0;
}

static void mat_serial_trace(mat_programmer_list *list,const mat_serial_task *task)
{
    wchar_t line[256];size_t used=wcslen(list->trace),count;
    swprintf(line,256,L"%ls: %lu ms, %ls\r\n",task->candidate.port,(unsigned long)task->elapsed_ms,
        task->identified>0?L"programmer identified":task->identified<0?L"probe stopped":task->device.connection_error?L"port unavailable":L"no compatible sign-on");
    count=wcslen(line);if(used+count<4096)wcscat(list->trace,line);
}

/* The caller owns the global hardware lease. Child threads send sign-on and
 * version requests only. The visitor (ISP signature check) runs on the caller
 * thread, one target at a time. All child threads finish before return. */
static int mat_scan_serial_candidates(mat_programmer_list *list,mat_serial_candidate *candidates,unsigned count,HANDLE event,
    mat_error *error,mat_discovery_visitor visit,void *context)
{
    mat_serial_task tasks[MAT_PROGRAMMER_LIMIT];HANDLE pending[MAT_PROGRAMMER_LIMIT],stop;
    unsigned indices[MAT_PROGRAMMER_LIMIT],left=0,i;int ok=0;
    if(count>MAT_PROGRAMMER_LIMIT)return discovery_error(error,"Too many COM candidates.");
    if(!count)return 1;
    memset(tasks,0,sizeof(tasks));stop=CreateEventW(NULL,TRUE,FALSE,NULL);
    if(!stop)return discovery_error(error,"Cannot create parallel discovery stop event.");
    for(i=0;i<count;++i) {
        tasks[i].candidate=candidates[i];tasks[i].stop=stop;
        tasks[i].thread=CreateThread(NULL,0,mat_serial_worker,&tasks[i],0,NULL);
        if(!tasks[i].thread){discovery_error(error,"Cannot create serial discovery worker.");goto done;}
        pending[left]=tasks[i].thread;indices[left++]=i;
    }
    while(left) {
        DWORD result;unsigned slot,index;int end;
        if(discovery_cancelled(event)){discovery_error(error,"Programmer search cancelled.");goto done;}
        result=WaitForMultipleObjects(left,pending,FALSE,50);
        if(result==WAIT_TIMEOUT)continue;
        if(result>=WAIT_OBJECT_0+left){discovery_error(error,"Cannot wait for serial discovery workers.");goto done;}
        slot=result-WAIT_OBJECT_0;index=indices[slot];
        pending[slot]=pending[--left];indices[slot]=indices[left];
        if(tasks[index].device.connection_error)append_port_error(list,tasks[index].candidate.port,tasks[index].device.connection_error);
        if(tasks[index].identified<0){discovery_error(error,"Programmer search cancelled.");goto done;}
        if(!tasks[index].identified)continue;
        end=visit?visit(context,&tasks[index].device):0;
        if(end<0)goto done;
        if(!append_device(list,&tasks[index].device,error))goto done;
        if(end){ok=1;goto done;}
    }
    ok=1;
done:
    SetEvent(stop);
    for(i=0;i<count;++i)if(tasks[i].thread) {
        WaitForSingleObject(tasks[i].thread,INFINITE);
        mat_serial_trace(list,&tasks[i]);CloseHandle(tasks[i].thread);
    }
    CloseHandle(stop);return ok;
}
