#include "target_signature.h"
#define MAT_PROGRAMMER_SUMMARY_CAP (1024u+MAT_PROGRAMMER_LIMIT*320u)
/* Use exactly the transport defaults which passed the discovery signature
 * check. Saved JSON transport settings never override a detected device. */
static void detected_programmer_config(mat_config *config,const mat_programmer_device *device)
{
    mat_config defaults;mat_config_defaults(&defaults);
    strcpy(config->programmer,device->type);
    strcpy(config->programmer_port,device->port);
    config->programmer_baud=device->serial_baud?device->serial_baud:defaults.programmer_baud;
    config->isp_sck_hz=defaults.isp_sck_hz;
    strcpy(config->usbasp_sck_mode,"auto");
    strcpy(config->arduino_variant,device->native_usb?"native_usb":"classic");
    /* A successful signature check used this classic Arduino without a reset
     * pulse, using the same stk500v1 connection as Program/Verify. */
    config->arduino_autoreset_disabled=!strcmp(device->type,"arduino_as_isp")&&
        !device->native_usb&&device->target_checked&&device->target_matches;
}

static void clear_detected_programmer(gui_state *g,const wchar_t *message)
{
    g->programmer_ready=0;g->detected_mcu[0]=0;
    SetWindowTextW(g->programmed_id,L"");
    SetWindowTextW(g->programmer_summary,message);
    EnableWindow(g->buttons[2],FALSE);EnableWindow(g->buttons[3],FALSE);
}

static void use_detected_programmer(gui_state *g,const mat_programmer_device *device)
{
    wchar_t summary[512],mcu[24];
    g->detected_programmer=*device;
    strcpy(g->detected_mcu,g->search_mcu);
    g->programmer_ready=device->target_checked&&device->target_matches;
    detected_programmer_config(&g->config,device);
    mat_win_utf8_to_wide(g->detected_mcu,mcu,24);
    swprintf(summary,512,L"Programmer (automatic)\r\n%ls\r\nMCU: %ls",device->label,mcu);
    SetWindowTextW(g->programmer_summary,summary);
    refresh_dependencies(g);
}

/* Only a completed factory Program+Verify publishes the programmed ID. */
static void show_programmed_id(gui_state *g,const mat_win_result *result)
{
    wchar_t text[32]=L"";
    if(g->request.operation!=MAT_OPERATION_PROGRAM)return;
    if(result->exit_code==MAT_EXIT_OK&&result->device_id&&result->device_id<0xffffffu)
        swprintf(text,32,L"ID: %06X",result->device_id);
    SetWindowTextW(g->programmed_id,text);
}

/* Keep programmer identification distinct from its target's response. */
static void show_no_target(gui_state *g,const mat_programmer_list *list)
{
    wchar_t text[MAT_PROGRAMMER_SUMMARY_CAP],mcu[24];size_t used;unsigned i;
    mat_win_utf8_to_wide(g->search_mcu,mcu,24);
    swprintf(text,MAT_PROGRAMMER_SUMMARY_CAP,L"Selected MCU: %ls\r\nNo verified match. Programmers found: %u.\r\n",mcu,list->count);
    used=wcslen(text);
    for(i=0;i<list->count;++i) {
        wchar_t type[32],port[128],target[96];
        mat_win_utf8_to_wide(list->devices[i].type,type,32);
        mat_win_utf8_to_wide(list->devices[i].port,port,128);
        mat_target_description(&list->devices[i],target,96);
        swprintf(text+used,MAT_PROGRAMMER_SUMMARY_CAP-used,L"%ls (%ls): %ls%ls\r\n",type,port,target,
            mat_target_differs(&list->devices[i],g->search_mcu)?L" — different MCU":list->devices[i].signature_valid?L" — check failed":L"");
        used=wcslen(text);
    }
    SetWindowTextW(g->programmer_summary,text);
}

/* Keep other observed targets visible even when a matching target was found.
 * This reports only candidates already checked by the quick/full search. */
static void show_other_targets(gui_state *g,const mat_programmer_list *list)
{
    wchar_t text[MAT_PROGRAMMER_SUMMARY_CAP];size_t used;unsigned i,count=0;
    GetWindowTextW(g->programmer_summary,text,MAT_PROGRAMMER_SUMMARY_CAP);
    used=wcslen(text);
    for(i=0;i<list->count;++i) {
        const mat_programmer_device *device=&list->devices[i];wchar_t type[32],port[128],target[96];
        if(!device->target_checked||device->target_matches||!mat_target_differs(device,g->search_mcu))continue;
        mat_win_utf8_to_wide(device->type,type,32);mat_win_utf8_to_wide(device->port,port,128);
        mat_target_description(device,target,96);
        swprintf(text+used,MAT_PROGRAMMER_SUMMARY_CAP-used,L"%ls%ls (%ls): %ls\r\n",
            count++?L"":L"\r\nOther MCUs found:\r\n",type,port,target);used=wcslen(text);
    }
    if(count)SetWindowTextW(g->programmer_summary,text);
}

static void show_no_programmer(gui_state *g,const mat_programmer_list *list)
{
    (void)list;
    SetWindowTextW(g->programmer_summary,L"No programmers found.");
}
