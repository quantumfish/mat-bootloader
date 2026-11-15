#define WIN32_LEAN_AND_MEAN
#include "mat_windows.h"
#include <commdlg.h>
#include <commctrl.h>
#include <dbt.h>
#include <objbase.h>
#include <errno.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>

enum { ID_LOAD = 100, ID_SAVE, ID_VALIDATE, ID_PROGRAM, ID_VERIFY, ID_CANCEL, ID_PROBE, ID_FIND_ALL };
enum { WM_MAT_LOG = WM_APP + 1, WM_MAT_DONE, WM_MAT_STAGE, WM_MAT_DISCOVERED, WM_MAT_SEARCH };
#include "gui_fields.h"

static void append_log(gui_state *g, const wchar_t *message)
{
    size_t count = wcslen(message);
    if (g->log_characters + count + 2u > 200000u) {
        SetWindowTextW(g->log, L"Earlier GUI log omitted; complete backend.log remains in the job directory.\r\n");
        g->log_characters = 100;
    }
    SendMessageW(g->log, EM_SETSEL, (WPARAM)-1, (LPARAM)-1);
    SendMessageW(g->log, EM_REPLACESEL, FALSE, (LPARAM)message);
    SendMessageW(g->log, EM_REPLACESEL, FALSE, (LPARAM)L"\r\n");
    g->log_characters += (unsigned)(count + 2u);
}

static void show_error(gui_state *g, const char *message)
{
    wchar_t wide[2048];
    if (!mat_win_utf8_to_wide(message, wide, 2048)) wcscpy(wide, L"Invalid UTF-8 error text");
    append_log(g, wide);
    SetWindowTextW(g->status, L"Error. See log; no silent fallback.");
    MessageBoxW(g->window, wide, L"MAT BootTool", MB_OK | MB_ICONERROR);
}

#include "gui_form.h"
#include "gui_auto.h"
#include "single_instance.h"

static int choose_file(gui_state *g, int save, wchar_t *path)
{
    OPENFILENAMEW ofn;
    memset(&ofn, 0, sizeof(ofn));
    ofn.lStructSize = sizeof(ofn); ofn.hwndOwner = g->window;
    ofn.lpstrFilter = L"JSON configuration (*.json)\0*.json\0All files\0*.*\0\0";
    ofn.lpstrFile = path; ofn.nMaxFile = MAT_PATH_CAP;
    ofn.lpstrDefExt = L"json";
    ofn.Flags = OFN_EXPLORER | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR |
                (save ? OFN_OVERWRITEPROMPT : OFN_FILEMUSTEXIST);
    return save ? GetSaveFileNameW(&ofn) != 0 : GetOpenFileNameW(&ofn) != 0;
}

static void worker_progress(void *context, const wchar_t *message)
{
    gui_state *g = (gui_state *)context;
    size_t bytes = (wcslen(message) + 1u) * sizeof(wchar_t);
    wchar_t *copy = (wchar_t *)malloc(bytes);
    if (!copy) return;
    memcpy(copy, message, bytes);
    if (!PostMessageW(g->window, WM_MAT_LOG, 0, (LPARAM)copy)) free(copy);
}

typedef struct { int ok; mat_programmer_list list; mat_error error; } gui_search_result;
typedef struct { unsigned percent; wchar_t title[192]; } gui_stage_update;
static void worker_stage(void *context,unsigned percent,const wchar_t *title)
{
    gui_state *g=(gui_state*)context;
    gui_stage_update *update=(gui_stage_update*)calloc(1,sizeof(*update));
    if(!update) return;
    update->percent=percent;wcsncpy(update->title,title,191);
    if(!PostMessageW(g->window,WM_MAT_STAGE,0,(LPARAM)update)) free(update);
}

static DWORD WINAPI worker_main(void *context)
{
    gui_state *g = (gui_state *)context;
    mat_win_result *result;
    if(g->discovering) {
        gui_search_result *search=(gui_search_result*)calloc(1,sizeof(*search));
        if(search) search->ok=(g->search_all?mat_win_discover_for_mcu:mat_win_find_for_mcu)(&search->list,g->search_mcu,g->cancel_event,&search->error);
        if(!PostMessageW(g->window,WM_MAT_DISCOVERED,0,(LPARAM)search)) free(search);
        return 0;
    }
    result = (mat_win_result *)calloc(1, sizeof(*result));
    HRESULT com = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    if (result) mat_win_run(&g->request, result);
    if (SUCCEEDED(com)) CoUninitialize();
    if (!PostMessageW(g->window, WM_MAT_DONE, 0, (LPARAM)result)) free(result);
    return 0;
}

static void enable_controls(gui_state *g, int enabled)
{
    size_t i;int updating=g->updating;g->updating=1;
    for (i = 0; i < FIELD_COUNT; ++i) EnableWindow(g->edits[i], enabled);
    for (i = 0; i < 5u; ++i) EnableWindow(g->buttons[i], enabled);
    EnableWindow(g->buttons[5], !enabled);
    EnableWindow(g->probe_button, enabled);
    EnableWindow(g->buttons[3],enabled&&g->programmer_ready);
    EnableWindow(g->buttons[4],enabled&&g->programmer_ready);
    g->updating=updating;
    if (enabled) refresh_dependencies(g);
}

#include "gui_discovery.h"

static void begin_operation(gui_state *g, mat_operation operation)
{
    mat_error error;
    mat_config config;
    if (g->worker) return;
    if (!collect_config(g, &config, &error)) {
        show_error(g, error.message); return;
    }
    if(!g->programmer_ready||strcmp(config.mcu,g->detected_mcu)) {begin_discovery(g,1);return;}
    detected_programmer_config(&config,&g->detected_programmer);
    if(!confirm_isp_selection(g,&config)){restore_isp_selection(g);refresh_dependencies(g);return;}
    config.shared_isp_pins_confirmed=mat_shared_isp_required(&config)&&g->shared_consent;
    if(!mat_validate_config(&config,operation!=MAT_OPERATION_PROBE,&error)){show_error(g,error.message);return;}
    if (operation == MAT_OPERATION_PROGRAM &&
        MessageBoxW(g->window,
          L"This is a NEW CLEAN INSTALLATION.\n\nALL Flash and EEPROM, including any existing application, will be replaced.\n"
          L"The bootloader, factory stub, EEPROM address, clock fuses and protection will be installed.\n\n"
          L"Confirm the physical target, supply, clock and ISP wiring. Backups are retained, but there is NO automatic rollback.\n\n"
          L"Proceed with complete erasure and programming?",
          L"Confirm destructive factory programming", MB_YESNO | MB_DEFBUTTON2 | MB_ICONWARNING) != IDYES) return;
    g->config = config; display_config(g);
    if(operation==MAT_OPERATION_PROGRAM) SetWindowTextW(g->programmed_id,L"");
    memset(&g->request, 0, sizeof(g->request));
    g->cancel_event = CreateEventW(NULL, TRUE, FALSE, NULL);
    if (!g->cancel_event) { show_error(g, "Cannot create cancellation event"); return; }
    g->request.config = config; g->request.operation = operation;
    g->request.verify_id = 0; g->request.erase_confirmed = operation == MAT_OPERATION_PROGRAM;
    g->request.cancel_event = g->cancel_event; g->request.progress = worker_progress;
    g->request.progress_context = g;g->request.stage=worker_stage;
    g->progress_percent=0;
    SendMessageW(g->progress_bar,PBM_SETSTATE,PBST_NORMAL,0);SendMessageW(g->progress_bar,PBM_SETPOS,0,0);
    enable_controls(g, 0);
    SetWindowTextW(g->status, operation == MAT_OPERATION_PROGRAM ? L"Programming worker active..." :
                   operation == MAT_OPERATION_PROBE ? L"Read-only programmer preflight active..." : L"Read-only verification worker active...");
    g->worker = CreateThread(NULL, 0, worker_main, g, 0, NULL);
    if (!g->worker) {
        CloseHandle(g->cancel_event); g->cancel_event = NULL;
        enable_controls(g, 1); show_error(g, "Cannot create worker thread");
    }
}

static void layout(gui_state *g, int width, int height)
{
    size_t i;
    int column_width=(width-48)/2, label_width=188;
    int form_y=88,row_height=height<800?30:34,help_y=form_y+10*row_height+8;
    int log_y=help_y+75;
    static const int button_x[]={16,110,204,320,460,556};
    static const int button_width[]={88,88,110,134,90,86};
    MoveWindow(g->path_label,16,10,width-32,24,TRUE);
    for(i=0;i<6u;++i) MoveWindow(g->buttons[i],button_x[i],40,button_width[i],30,TRUE);
    MoveWindow(g->probe_button,656,40,170,30,TRUE);
    for(i=0;i<FIELD_COUNT;++i) {
        const field_spec *f=&fields[i];int x=16+f->column*(column_width+16),y=form_y+f->row*row_height;
        int edit_x=x+label_width+4,edit_width=column_width-label_width-8;
        if(f->offset==offsetof(mat_config,led)||f->offset==offsetof(mat_config,de)) edit_width=52;
        if(f->inline_position==1) {x=edit_x+60;label_width=72;edit_x=x+76;edit_width=column_width-188-8-60-76;}
        if(f->inline_position==2) {x=edit_x+60;label_width=0;edit_x=x;edit_width=column_width-188-8-60;}
        MoveWindow(g->labels[i],x,y+5,label_width,24,TRUE);
        MoveWindow(g->edits[i],edit_x,y,edit_width,
                   f->kind==FIELD_CHOICE_TEXT||f->kind==FIELD_CHOICE_UINT?180:28,TRUE);
        label_width=188;
    }
    MoveWindow(g->programmer_summary,16+column_width+16,form_y+5*row_height,column_width,4*row_height,TRUE);
    MoveWindow(g->programmed_id,16+column_width+16,form_y+9*row_height,column_width,24,TRUE);
    MoveWindow(g->fuse_summary,16,help_y,width-32,23,TRUE);
    MoveWindow(g->status,16,help_y+25,width-32,22,TRUE);
    MoveWindow(g->progress_bar,16,help_y+50,width-32,18,TRUE);
    MoveWindow(g->log,16,log_y,width-32,height-log_y-16>48?height-log_y-16:48,TRUE);
}

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam, LPARAM lparam)
{
    gui_state *g = (gui_state *)GetWindowLongPtrW(window, GWLP_USERDATA);
    if (message == WM_NCCREATE) {
        CREATESTRUCTW *create = (CREATESTRUCTW *)lparam;
        g = (gui_state *)create->lpCreateParams; g->window = window;
        SetWindowLongPtrW(window, GWLP_USERDATA, (LONG_PTR)g);
    }
    if (!g) return DefWindowProcW(window, message, wparam, lparam);
    switch (message) {
    case WM_CREATE: {
        static const wchar_t *const button_labels[] = { L"Load JSON", L"Save JSON", L"Validate / plan", L"Program + Verify", L"Verify", L"Cancel" };
        size_t i;
        {HDC dc=GetDC(window);int dpi=dc?GetDeviceCaps(dc,LOGPIXELSY):96;
         if(dc) ReleaseDC(window,dc);
         g->font=CreateFontW(-MulDiv(105,dpi,720),0,0,0,FW_NORMAL,FALSE,FALSE,FALSE,
                            DEFAULT_CHARSET,OUT_DEFAULT_PRECIS,CLIP_DEFAULT_PRECIS,CLEARTYPE_QUALITY,DEFAULT_PITCH,L"Segoe UI");
         if(!g->font) g->font=(HFONT)GetStockObject(DEFAULT_GUI_FONT);}
        g->path_label = CreateWindowW(L"STATIC", L"", WS_CHILD | WS_VISIBLE | SS_PATHELLIPSIS, 0, 0, 0, 0, window, NULL, NULL, NULL);
        for (i = 0; i < 6u; ++i) g->buttons[i] = CreateWindowW(L"BUTTON", button_labels[i],
            WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, 0, 0, 0, 0, window, (HMENU)(INT_PTR)(ID_LOAD + i), NULL, NULL);
        g->probe_button = CreateWindowW(L"BUTTON", L"Find programmer", WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_SPLITBUTTON,
            0, 0, 0, 0, window, (HMENU)(INT_PTR)ID_PROBE, NULL, NULL);
        for (i = 0; i < FIELD_COUNT; ++i) {
            const field_spec *f = &fields[i];
            DWORD style = WS_CHILD | WS_VISIBLE | WS_TABSTOP;
            g->labels[i] = CreateWindowW(L"STATIC", f->label, WS_CHILD | WS_VISIBLE, 0, 0, 0, 0, window, NULL, NULL, NULL);
            if (f->kind == FIELD_CHOICE_TEXT || f->kind == FIELD_CHOICE_UINT) {
                g->edits[i] = CreateWindowW(L"COMBOBOX", L"", style | CBS_DROPDOWNLIST | WS_VSCROLL,
                    0, 0, 0, 0, window, (HMENU)(INT_PTR)(1000u + i), NULL, NULL);
            } else if (f->kind == FIELD_BOOL) {
                g->edits[i] = CreateWindowW(L"BUTTON", L"", style | BS_AUTOCHECKBOX,
                                           0, 0, 0, 0, window, (HMENU)(INT_PTR)(1000u + i), NULL, NULL);
            } else {
                style |= ES_AUTOHSCROLL | (f->readonly ? ES_READONLY : 0);
                g->edits[i] = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", style,
                                              0, 0, 0, 0, window, (HMENU)(INT_PTR)(1000u + i), NULL, NULL);
                SendMessageW(g->edits[i], EM_SETLIMITTEXT, f->kind == FIELD_TEXT ? f->capacity - 1u : 32u, 0);
            }
            SendMessageW(g->labels[i], WM_SETFONT, (WPARAM)g->font, TRUE);
            SendMessageW(g->edits[i], WM_SETFONT, (WPARAM)g->font, TRUE);
        }
        g->programmer_summary=CreateWindowW(L"STATIC",L"Programmer (automatic)",WS_CHILD|WS_VISIBLE|SS_EDITCONTROL,0,0,0,0,window,NULL,NULL,NULL);
        SendMessageW(g->programmer_summary,WM_SETFONT,(WPARAM)g->font,TRUE);
        g->programmed_id=CreateWindowW(L"STATIC",L"",WS_CHILD|WS_VISIBLE,0,0,0,0,window,NULL,NULL,NULL);
        SendMessageW(g->programmed_id,WM_SETFONT,(WPARAM)g->font,TRUE);
        g->fuse_summary=CreateWindowW(L"STATIC",L"Fuses are calculated automatically.",WS_CHILD|WS_VISIBLE,0,0,0,0,window,NULL,NULL,NULL);
        SendMessageW(g->fuse_summary,WM_SETFONT,(WPARAM)g->font,TRUE);
        g->progress_bar=CreateWindowExW(0,PROGRESS_CLASSW,L"Operation progress",WS_CHILD|WS_VISIBLE,0,0,0,0,window,NULL,NULL,NULL);
        SendMessageW(g->progress_bar,PBM_SETRANGE32,0,100);
        g->boot_tip=CreateWindowExW(WS_EX_TOPMOST,TOOLTIPS_CLASSW,NULL,WS_POPUP|TTS_ALWAYSTIP|TTS_NOPREFIX,0,0,0,0,window,NULL,NULL,NULL);
        if(g->boot_tip){
            TOOLINFOW tool;memset(&tool,0,sizeof(tool));tool.cbSize=sizeof(tool);tool.uFlags=TTF_IDISHWND|TTF_SUBCLASS;
            tool.hwnd=window;tool.uId=(UINT_PTR)CTRL(g,bootloader_version);
            mat_win_utf8_to_wide(MAT_BOOT_VERSION,g->boot_tip_text,160);tool.lpszText=g->boot_tip_text;
            SendMessageW(g->boot_tip,TTM_ADDTOOLW,0,(LPARAM)&tool);SendMessageW(g->boot_tip,TTM_SETMAXTIPWIDTH,0,650);
        }
        g->status = CreateWindowW(L"STATIC", L"Automatic programmer detection starts when the window opens.", WS_CHILD | WS_VISIBLE,
                                  0, 0, 0, 0, window, NULL, NULL, NULL);
        g->log = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", WS_CHILD | WS_VISIBLE | WS_VSCROLL | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL,
                                 0, 0, 0, 0, window, NULL, NULL, NULL);
        SendMessageW(g->log, EM_SETLIMITTEXT, 210000, 0);
        for (i = 0; i < 6u; ++i) SendMessageW(g->buttons[i], WM_SETFONT, (WPARAM)g->font, TRUE);
        SendMessageW(g->path_label, WM_SETFONT, (WPARAM)g->font, TRUE);
        SendMessageW(g->probe_button, WM_SETFONT, (WPARAM)g->font, TRUE);
        SendMessageW(g->status, WM_SETFONT, (WPARAM)g->font, TRUE);
        SendMessageW(g->log, WM_SETFONT, (WPARAM)g->font, TRUE);
        enable_controls(g, 1); display_config(g);
        append_log(g, L"Select the exact MCU variant. Factory install replaces the whole application and EEPROM. Verify compares the factory image, not later application firmware.");

        return 0;
    }
    case WM_GETMINMAXINFO: {
        MINMAXINFO *limits = (MINMAXINFO *)lparam;
        RECT work;
        int width = 920, height = 700;
        if (SystemParametersInfoW(SPI_GETWORKAREA, 0, &work, 0)) {
            if (width > work.right - work.left) width = work.right - work.left;
            if (height > work.bottom - work.top) height = work.bottom - work.top;
        }
        limits->ptMinTrackSize.x = width; limits->ptMinTrackSize.y = height; return 0;
    }
    case WM_SIZE: layout(g, LOWORD(lparam), HIWORD(lparam)); return 0;
    case WM_DEVICECHANGE:
        if(wparam==DBT_DEVICEARRIVAL||wparam==DBT_DEVICEREMOVECOMPLETE||wparam==DBT_DEVNODES_CHANGED) SetTimer(window,1,700,NULL);
        return 0;
    case WM_TIMER:
        if(wparam==1){KillTimer(window,1);begin_discovery(g,0);}return 0;
    case WM_MAT_SEARCH: begin_discovery(g,(int)wparam);return 0;
    case WM_NOTIFY: {
        NMHDR *notice=(NMHDR*)lparam;
        if(notice->idFrom==ID_PROBE&&notice->code==BCN_DROPDOWN&&!g->worker) {
            NMBCDROPDOWN *dropdown=(NMBCDROPDOWN*)lparam;
            HMENU menu=CreatePopupMenu();POINT point={dropdown->rcButton.left,dropdown->rcButton.bottom};int command;
            if(!menu)return 0;
            AppendMenuW(menu,MF_STRING,ID_FIND_ALL,L"Find all programmers...");
            ClientToScreen(g->probe_button,&point);
            command=TrackPopupMenu(menu,TPM_RETURNCMD|TPM_LEFTALIGN,point.x,point.y,0,window,NULL);
            DestroyMenu(menu);
            if(command==ID_FIND_ALL)begin_discovery(g,2);
            return 0;
        }
        break;
    }
    case WM_COMMAND: {
        unsigned id = LOWORD(wparam);
        mat_error error;
        mat_config config;
        wchar_t *path;
        if (g->updating) return 0;
        if(id>=1000u&&id<1000u+FIELD_COUNT&&HIWORD(wparam)==CBN_SELCHANGE&&
           fields[id-1000u].offset==offsetof(mat_config,mcu)) {
            if(!change_mcu(g,&error)){show_error(g,error.message);return 0;}
            begin_discovery(g,0);return 0;
        }
        if(id>=1000u&&id<1000u+FIELD_COUNT&&HIWORD(wparam)==CBN_SELCHANGE&&
           fields[id-1000u].offset==offsetof(mat_config,de_enabled)) {
            if(!change_mcu(g,&error))show_error(g,error.message);
            return 0;
        }
        if(id>=1000u&&id<1000u+FIELD_COUNT&&
           ((HIWORD(wparam)==EN_KILLFOCUS&&(fields[id-1000u].offset==offsetof(mat_config,de)||fields[id-1000u].offset==offsetof(mat_config,led)))||
            (HIWORD(wparam)==BN_CLICKED&&fields[id-1000u].offset==offsetof(mat_config,led_enabled)))) {
            if(read_form(g,&config,&error,0)&&!confirm_isp_selection(g,&config)) restore_isp_selection(g);
            refresh_dependencies(g);return 0;
        }
        if (id>=1000u && id<1000u+FIELD_COUNT &&
            (HIWORD(wparam)==CBN_SELCHANGE || HIWORD(wparam)==BN_CLICKED ||
             (HIWORD(wparam)==EN_CHANGE &&
              (fields[id-1000u].offset==offsetof(mat_config,supply_mv) ||
               fields[id-1000u].offset==offsetof(mat_config,de) ||
               fields[id-1000u].offset==offsetof(mat_config,led))))) {
            refresh_dependencies(g);
            if(fields[id-1000u].offset==offsetof(mat_config,mcu)) begin_discovery(g,0);
            return 0;
        }
        if (HIWORD(wparam) != BN_CLICKED) break;
        if (id == ID_CANCEL && g->worker) {
            SetEvent(g->cancel_event);
            SetWindowTextW(g->status, L"Cancel requested; current backend command finishes first. No rollback.");
            EnableWindow(g->buttons[5], FALSE); return 0;
        }
        if (g->worker) return 0;
        if (id == ID_PROGRAM) { begin_operation(g, MAT_OPERATION_PROGRAM); return 0; }
        if (id == ID_VERIFY) { begin_operation(g, MAT_OPERATION_VERIFY); return 0; }
        if (id == ID_PROBE) { begin_discovery(g,1); return 0; }
        if (id == ID_VALIDATE) {
            if (!collect_config(g, &config, &error)) { show_error(g, error.message); return 0; }
            g->config = config; display_config(g);
            append_log(g, L"Offline validation passed. Plan: preflight -> real UTC ID reservation -> chip erase -> full Flash/EEPROM -> supported extended fuse -> HF then LF fuse -> full readback -> lock EF last.");

            SetWindowTextW(g->status, L"Configuration valid. No hardware/journal was accessed."); return 0;
        }
        if (id != ID_LOAD && id != ID_SAVE) break;
        if (id == ID_SAVE && !collect_config(g, &config, &error)) { show_error(g, error.message); return 0; }
        path = (wchar_t *)calloc(MAT_PATH_CAP, sizeof(wchar_t));
        if (!path) { show_error(g, "Out of memory"); return 0; }
        wcscpy(path, g->path);
        if(id==ID_SAVE && !*path) mat_win_utf8_to_wide(config.profile_name,path,MAT_PATH_CAP);
        if (choose_file(g, id == ID_SAVE, path)) {
            int ok=1,migrated=0,upgraded=0;
            if(id==ID_LOAD) {
                ok=mat_win_read_config(path,&config,&error);
                if(ok && !strcmp(config.bootloader_version,"mat-guard24-discovery01-id24-256-r1") &&
                   !strcmp(config.template_source_sha256,"3fe5dcf53d611cfcbe27b275fafc5587d778ed53812481d7177535f4e5a85910")) {
                    strcpy(config.bootloader_version,MAT_BOOT_VERSION);strcpy(config.template_source_sha256,MAT_SOURCE_SHA256);
                    config.board_confirmed=0;config.shared_isp_pins_confirmed=0;migrated=1;
                }
                if(ok) ok=mat_config_upgrade_known_boot_metadata(&config,&upgraded,&error);
            }
            if(ok) ok=profile_from_path(path,&config,&error);
            if(ok) ok=mat_validate_config(&config,0,&error);
            if(ok&&id==ID_LOAD&&!confirm_isp_selection(g,&config)) ok=-1;
            if(ok>0 && id==ID_SAVE) ok=mat_win_save_config(path,&config,GetFileAttributesW(path)!=INVALID_FILE_ATTRIBUTES,&error);
            if(ok==0) show_error(g,error.message);
            else if(ok>0) {
                g->config=config;wcscpy(g->path,path);display_config(g);
                if(id==ID_LOAD) {clear_detected_programmer(g,L"Programmer (automatic)\r\nChecking devices for the loaded profile...");PostMessageW(window,WM_MAT_SEARCH,0,0);}
                if(migrated) append_log(g,L"Imported r1 settings into r2-holdbreak. Save JSON to keep the upgraded profile.");
                if(upgraded) append_log(g,L"Recognized legacy profile upgraded to the current BootTool 0.5 bootloader; board settings preserved. Save JSON to keep the upgraded profile.");
                SetWindowTextW(g->status,id==ID_LOAD?L"Configuration loaded; profile name follows its JSON file. No hardware accessed.":
                                                                   L"Configuration saved; profile name matches its JSON file.");
            }
        }
        free(path); return 0;
    }
    case WM_MAT_LOG: {
        wchar_t *text = (wchar_t *)lparam;
        if (text) { append_log(g, text); free(text); } return 0;
    }
    case WM_MAT_DONE: {
        mat_win_result *result = (mat_win_result *)lparam;
        wchar_t text[2048];
        finish_worker(g);
        if (!result) { show_error(g, "Worker could not allocate a result"); return 0; }
        show_programmed_id(g,result);
        if (mat_win_utf8_to_wide(result->message, text, 2048)) append_log(g, text);
        if (*result->job_directory) { append_log(g, L"Retained job directory:"); append_log(g, result->job_directory); }
        SetWindowTextW(g->status, result->exit_code == MAT_EXIT_OK ? L"Completed successfully. See operation result in the log." :
                       L"Stopped or failed. Inspect retained job log; no automatic rollback.");
        SendMessageW(g->progress_bar,PBM_SETSTATE,result->exit_code==MAT_EXIT_OK?PBST_NORMAL:result->exit_code==MAT_EXIT_CANCELLED?PBST_PAUSED:PBST_ERROR,0);
        if(result->exit_code==MAT_EXIT_OK){g->progress_percent=100;SendMessageW(g->progress_bar,PBM_SETPOS,100,0);}
        free(result);
        if(g->rescan_pending) PostMessageW(window,WM_MAT_SEARCH,0,0);
        return 0;
    }
    case WM_MAT_STAGE: {
        gui_stage_update *update=(gui_stage_update*)lparam;
        if(update){wchar_t text[256];g->progress_percent=update->percent;
            SendMessageW(g->progress_bar,PBM_SETPOS,update->percent,0);
            swprintf(text,256,L"%u%% — %ls",update->percent,update->title);SetWindowTextW(g->status,text);free(update);}
        return 0;
    }
    case WM_MAT_ACTIVATE: mat_gui_activate(window);return 0;
    case WM_MAT_DISCOVERED: {
        gui_search_result *search=(gui_search_result*)lparam;
        int was_cancelled=g->cancel_event&&WaitForSingleObject(g->cancel_event,0)==WAIT_OBJECT_0;
        finish_worker(g);SendMessageW(g->progress_bar,PBM_SETPOS,0,0);
        if(was_cancelled) {SetWindowTextW(g->status,L"Programmer search cancelled.");SetWindowTextW(g->programmer_summary,L"Поиск программаторов отменён.");}
        else if(!search) {SetWindowTextW(g->programmer_summary,L"Ошибка поиска программаторов.");show_error(g,"Cannot allocate programmer search result");}
        else if(!search->ok){SetWindowTextW(g->programmer_summary,L"Ошибка поиска программаторов. Подробности в журнале.");append_log(g,L"Programmer search failed.");if(g->search_manual) show_error(g,search->error.message);else SetWindowTextW(g->status,L"Programmer search failed. Use Find programmer to retry.");}
        else if(!search->list.count){show_no_programmer(g,&search->list);SetWindowTextW(g->status,L"No USBasp, STK500 or ArduinoISP identified. Check the programmer and target connection.");
            if(g->search_manual) MessageBoxW(window,L"USBasp, STK500 или ArduinoISP не найдены. Проверьте подключение платы, программатора и занятость COM-порта.",L"Find programmer",MB_OK|MB_ICONINFORMATION);}
        else {int selected=mat_win_choose_programmer(g->window,&search->list);
            if(selected>=0){apply_programmer(g,&search->list.devices[selected]);SetWindowTextW(g->status,L"Programmer selected. Program includes full Verify.");}
            else {
                if(selected==-2) {unsigned i;show_no_target(g,&search->list);for(i=0;i<search->list.count;++i)append_log(g,search->list.devices[i].label);}
                else SetWindowTextW(g->programmer_summary,L"Выбор программатора отменён.");
                SetWindowTextW(g->status,selected==-2?L"No programmer has the selected MCU responding. Connect the target and use Find programmer.":L"Programmer selection cancelled. Use Find programmer to choose a device.");
            }}
        if(search&&*search->list.trace)append_log(g,search->list.trace);
        if(search&&*search->list.diagnostics)append_log(g,search->list.diagnostics);
        free(search);
        if(g->rescan_pending) PostMessageW(window,WM_MAT_SEARCH,0,0);
        return 0;
    }
    case WM_CLOSE:
        if (g->worker) {
            SetEvent(g->cancel_event);
            MessageBoxW(window, L"Cancellation requested. The current backend command must finish first.\n"
                        L"Do not disconnect power/programmer. The window remains open until the worker stops.",
                        L"MAT BootTool", MB_OK | MB_ICONWARNING);
            return 0;
        }
        DestroyWindow(window); return 0;
    case WM_DESTROY: PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(window, message, wparam, lparam);
}

int mat_win_gui(HINSTANCE instance)
{
    WNDCLASSEXW wc;
    HANDLE instance_lock=NULL;
    int instance_result=mat_gui_enter(&instance_lock);
    if(instance_result<=0) return instance_result==0?MAT_EXIT_OK:MAT_EXIT_INTERNAL;
    HWND window;
    MSG message;
    RECT work;
    int width = 940, height = 800;
    gui_state *g = (gui_state *)calloc(1, sizeof(*g));
    HRESULT com = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    int code = MAT_EXIT_INTERNAL, message_result = 0;
    if (!g) goto done;
    {INITCOMMONCONTROLSEX controls={sizeof(controls),ICC_PROGRESS_CLASS|ICC_STANDARD_CLASSES};if(!InitCommonControlsEx(&controls)) goto done;}
    mat_config_defaults(&g->config);g->accepted_pins=g->config;
    memset(&wc, 0, sizeof(wc)); wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = window_proc; wc.hInstance = instance;
    wc.hCursor = LoadCursorW(NULL, IDC_ARROW); wc.hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1);
    wc.lpszClassName = L"MATBootToolWindow";
    if (!RegisterClassExW(&wc)) goto done;
    if (SystemParametersInfoW(SPI_GETWORKAREA, 0, &work, 0)) {
        if (width > work.right - work.left) width = work.right - work.left;
        if (height > work.bottom - work.top) height = work.bottom - work.top;
    }
    window = CreateWindowExW(0, wc.lpszClassName, L"MAT BootTool 0.5.0 - AVR factory installer",
                              WS_OVERLAPPEDWINDOW, CW_USEDEFAULT, CW_USEDEFAULT, width, height,
                              NULL, NULL, instance, g);
    if (!window) goto done;
    ShowWindow(window, SW_SHOWNORMAL); UpdateWindow(window);
    PostMessageW(window,WM_MAT_SEARCH,0,0);
    while ((message_result = (int)GetMessageW(&message, NULL, 0, 0)) > 0) {
        if (!IsDialogMessageW(window, &message)) { TranslateMessage(&message); DispatchMessageW(&message); }
    }
    code = message_result < 0 ? MAT_EXIT_INTERNAL : MAT_EXIT_OK;
done:
    /* WM_CLOSE normally defers exit until WM_MAT_DONE. A GetMessage error or
     * unexpected WM_QUIT must not free the worker's request/progress context.
     * Request cancellation, then let the current backend command finish. */
    if (g && g->worker) {
        code = MAT_EXIT_INTERNAL;
        if (g->cancel_event) SetEvent(g->cancel_event);
        if (WaitForSingleObject(g->worker, INFINITE) != WAIT_OBJECT_0) {
            /* Do not free a possibly live context. Process teardown reclaims it;
             * importantly, this failure is never reported as successful. */
            if (SUCCEEDED(com)) CoUninitialize();
            mat_gui_leave(instance_lock);return MAT_EXIT_INTERNAL;
        }
        CloseHandle(g->worker);
        g->worker = NULL;
    }
    if (g && g->cancel_event) {
        CloseHandle(g->cancel_event);
        g->cancel_event = NULL;
    }
    if (g && g->window) {
        /* Worker messages transfer ownership of their heap-allocated payloads.
         * On an error exit the normal message handlers no longer drain them. */
        while (PeekMessageW(&message, g->window, WM_MAT_LOG, WM_MAT_DISCOVERED, PM_REMOVE))
            free((void *)message.lParam);
        if (IsWindow(g->window)) DestroyWindow(g->window);
    }
    if (message_result < 0)
        MessageBoxW(NULL, L"The Windows message loop failed. The worker was stopped before its context was released.\n"
                    L"This is not a successful programming result; inspect the retained job logs and target state.",
                    L"MAT BootTool internal error", MB_OK | MB_ICONERROR);
    if (SUCCEEDED(com)) CoUninitialize();
    if(g && g->font && g->font!=(HFONT)GetStockObject(DEFAULT_GUI_FONT)) DeleteObject(g->font);
    free(g);mat_gui_leave(instance_lock); return code;
}
