static void apply_programmer(gui_state *g,const mat_programmer_device *device)
{
    mat_win_remember_programmer(device);
    use_detected_programmer(g,device);refresh_dependencies(g);
    append_log(g,device->label);
    if(!strcmp(device->type,"arduino_as_isp")) append_log(g,L"ArduinoISP identity confirmed: AVR ISP, HW=2, SW=1.18. PC baud detected; ISP SCK remains fixed by its sketch.");
}

static void finish_worker(gui_state *g)
{
    if(g->worker){CloseHandle(g->worker);g->worker=NULL;}
    if(g->cancel_event){CloseHandle(g->cancel_event);g->cancel_event=NULL;}
    SendMessageW(g->progress_bar,PBM_SETMARQUEE,FALSE,0);
    SetWindowLongPtrW(g->progress_bar,GWL_STYLE,GetWindowLongPtrW(g->progress_bar,GWL_STYLE)&~PBS_MARQUEE);
    g->discovering=0;g->search_stopping=0;enable_controls(g,1);
}

static void begin_discovery(gui_state *g,int manual)
{
    if(g->worker){if(!g->search_stopping)g->rescan_pending=1;return;}
    SetWindowTextW(g->log,L"");g->log_characters=0;
    clear_detected_programmer(g,L"Programmer (automatic)\r\nSearching and checking the selected MCU...");
    g->rescan_pending=0;g->search_stopping=0;g->search_manual=manual!=0;g->search_all=manual==2;g->discovering=1;
    strcpy(g->search_mcu,g->config.mcu);
    {size_t i;for(i=0;i<FIELD_COUNT;++i)if(fields[i].offset==offsetof(mat_config,mcu)) {
        LRESULT selected=SendMessageW(g->edits[i],CB_GETCURSEL,0,0),key;
        if(selected>=0){key=SendMessageW(g->edits[i],CB_GETITEMDATA,(WPARAM)selected,0);
            if(key>=0&&(size_t)key<fields[i].choice_count)strcpy(g->search_mcu,fields[i].choices[key].text);}
    }}
    g->cancel_event=CreateEventW(NULL,TRUE,FALSE,NULL);
    if(!g->cancel_event){g->discovering=0;show_error(g,"Cannot start programmer discovery");return;}
    enable_controls(g,0);
    SendMessageW(g->progress_bar,PBM_SETSTATE,PBST_NORMAL,0);SendMessageW(g->progress_bar,PBM_SETPOS,0,0);
    SetWindowLongPtrW(g->progress_bar,GWL_STYLE,GetWindowLongPtrW(g->progress_bar,GWL_STYLE)|PBS_MARQUEE);
    SendMessageW(g->progress_bar,PBM_SETMARQUEE,TRUE,40);
    SetWindowTextW(g->status,L"Searching programmers and checking selected MCU signatures...");
    g->worker=CreateThread(NULL,0,worker_main,g,0,NULL);
    if(!g->worker){finish_worker(g);show_error(g,"Cannot create discovery worker");}
}
