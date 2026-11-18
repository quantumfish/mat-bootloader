/* Exercise the production form logic with in-memory controls. No windows,
 * input injection, programmer, files or identity journal are opened. */
#include "mat_windows.h"
#include <commctrl.h>
#include <assert.h>
#include <errno.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>
typedef struct {
    wchar_t text[12000],items[16][128];
    LPARAM keys[16];
    int count,selected,checked,enabled,no_split;
} fake_control;
static fake_control *control(HWND h) { assert(h);return (fake_control*)h; }
static LRESULT fake_send(HWND h,UINT message,WPARAM w,LPARAM l) {
    fake_control *c=control(h);
    switch(message) {
    case CB_RESETCONTENT:c->count=0;c->selected=-1;return 0;
    case CB_ADDSTRING:assert(c->count<16);wcscpy(c->items[c->count],(const wchar_t*)l);return c->count++;
    case CB_SETITEMDATA:assert(w<(WPARAM)c->count);c->keys[w]=l;return 0;
    case CB_GETITEMDATA:assert(w<(WPARAM)c->count);return c->keys[w];
    case CB_SETCURSEL:c->selected=(int)w;return c->selected;
    case CB_GETCURSEL:return c->selected;
    case BM_SETCHECK:c->checked=(int)w;return 0;
    case BM_GETCHECK:return c->checked;
    case BCM_SETSPLITINFO:{const BUTTON_SPLITINFO *split=(const BUTTON_SPLITINFO*)l;
        assert(split->mask==BCSIF_STYLE);c->no_split=(split->uSplitStyle&BCSS_NOSPLIT)!=0;return TRUE;}
    default:assert(0);return 0;
    }
}
static BOOL fake_set_text(HWND h,LPCWSTR text) {wcscpy(control(h)->text,text);return TRUE;}
static int fake_text_length(HWND h) {return (int)wcslen(control(h)->text);}
static int fake_get_text(HWND h,LPWSTR text,int count) {
    wcsncpy(text,control(h)->text,(size_t)count-1);text[count-1]=0;return (int)wcslen(text);
}
static BOOL fake_enable(HWND h,BOOL enabled) {control(h)->enabled=enabled;return TRUE;}
static HWND fake_focus(HWND h) {return h;}
static BOOL fake_invalidate(HWND h,const RECT *rect,BOOL erase) {
    (void)control(h);assert(!rect&&erase);return TRUE;
}
static unsigned killed_timers;
static BOOL fake_kill_timer(HWND window,UINT_PTR id) {(void)window;assert(id==1);++killed_timers;return TRUE;}
static int modal_answer=IDNO,modal_count;
static wchar_t last_modal[1024];
static int fake_modal(HWND window,LPCWSTR text,LPCWSTR title,UINT flags) {
    (void)window;(void)title;assert(flags&MB_YESNO);assert(wcsstr(text,L"ISP"));wcscpy(last_modal,text);++modal_count;return modal_answer;
}
#define MessageBoxW fake_modal
#define SendMessageW fake_send
#define SetWindowTextW fake_set_text
#define GetWindowTextLengthW fake_text_length
#define GetWindowTextW fake_get_text
#define EnableWindow fake_enable
#define SetFocus fake_focus
#define KillTimer fake_kill_timer
#define InvalidateRect fake_invalidate
#include "../gui_fields.h"
#include "../gui_form.h"
#include "../gui_auto.h"
#include "../gui_actions.h"
static void select_key(HWND h,LPARAM key) {
    int i;fake_control *c=control(h);
    for(i=0;i<c->count;++i) if(c->keys[i]==key){c->selected=i;return;}
    assert(0);
}
static int has_key(HWND h,LPARAM key) {
    int i;fake_control *c=control(h);
    for(i=0;i<c->count;++i) if(c->keys[i]==key)return 1;
    return 0;
}
int main(void) {
    gui_state g;static fake_control controls[FIELD_COUNT],extra[11];size_t i;
    mat_config c;mat_error error;const field_spec *led=NULL,*level=NULL;
    memset(&g,0,sizeof(g));memset(controls,0,sizeof(controls));memset(extra,0,sizeof(extra));
    for(i=0;i<FIELD_COUNT;++i){g.edits[i]=(HWND)&controls[i];controls[i].enabled=1;}
    g.path_label=(HWND)&extra[0];g.status=(HWND)&extra[1];g.fuse_summary=(HWND)&extra[2];
    g.probe_button=(HWND)&extra[3];g.programmer_summary=(HWND)&extra[4];g.programmed_id=(HWND)&extra[7];g.settings_status=(HWND)&extra[8];
    g.buttons[2]=(HWND)&extra[5];g.buttons[3]=(HWND)&extra[6];
    g.buttons[0]=(HWND)&extra[9];g.buttons[1]=(HWND)&extra[10];
    mat_config_defaults(&g.config);g.accepted_pins=g.config;display_config(&g);
    assert(g.config.supply_mv==3300&&g.config.bod_mv==2700);
    assert(g.config.de_enabled&&control(CTRL(&g,de))->enabled);
    assert(control(CTRL(&g,mcu))->count==12);
    assert(control(CTRL(&g,clock_startup))->count==1);
    assert(control(CTRL(&g,bod_mv))->count==2&&!has_key(CTRL(&g,bod_mv),2));
    assert(!CTRL(&g,template_source_sha256)&&!CTRL(&g,schema_version));
    assert(!CTRL(&g,lfuse)&&!CTRL(&g,hfuse)&&!CTRL(&g,lock));
    assert(wcsstr(control(g.fuse_summary)->text,L"LF=BF"));
    assert(!CTRL(&g,shared_isp_pins_confirmed)&&!CTRL(&g,board_confirmed));
    for(i=0;i<FIELD_COUNT;++i){
        if(fields[i].offset==offsetof(mat_config,led))led=&fields[i];
        if(fields[i].offset==offsetof(mat_config,led_active_level))level=&fields[i];
        if(fields[i].offset==offsetof(mat_config,profile_name))assert(fields[i].readonly);
    }
    assert(led&&level&&led->column==level->column&&led->row==level->row&&level->inline_position);
    select_key(CTRL(&g,supply_mv),3);refresh_dependencies(&g);
    assert(control(CTRL(&g,bod_mv))->count==3&&has_key(CTRL(&g,bod_mv),2));
    select_key(CTRL(&g,bod_mv),2);refresh_dependencies(&g);
    assert(collect_config(&g,&c,&error)&&c.bod_mv==4000&&c.lfuse==0x3f);
    select_key(CTRL(&g,supply_mv),2);refresh_dependencies(&g);
    assert(!has_key(CTRL(&g,bod_mv),2));
    assert(collect_config(&g,&c,&error)&&c.bod_mv==2700&&c.lfuse==0xbf);
    select_key(CTRL(&g,supply_mv),1);refresh_dependencies(&g);
    assert(control(CTRL(&g,bod_mv))->count==1);
    assert(collect_config(&g,&c,&error)&&c.bod_mv==0);
    select_key(CTRL(&g,supply_mv),2);refresh_dependencies(&g);
    select_key(CTRL(&g,bod_mv),1);refresh_dependencies(&g);
    select_key(CTRL(&g,clock_type),1);refresh_dependencies(&g);
    assert(collect_config(&g,&c,&error)&&!strcmp(c.clock_startup,"6ck_65ms")&&!c.crystal_full_swing);
    assert(!control(CTRL(&g,crystal_full_swing))->enabled);
    select_key(CTRL(&g,clock_type),0);refresh_dependencies(&g);
    assert(collect_config(&g,&c,&error)&&!strcmp(c.clock_startup,"16k_65ms"));
    assert(control(CTRL(&g,crystal_full_swing))->enabled);
    fake_send(CTRL(&g,crystal_full_swing),BM_SETCHECK,BST_CHECKED,0);
    fake_set_text(CTRL(&g,led),L"B5");refresh_dependencies(&g);
    assert(collect_config(&g,&c,&error)&&mat_shared_isp_required(&c));
    assert(!mat_validate_config(&c,1,&error));
    assert(!confirm_isp_selection(&g,&c)&&modal_count==1);restore_isp_selection(&g);
    assert(collect_config(&g,&c,&error)&&c.led.port=='D'&&c.led.bit==3&&!c.board_confirmed);
    assert(mat_validate_config(&c,1,&error));
    fake_set_text(CTRL(&g,led),L"B5");assert(read_form(&g,&c,&error,0));modal_answer=IDYES;
    assert(confirm_isp_selection(&g,&c)&&modal_count==2);
    assert(collect_config(&g,&c,&error)&&c.shared_isp_pins_confirmed&&mat_validate_config(&c,1,&error));
    assert(confirm_isp_selection(&g,&c)&&modal_count==2);
    fake_set_text(CTRL(&g,led),L"B4");assert(read_form(&g,&c,&error,0));
    assert(confirm_isp_selection(&g,&c)&&modal_count==3);
    fake_set_text(CTRL(&g,led),L"D5");assert(read_form(&g,&c,&error,0));assert(confirm_isp_selection(&g,&c));
    assert(collect_config(&g,&c,&error)&&!c.shared_isp_pins_confirmed);
    fake_set_text(CTRL(&g,de),L"B3");assert(read_form(&g,&c,&error,0));assert(confirm_isp_selection(&g,&c)&&modal_count==4);
    fake_set_text(CTRL(&g,de),L"D2");assert(read_form(&g,&c,&error,0));assert(confirm_isp_selection(&g,&c));
    assert(!mat_isp_pin_role("future_mcu",(mat_pin){'B',3}));
    assert(profile_from_path(L"C:\\profiles\\Плата MAT.json",&c,&error));
    assert(!strcmp(c.profile_name,"Плата MAT.json"));
    assert(!CTRL(&g,programmer)&&!CTRL(&g,programmer_port)&&!CTRL(&g,programmer_baud));
    assert(!CTRL(&g,isp_sck_hz)&&!CTRL(&g,arduino_variant)&&!CTRL(&g,arduino_autoreset_disabled)&&!CTRL(&g,usbasp_sck_mode));
    {mat_programmer_device device;memset(&device,0,sizeof(device));
     strcpy(g.config.programmer,"stk500v2");strcpy(g.config.programmer_port,"usb:002:014");
     strcpy(device.type,"usbasp");strcpy(device.port,"usb:002:014");wcscpy(device.label,L"USBasp — selected MCU found");
     device.target_checked=1;device.target_matches=1;strcpy(g.search_mcu,"atmega8l");
     use_detected_programmer(&g,&device);
     assert(g.programmer_ready&&control(g.buttons[2])->enabled&&control(g.buttons[3])->enabled);
     assert(wcsstr(control(g.programmer_summary)->text,L"USBasp")&&wcsstr(control(g.programmer_summary)->text,L"atmega8l"));
     assert(collect_config(&g,&c,&error)&&!strcmp(c.programmer,"usbasp")&&!strcmp(c.programmer_port,"usb:002:014")&&!strcmp(c.usbasp_sck_mode,"auto"));
     strcpy(device.type,"stk500v2");strcpy(device.port,"COM21");device.serial_baud=115200;
     use_detected_programmer(&g,&device);
     assert(collect_config(&g,&c,&error)&&!strcmp(c.programmer,"stk500v2")&&!strcmp(c.programmer_port,"COM21")&&c.programmer_baud==115200);
     strcpy(device.type,"arduino_as_isp");device.serial_baud=19200;use_detected_programmer(&g,&device);
     assert(collect_config(&g,&c,&error)&&c.arduino_autoreset_disabled&&mat_validate_config(&c,1,&error));
     device.native_usb=1;use_detected_programmer(&g,&device);
     assert(collect_config(&g,&c,&error)&&!strcmp(c.arduino_variant,"native_usb")&&!c.arduino_autoreset_disabled&&mat_validate_config(&c,1,&error));
     {mat_win_result result;memset(&result,0,sizeof(result));
      g.request.operation=MAT_OPERATION_PROGRAM;result.exit_code=MAT_EXIT_OK;result.device_id=0x123abc;
      show_programmed_id(&g,&result);assert(!wcscmp(control(g.programmed_id)->text,L"ID: 123ABC"));
      result.exit_code=MAT_EXIT_VERIFY;show_programmed_id(&g,&result);assert(!*control(g.programmed_id)->text);
      result.exit_code=MAT_EXIT_OK;result.device_id=0xffffff;show_programmed_id(&g,&result);assert(!*control(g.programmed_id)->text);
      result.device_id=0;show_programmed_id(&g,&result);assert(!*control(g.programmed_id)->text);
      result.device_id=1;g.request.operation=MAT_OPERATION_VERIFY;show_programmed_id(&g,&result);assert(!*control(g.programmed_id)->text);
      g.request.operation=MAT_OPERATION_PROGRAM;show_programmed_id(&g,&result);assert(!wcscmp(control(g.programmed_id)->text,L"ID: 000001"));
     }
     clear_detected_programmer(&g,L"Searching...");
     assert(!*control(g.programmed_id)->text);
     assert(!g.programmer_ready&&!control(g.buttons[2])->enabled&&!control(g.buttons[3])->enabled);
    }
    {mat_programmer_list list;memset(&list,0,sizeof(list));
     strcpy(g.search_mcu,"atmega8l");list.count=1;
     strcpy(list.devices[0].type,"stk500v2");strcpy(list.devices[0].port,"COM23");
     show_no_target(&g,&list);
     assert(wcsstr(control(g.programmer_summary)->text,L"Selected MCU: atmega8l\r\nNo verified match"));
     assert(wcsstr(control(g.programmer_summary)->text,L"stk500v2 (COM23)"));
     assert(wcsstr(control(g.programmer_summary)->text,L"No valid MCU signature read"));
     assert(!g.programmer_ready&&!control(g.buttons[2])->enabled&&!control(g.buttons[3])->enabled);
     list.devices[0].target_checked=list.devices[0].signature_valid=1;
     memcpy(list.devices[0].signature,(uint8_t[]){0x1e,0x95,0x0f},3);
     list.count=MAT_PROGRAMMER_LIMIT;
     for(i=1;i<list.count;++i){list.devices[i]=list.devices[0];snprintf(list.devices[i].port,128,"COM%u",(unsigned)i+23);}
     show_no_target(&g,&list);
     assert(wcsstr(control(g.programmer_summary)->text,L"ATmega328P (signature 1E 95 0F) — different MCU"));
     assert(wcsstr(control(g.programmer_summary)->text,L"stk500v2 (COM54)"));
     assert(!g.programmer_ready&&!control(g.buttons[2])->enabled);
     list.count=3;list.devices[1].target_matches=1;list.devices[2].signature_valid=0;
     use_detected_programmer(&g,&list.devices[1]);show_other_targets(&g,&list);
     assert(g.programmer_ready&&control(g.buttons[2])->enabled);
     assert(wcsstr(control(g.programmer_summary)->text,L"Other MCUs found:\r\nstk500v2 (COM23): ATmega328P"));
     assert(!wcsstr(control(g.programmer_summary)->text,L"COM25"));
     memcpy(list.devices[0].signature,(uint8_t[]){0x1e,0x93,0x07},3);
     use_detected_programmer(&g,&list.devices[1]);show_other_targets(&g,&list);
     assert(!wcsstr(control(g.programmer_summary)->text,L"Other MCUs found"));
     show_no_target(&g,&list);assert(wcsstr(control(g.programmer_summary)->text,L"ATmega8/8L (signature 1E 93 07) — check failed"));
     list.devices[0].target_matches=1;use_detected_programmer(&g,&list.devices[1]);show_other_targets(&g,&list);
     assert(!wcsstr(control(g.programmer_summary)->text,L"Other MCUs found"));
     clear_detected_programmer(&g,L"Searching...");
     memset(&list,0,sizeof(list));show_no_programmer(&g,&list);
     assert(wcsstr(control(g.programmer_summary)->text,L"No programmers found")&&!wcsstr(control(g.programmer_summary)->text,L"COM port error"));
     wcscpy(list.diagnostics,L"COM23: Win32 433 — device unavailable");show_no_programmer(&g,&list);
     assert(!wcsstr(control(g.programmer_summary)->text,L"COM port error")&&!wcsstr(control(g.programmer_summary)->text,L"COM23"));
    }
    /* Changing MCU changes provenance/fuses together, displays required
     * voltage, and uses the new MCU's ISP pin map in the modal dialog. */
    mat_config_defaults(&g.config);g.accepted_pins=g.config;g.shared_consent=0;display_config(&g);
    select_key(CTRL(&g,mcu),2);assert(change_mcu(&g,&error));
    assert(!strcmp(g.config.mcu,"atmega16")&&g.config.supply_mv==5000);
    assert(control(CTRL(&g,supply_mv))->keys[control(CTRL(&g,supply_mv))->selected]==3);
    assert(collect_config(&g,&c,&error)&&mat_validate_config(&c,1,&error));
    assert(!strcmp(c.bootloader_version,mat_find_mcu_profile("atmega16")->boot_version));
    assert(!strcmp(c.template_source_sha256,mat_find_mcu_profile("atmega16")->source_sha256));
    fake_set_text(CTRL(&g,led),L"A0");assert(collect_config(&g,&c,&error)&&c.led.port=='A');
    fake_set_text(CTRL(&g,led),L"B7");assert(read_form(&g,&c,&error,0));
    assert(mat_shared_isp_required(&c)&&!strcmp(mat_isp_pin_role(c.mcu,c.led),"SCK"));
    modal_answer=IDYES;assert(confirm_isp_selection(&g,&c));
    assert(collect_config(&g,&c,&error)&&c.shared_isp_pins_confirmed&&mat_validate_config(&c,1,&error));
    fake_set_text(CTRL(&g,led),L"D5");select_key(CTRL(&g,mcu),3);assert(change_mcu(&g,&error));
    select_key(CTRL(&g,supply_mv),2);refresh_dependencies(&g);
    assert(collect_config(&g,&c,&error)&&!strcmp(c.mcu,"atmega16l")&&c.supply_mv==3300);
    assert(!has_key(CTRL(&g,bod_mv),2));
    select_key(CTRL(&g,mcu),4);assert(change_mcu(&g,&error));
    assert(collect_config(&g,&c,&error)&&!strcmp(c.mcu,"atmega16a")&&c.supply_mv==3300);
    for(i=5;i<COUNT(mcu_choices);++i){
        select_key(CTRL(&g,mcu),(LPARAM)i);assert(change_mcu(&g,&error));
        assert(collect_config(&g,&c,&error)&&!strcmp(c.mcu,mcu_choices[i].text));
        assert(mat_validate_config(&c,1,&error)&&mat_find_mcu_profile(c.mcu)->has_efuse);
        assert(wcsstr(control(g.fuse_summary)->text,L"Extended="));
        assert(control(CTRL(&g,bod_mv))->count==2&&!has_key(CTRL(&g,bod_mv),2)&&!has_key(CTRL(&g,bod_mv),3));
        select_key(CTRL(&g,supply_mv),3);refresh_dependencies(&g);
        assert(has_key(CTRL(&g,bod_mv),3)&&!has_key(CTRL(&g,bod_mv),2));
        select_key(CTRL(&g,bod_mv),3);refresh_dependencies(&g);
        assert(collect_config(&g,&c,&error)&&c.bod_mv==4300);
        select_key(CTRL(&g,supply_mv),2);refresh_dependencies(&g);
        assert(!has_key(CTRL(&g,bod_mv),3)&&collect_config(&g,&c,&error)&&c.bod_mv==2700);
        fake_set_text(CTRL(&g,led),L"B5");assert(read_form(&g,&c,&error,0));
        assert(mat_shared_isp_required(&c)&&!strcmp(mat_isp_pin_role(c.mcu,c.led),"SCK"));
        fake_set_text(CTRL(&g,led),L"D5");
    }
    select_key(CTRL(&g,mcu),0);assert(change_mcu(&g,&error));
    assert(collect_config(&g,&c,&error)&&!strcmp(c.mcu,"atmega8l")&&!strcmp(c.bootloader_version,MAT_BOOT_VERSION));
    /* DE mode is independent of the saved pin. The same atomic profile update
     * is used by the MCU selector and the DE/RE mode selector. */
    {int before_modal;char json[8192];mat_config restored;
     mat_config_defaults(&g.config);g.accepted_pins=g.config;g.shared_consent=0;display_config(&g);
     select_key(CTRL(&g,de_enabled),1);assert(change_mcu(&g,&error));
     assert(!g.config.de_enabled&&!control(CTRL(&g,de))->enabled&&!wcscmp(control(CTRL(&g,de))->text,L"D2"));
     assert(strcmp(g.config.bootloader_version,MAT_BOOT_VERSION));
     fake_set_text(CTRL(&g,led),L"D2");assert(collect_config(&g,&c,&error)&&!c.de_enabled);
     assert(mat_config_format(&c,json,sizeof(json),&error)&&mat_config_parse(json,strlen(json),&restored,&error));
     assert(!restored.de_enabled&&restored.de.port=='D'&&restored.de.bit==2&&restored.led.bit==2);
     g.config=restored;display_config(&g);assert(!control(CTRL(&g,de))->enabled);
     fake_set_text(CTRL(&g,led),L"D5");select_key(CTRL(&g,de_enabled),0);assert(change_mcu(&g,&error));
     assert(collect_config(&g,&c,&error)&&c.de_enabled&&c.de.port=='D'&&c.de.bit==2&&control(CTRL(&g,de))->enabled);
     assert(!strcmp(c.bootloader_version,MAT_BOOT_VERSION));
     fake_set_text(CTRL(&g,de),L"B3");select_key(CTRL(&g,de_enabled),1);before_modal=modal_count;
     assert(change_mcu(&g,&error)&&modal_count==before_modal);
     assert(collect_config(&g,&c,&error)&&!c.de_enabled&&c.de.port=='B'&&c.de.bit==3&&!mat_shared_isp_required(&c));
     fake_set_text(CTRL(&g,led),L"B4");assert(read_form(&g,&c,&error,0));modal_answer=IDYES;
     assert(confirm_isp_selection(&g,&c)&&modal_count==before_modal+1);
     assert(wcsstr(last_modal,L"DE/RE: not used\n")&&wcsstr(last_modal,L"LED: PB4 MISO\n"));
     fake_set_text(CTRL(&g,led),L"D5");assert(read_form(&g,&c,&error,0));assert(confirm_isp_selection(&g,&c));
     before_modal=modal_count;modal_answer=IDNO;select_key(CTRL(&g,de_enabled),0);assert(change_mcu(&g,&error));
     assert(modal_count==before_modal+1&&!g.config.de_enabled&&!control(CTRL(&g,de))->enabled);
     assert(!wcscmp(control(CTRL(&g,de))->text,L"B3"));
     modal_answer=IDYES;select_key(CTRL(&g,de_enabled),0);assert(change_mcu(&g,&error));
     assert(collect_config(&g,&c,&error)&&c.de_enabled&&c.shared_isp_pins_confirmed&&c.de.bit==3);
     select_key(CTRL(&g,de_enabled),1);assert(change_mcu(&g,&error));
     for(i=0;i<COUNT(mcu_choices);++i){select_key(CTRL(&g,mcu),(LPARAM)i);assert(change_mcu(&g,&error));
        assert(collect_config(&g,&c,&error)&&!c.de_enabled&&c.de.port=='B'&&c.de.bit==3);
        assert(!control(CTRL(&g,de))->enabled&&!mat_shared_isp_required(&c));}
     fake_set_text(CTRL(&g,de),L"");assert(collect_config(&g,&c,&error)&&!c.de_enabled&&c.de.port=='B'&&c.de.bit==3);
     mat_config_defaults(&c);assert(mat_config_format(&c,json,sizeof(json),&error));
     {const char *needle="\"enabled\": true, ";char *at=strstr(strstr(json,"\"de\": {"),needle);assert(at);
      memmove(at,at+strlen(needle),strlen(at+strlen(needle))+1);}
     assert(mat_config_parse(json,strlen(json),&restored,&error)&&restored.de_enabled&&mat_validate_config(&restored,0,&error));
     g.config=restored;display_config(&g);assert(control(CTRL(&g,de))->enabled&&g.config.de_enabled);
    }
    /* The real form must select the new contiguous328 template in both DE
     * modes, personalize it and retain all512 bytes of factory verification. */
    {unsigned m,de,led,j;uint32_t id;mat_image image;mat_boot_layout layout;
     mat_config_defaults(&g.config);g.accepted_pins=g.config;display_config(&g);
     for(m=9;m<COUNT(mcu_choices);++m)for(de=0;de<2;++de)for(led=0;led<2;++led){
        select_key(CTRL(&g,mcu),(LPARAM)m);assert(change_mcu(&g,&error));
        select_key(CTRL(&g,de_enabled),de?0:1);assert(change_mcu(&g,&error));
        control(CTRL(&g,led_enabled))->checked=(int)led;fake_set_text(CTRL(&g,led),L"D5");
        assert(collect_config(&g,&c,&error)&&c.de_enabled==(int)de&&c.led_enabled==(int)led);
        assert(mat_get_boot_layout_ex(c.mcu,c.led_enabled,c.de_enabled,&layout,&error));
        assert(layout.boot_bytes==512&&layout.code_bytes==(de?(led?256u:250u):(led?250u:244u)));
        assert(mat_generate_image(&c,0x654321,&image,&error)&&image.boot_start==0x7e00&&image.boot_bytes==512);
        for(j=0;j<image.code_bytes;j+=2)assert(image.flash[0x7e00+j]!=0xff||image.flash[0x7e01+j]!=0xff);
        for(j=0x7e00+image.code_bytes;j<image.flash_bytes;++j)assert(image.flash[j]==0xff);
        assert(mat_read_image_id(&c,image.flash,image.flash_bytes,&id,&error)&&id==0x654321);
        image.flash[0x7e00+layout.id_offsets[0]]^=1;
        assert(!mat_read_image_id(&c,image.flash,image.flash_bytes,&id,&error));
     }
    }
    /* Loading the Nano settings must not trap the MCU selector on 328P. */
    {mat_config nano_config;uint8_t low,high,extended;unsigned m;
     mat_config_defaults(&nano_config);assert(mat_config_set_mcu(&nano_config,"atmega328p",&error));
     assert(mat_config_set_de_enabled(&nano_config,0,&error));
     nano_config.cpu_hz=16000000u;nano_config.rs485_baud=250000u;
     nano_config.supply_mv=5000u;nano_config.bod_mv=4300u;nano_config.crystal_full_swing=0;
     nano_config.led=(mat_pin){'D',5};nano_config.led_enabled=1;nano_config.led_active_level=1;
     assert(mat_derive_fuses(&nano_config,&low,&high,&error)&&mat_derive_efuse(&nano_config,&extended,&error));
     nano_config.lfuse=low;nano_config.hfuse=high;nano_config.efuse=extended;
     g.config=nano_config;g.accepted_pins=nano_config;g.shared_consent=0;display_config(&g);
     assert(collect_config(&g,&c,&error)&&c.cpu_hz==16000000u&&c.rs485_baud==250000u);
     select_key(CTRL(&g,mcu),9);assert(change_mcu(&g,&error));
     assert(collect_config(&g,&c,&error)&&c.cpu_hz==16000000u&&c.rs485_baud==250000u);
     select_key(CTRL(&g,mcu),10);assert(change_mcu(&g,&error));
     assert(collect_config(&g,&c,&error)&&c.cpu_hz==16000000u&&c.rs485_baud==250000u);
     select_key(CTRL(&g,mcu),11);assert(change_mcu(&g,&error));
     assert(collect_config(&g,&c,&error)&&c.cpu_hz==16000000u&&c.rs485_baud==250000u&&c.efuse==0xf4);
     assert(!c.crystal_full_swing&&!control(CTRL(&g,crystal_full_swing))->enabled);
     nano_config=c;
     for(m=0;m<9;++m){
        g.config=nano_config;g.accepted_pins=nano_config;display_config(&g);
        select_key(CTRL(&g,mcu),(LPARAM)m);assert(change_mcu(&g,&error));
        assert(collect_config(&g,&c,&error)&&c.cpu_hz==((m==0||m==3)?7372800u:16000000u)&&c.rs485_baud==((m==0||m==3)?115200u:250000u));
        assert(!c.de_enabled&&c.led.port=='D'&&c.led.bit==5&&c.supply_mv==5000u);
        assert(frequency_choices[control(CTRL(&g,cpu_hz))->keys[control(CTRL(&g,cpu_hz))->selected]].value==c.cpu_hz);
     }
    }
    /* Every visible clock and UART rate is filtered for the selected MCU/source. */
    for(unsigned m=0;m<COUNT(mcu_choices);++m)for(unsigned source=0;source<2;++source){
        mat_config_defaults(&g.config);g.config.supply_mv=5000;
        assert(mat_config_set_mcu(&g.config,mcu_choices[m].text,&error));
        if(source){strcpy(g.config.clock_type,"external_clock");strcpy(g.config.clock_startup,"6ck_65ms");g.config.crystal_full_swing=0;}
        assert(mat_config_set_clock(&g.config,7372800,&error));display_config(&g);
        for(unsigned frequency=0;frequency<COUNT(frequency_choices);++frequency){
            unsigned hz=frequency_choices[frequency].value;
            int allowed=mat_clock_allowed(g.config.mcu,hz)&&(m!=11||source||hz<=16000000u);
            assert(has_key(CTRL(&g,cpu_hz),frequency)==allowed);
            if(!allowed)continue;
            select_key(CTRL(&g,cpu_hz),frequency);assert(change_clock(&g,&error));
            assert(collect_config(&g,&c,&error)&&c.cpu_hz==hz&&c.supply_mv==5000);
            for(unsigned baud=0;baud<COUNT(baud_choices);++baud)
                assert(has_key(CTRL(&g,rs485_baud),baud)==mat_baud_allowed(hz,baud_choices[baud].value));
        }
    }
    mat_config_defaults(&g.config);assert(mat_config_set_mcu(&g.config,"atmega328p",&error));display_config(&g);
    select_key(CTRL(&g,cpu_hz),6);assert(!change_clock(&g,&error));
    assert(g.config.cpu_hz==7372800&&g.config.supply_mv==3300);
    select_key(CTRL(&g,supply_mv),3);select_key(CTRL(&g,cpu_hz),6);assert(change_clock(&g,&error));
    assert(g.config.cpu_hz==16000000);
    assert(COUNT(frequency_choices)==7&&has_key(CTRL(&g,cpu_hz),0));
    /* The complete form remains usable while discovery holds its own MCU snapshot. */
    g.worker=(HANDLE)1;g.discovering=1;
    select_key(CTRL(&g,mcu),11);assert(change_mcu(&g,&error));
    assert(!strcmp(g.config.mcu,"atmega328pb"));
    g.worker=NULL;g.discovering=0;
    /* All three sources, fixed RC frequency, safe fuses and JSON round-trip. */
    for(i=0;i<COUNT(mcu_choices);++i){
        mat_config restored;char json[8192];
        mat_config_defaults(&g.config);g.config.supply_mv=5000;
        assert(mat_config_set_mcu(&g.config,mcu_choices[i].text,&error));display_config(&g);
        assert(control(CTRL(&g,clock_type))->count==3);
        select_key(CTRL(&g,clock_type),2);assert(change_clock(&g,&error));
        assert(collect_config(&g,&c,&error)&&c.cpu_hz==8000000&&!strcmp(c.clock_type,"internal_rc"));
        assert(control(CTRL(&g,cpu_hz))->count==2&&control(CTRL(&g,cpu_hz))->enabled);
        assert(!control(CTRL(&g,crystal_full_swing))->enabled);
        assert(mat_config_format(&c,json,sizeof(json),&error)&&mat_config_parse(json,strlen(json),&restored,&error));
        assert(restored.lfuse==c.lfuse&&!strcmp(restored.clock_type,"internal_rc"));
        select_key(CTRL(&g,clock_type),0);assert(change_clock(&g,&error));
        assert(control(CTRL(&g,cpu_hz))->enabled);
    }
    /* 1.8 V modern profile: 4 MHz low-power crystal, BOD off; 8 MHz refused. */
    mat_config_defaults(&g.config);assert(mat_config_set_mcu(&g.config,"atmega328pb",&error));display_config(&g);
    select_key(CTRL(&g,cpu_hz),2);assert(change_clock(&g,&error));
    select_key(CTRL(&g,supply_mv),0);refresh_dependencies(&g);
    assert(collect_config(&g,&c,&error)&&c.supply_mv==1800&&c.bod_mv==0&&c.cpu_hz==4000000);
    assert(!c.crystal_full_swing&&c.lfuse==0xfd);
    select_key(CTRL(&g,clock_type),2);assert(change_clock(&g,&error));
    assert(collect_config(&g,&c,&error)&&c.cpu_hz==1000000&&c.clock_divider==8&&c.lfuse==0x62&&c.rs485_baud==4800);
    select_key(CTRL(&g,supply_mv),1);refresh_dependencies(&g);
    select_key(CTRL(&g,cpu_hz),4);
    select_key(CTRL(&g,clock_type),2);assert(change_clock(&g,&error));
    assert(collect_config(&g,&c,&error)&&c.supply_mv==2700&&c.cpu_hz==8000000&&c.bod_mv==0);
    assert(!CTRL(&g,profile_name));
    assert(gui_config_supported(&c,&error));
    c.cpu_hz=20000000;assert(!gui_config_supported(&c,&error));
    c.cpu_hz=8000000;c.supply_mv=2900;assert(!gui_config_supported(&c,&error));
    /* 8 MHz crystal / 8 and a direct 1 MHz source use different fuse bytes. */
    select_key(CTRL(&g,cpu_hz),0);assert(change_clock(&g,&error));
    select_key(CTRL(&g,clock_type),0);assert(change_clock(&g,&error));
    assert(collect_config(&g,&c,&error)&&c.cpu_hz==1000000&&c.clock_divider==8&&c.lfuse==0x7f);
    assert(control(CTRL(&g,clock_divider))->enabled);
    select_key(CTRL(&g,clock_divider),0);refresh_dependencies(&g);
    assert(collect_config(&g,&c,&error)&&c.clock_divider==1&&c.lfuse==0xfb);
    /* Live validation: no focus changes or modal spam while typing. */
    mat_config_defaults(&g.config);g.accepted_pins=g.config;g.shared_consent=0;
    g.programmer_ready=1;display_config(&g);
    assert(g.settings_valid&&control(g.buttons[2])->enabled&&control(g.buttons[3])->enabled);
    {int dialogs=modal_count;mat_programmer_device found={0};
     fake_set_text(CTRL(&g,bus_address),L"");refresh_dependencies(&g);
     assert(!g.settings_valid&&!control(g.buttons[2])->enabled&&!control(g.buttons[3])->enabled);
     assert(wcsstr(control(g.settings_status)->text,L"Bus address"));
     fake_set_text(CTRL(&g,bus_address),L"256");refresh_dependencies(&g);
     assert(!g.settings_valid);
     /* Even a successful programmer result cannot re-enable invalid settings. */
     strcpy(g.search_mcu,"atmega8l");strcpy(found.type,"usbasp");strcpy(found.port,"usb");
     found.target_checked=found.target_matches=1;use_detected_programmer(&g,&found);
     assert(!control(g.buttons[2])->enabled&&!g.settings_valid);
     fake_set_text(CTRL(&g,bus_address),L"1");refresh_dependencies(&g);
     assert(g.settings_valid&&control(g.buttons[2])->enabled);
     fake_set_text(CTRL(&g,led),L"D");refresh_dependencies(&g);
     assert(!g.settings_valid&&!control(g.buttons[2])->enabled);
     fake_set_text(CTRL(&g,led),L"D2");refresh_dependencies(&g);
     assert(!g.settings_valid); /* LED and DE conflict despite valid pin syntax. */
     fake_set_text(CTRL(&g,led),L"D5");refresh_dependencies(&g);
     assert(g.settings_valid&&control(g.buttons[2])->enabled&&modal_count==dialogs);
    }
    /* Stop search must cancel discovery and a pending rescan, never a write.
     * Events are real Windows events; UI controls remain in memory. */
    assert(COUNT(g.buttons)==4);
    enable_controls(&g,1);
    assert(!wcscmp(control(g.probe_button)->text,L"Find programmer")&&control(g.probe_button)->enabled);
    assert(!control(g.probe_button)->no_split&&!defer_close(&g));
    g.cancel_event=CreateEventW(NULL,TRUE,FALSE,NULL);assert(g.cancel_event);
    g.worker=(HANDLE)1;g.discovering=1;g.rescan_pending=1;enable_controls(&g,0);
    assert(!wcscmp(control(g.probe_button)->text,L"Stop search")&&control(g.probe_button)->enabled);
    assert(control(g.probe_button)->no_split&&!control(g.buttons[2])->enabled);
    assert(stop_discovery(&g)&&g.search_stopping&&!g.rescan_pending&&killed_timers==1);
    assert(WaitForSingleObject(g.cancel_event,0)==WAIT_OBJECT_0&&!control(g.probe_button)->enabled);
    assert(!wcscmp(control(g.probe_button)->text,L"Stopping..."));
    g.worker=NULL;g.discovering=g.search_stopping=0;enable_controls(&g,1);
    assert(!wcscmp(control(g.probe_button)->text,L"Find programmer")&&control(g.probe_button)->enabled);
    assert(!control(g.probe_button)->no_split);
    assert(ResetEvent(g.cancel_event));g.worker=(HANDLE)1;enable_controls(&g,0);
    assert(!control(g.probe_button)->enabled&&!stop_discovery(&g));
    assert(defer_close(&g)&&WaitForSingleObject(g.cancel_event,0)==WAIT_TIMEOUT);
    assert(wcsstr(control(g.status)->text,L"Wait for it to finish"));
    g.discovering=1;assert(defer_close(&g)&&WaitForSingleObject(g.cancel_event,0)==WAIT_OBJECT_0);
    CloseHandle(g.cancel_event);g.cancel_event=NULL;g.worker=NULL;g.discovering=g.search_stopping=0;
    enable_controls(&g,1);assert(!defer_close(&g));
    puts("PASS production form logic: clock/source/voltage filtering, twelve MCU transitions, personalizing, ISP consent, automatic validation and fuses, programmer readiness, Find/Stop search transitions and deferred close without cancelling a write; in-memory controls, no hardware.");
    return 0;
}

