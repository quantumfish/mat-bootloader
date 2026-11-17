/* One search control: find while idle, stop while discovery is running. */
static void update_search_button(gui_state *g,int enabled)
{
    BUTTON_SPLITINFO split;
    memset(&split,0,sizeof(split));split.mask=BCSIF_STYLE;
    split.uSplitStyle=g->discovering?BCSS_NOSPLIT:0;
    SendMessageW(g->probe_button,BCM_SETSPLITINFO,0,(LPARAM)&split);
    SetWindowTextW(g->probe_button,g->discovering?
        (g->search_stopping?L"Stopping...":L"Stop search"):L"Find programmer");
    EnableWindow(g->probe_button,g->discovering?!g->search_stopping:enabled);
}

static void enable_controls(gui_state *g,int enabled)
{
    size_t i;int updating=g->updating;g->updating=1;
    for(i=0;i<FIELD_COUNT;++i)EnableWindow(g->edits[i],enabled||g->discovering);
    for(i=0;i<COUNT(g->buttons);++i)EnableWindow(g->buttons[i],enabled);
    update_search_button(g,enabled);
    EnableWindow(g->buttons[2],enabled&&g->programmer_ready);
    EnableWindow(g->buttons[3],enabled&&g->programmer_ready);
    g->updating=updating;
    if(enabled||g->discovering)refresh_dependencies(g);
}

static int stop_discovery(gui_state *g)
{
    if(!g->worker||!g->discovering)return 0;
    g->search_stopping=1;g->rescan_pending=0;
    KillTimer(g->window,1);
    if(g->cancel_event)SetEvent(g->cancel_event);
    SetWindowTextW(g->status,L"Stopping programmer search...");
    update_search_button(g,0);
    return 1;
}

static int defer_close(gui_state *g)
{
    if(!g->worker)return 0;
    if(!stop_discovery(g))SetWindowTextW(g->status,
        L"An operation is running. Wait for it to finish before closing the window.");
    return 1;
}
