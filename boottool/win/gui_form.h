static HWND form_control(gui_state *g, size_t offset) {
    size_t i;
    for (i=0;i<FIELD_COUNT;++i) if(fields[i].offset==offset) return g->edits[i];
    return NULL;
}
#define CTRL(g,member) form_control((g),offsetof(mat_config,member))
static void set_field_invalid(gui_state *g,size_t index,int invalid) {
    if(g->field_invalid[index]==(unsigned char)invalid)return;
    g->field_invalid[index]=(unsigned char)invalid;
    if(g->edits[index])InvalidateRect(g->edits[index],NULL,TRUE);
    if(g->labels[index])InvalidateRect(g->labels[index],NULL,TRUE);
}
static void mark_config_input_errors(gui_state *g,const mat_config *config) {
    size_t i;
    int conflict=config->de_enabled&&config->led_enabled&&
        config->de.port==config->led.port&&config->de.bit==config->led.bit;
    for(i=0;i<FIELD_COUNT;++i) {
        size_t offset=fields[i].offset;
        if(offset==offsetof(mat_config,bus_address))set_field_invalid(g,i,config->bus_address>255u);
        else if(offset==offsetof(mat_config,de))
            set_field_invalid(g,i,config->de_enabled&&(!mat_pin_allowed(config->mcu,config->de)||conflict));
        else if(offset==offsetof(mat_config,led))
            set_field_invalid(g,i,!mat_pin_allowed(config->mcu,config->led)||conflict);
    }
}
static int choice_allowed(const field_spec *f, const gui_choice *choice, const mat_config *config) {
    if(f->offset==offsetof(mat_config,supply_mv))
        return choice->value>=mat_find_mcu_profile(config->mcu)->minimum_supply_mv;
    if(f->offset==offsetof(mat_config,cpu_hz))
        return (strcmp(config->clock_type,"internal_rc") || choice->value==8000000u || choice->value==1000000u) &&
            mat_clock_allowed(config->mcu,choice->value) &&
            (strcmp(config->mcu,"atmega328pb") || strcmp(config->clock_type,"external_crystal") || choice->value<=16000000u);
    if(f->offset==offsetof(mat_config,clock_divider)) {
        int modern=mat_find_mcu_profile(config->mcu)->has_efuse;
        if(!strcmp(config->clock_type,"internal_rc"))return choice->value==(modern&&config->cpu_hz==1000000u?8u:1u);
        return choice->value==1u || (modern&&config->cpu_hz==1000000u);
    }
    if(f->offset==offsetof(mat_config,rs485_baud)) return mat_baud_allowed(config->cpu_hz,choice->value);
    if(f->offset==offsetof(mat_config,bod_mv)) {
        mat_config trial; mat_error error; uint8_t low,high;
        mat_config_defaults(&trial); strcpy(trial.mcu,config->mcu);
        if(!strcmp(config->mcu,"atmega328pb")) trial.crystal_full_swing=0;
        trial.supply_mv=config->supply_mv; trial.bod_mv=choice->value;
        trial.cpu_hz=4000000u;trial.crystal_full_swing=0;
        return mat_derive_fuses(&trial,&low,&high,&error);
    }
    if(f->offset==offsetof(mat_config,clock_startup))
        return !strcmp(choice->text,!strcmp(config->clock_type,"external_crystal") ? "16k_65ms" : "6ck_65ms");
    return 1;
}
static void populate_choice(gui_state *g,size_t index,const mat_config *config) {
    const field_spec *f=&fields[index]; const char *data=(const char*)config+f->offset;
    size_t j; LRESULT selected=-1,last=-1;
    SendMessageW(g->edits[index],CB_RESETCONTENT,0,0);
    for(j=0;j<f->choice_count;++j) if(choice_allowed(f,&f->choices[j],config)) {
        LRESULT item=SendMessageW(g->edits[index],CB_ADDSTRING,0,(LPARAM)f->choices[j].label);
        if(item<0) continue;
        SendMessageW(g->edits[index],CB_SETITEMDATA,(WPARAM)item,(LPARAM)j); last=item;
        if(f->kind==FIELD_CHOICE_TEXT) {
            if(!strcmp(data,f->choices[j].text)) selected=item;
        } else { unsigned value; memcpy(&value,data,sizeof(value)); if(value==f->choices[j].value) selected=item; }
    }
    SendMessageW(g->edits[index],CB_SETCURSEL,(WPARAM)(selected>=0?selected:last),0);
}
static int read_form(gui_state *g,mat_config *config,mat_error *error,int focus_error) {
    size_t i; *config=g->config;
    for(i=0;i<FIELD_COUNT;++i)set_field_invalid(g,i,0);
    for(i=0;i<FIELD_COUNT;++i) {
        const field_spec *f=&fields[i]; char *data=(char*)config+f->offset; wchar_t text[512];
        if(f->readonly) continue;
        if(f->kind==FIELD_CHOICE_TEXT || f->kind==FIELD_CHOICE_UINT) {
            LRESULT selected=SendMessageW(g->edits[i],CB_GETCURSEL,0,0),key;
            if(selected<0) goto invalid;
            key=SendMessageW(g->edits[i],CB_GETITEMDATA,(WPARAM)selected,0);
            if(key<0 || (size_t)key>=f->choice_count) goto invalid;
            if(f->kind==FIELD_CHOICE_TEXT) {
                if(strlen(f->choices[key].text)>=f->capacity) goto invalid;
                strcpy(data,f->choices[key].text);
            } else { unsigned value=f->choices[key].value; memcpy(data,&value,sizeof(value)); }
            continue;
        }
        if(f->kind==FIELD_BOOL) {
            int value=SendMessageW(g->edits[i],BM_GETCHECK,0,0)==BST_CHECKED;
            memcpy(data,&value,sizeof(value)); continue;
        }
        if(GetWindowTextLengthW(g->edits[i])>=511) {
            if(f->offset==offsetof(mat_config,de)&&!config->de_enabled)continue;
            goto invalid;
        }
        GetWindowTextW(g->edits[i],text,512);
        if(f->kind==FIELD_TEXT) {
            if(!mat_win_wide_to_utf8(text,data,f->capacity)) goto invalid;
        } else if(f->kind==FIELD_UINT) {
            wchar_t *end; unsigned long value; size_t j;
            if(!*text) goto invalid;
            for(j=0;text[j];++j) if(text[j]<L'0'||text[j]>L'9') goto invalid;
            errno=0; value=wcstoul(text,&end,10);
            if(errno||*end||value>0xfffffffful) goto invalid;
            {unsigned number=(unsigned)value;memcpy(data,&number,sizeof(number));}
        } else {
            mat_pin pin;
            if(wcslen(text)!=2u||towupper(text[0])<L'A'||towupper(text[0])>L'D'||text[1]<L'0'||text[1]>L'7') {
                if(f->offset==offsetof(mat_config,de)&&!config->de_enabled)continue;
                goto invalid;
            }
            pin.port=(char)towupper(text[0]);pin.bit=(unsigned)(text[1]-L'0');memcpy(data,&pin,sizeof(pin));
        }
        continue;
invalid:
        set_field_invalid(g,i,1);
        {char label[192];
         if(!mat_win_wide_to_utf8(f->label,label,sizeof(label))) strcpy(label,"input");
         snprintf(error->message,sizeof(error->message),"Invalid value in %s. Pins use Latin A/B/C/D followed by a digit; numbers are decimal.",label);}
        if(focus_error) SetFocus(g->edits[i]);
        return 0;
    }
    if(strcmp(config->mcu,g->config.mcu)) {
        char selected[sizeof(config->mcu)];strcpy(selected,config->mcu);
        strcpy(config->mcu,g->config.mcu);
        if(!mat_config_set_mcu(config,selected,error))return 0;
    }
    if(config->de_enabled!=g->config.de_enabled) {
        int enabled=config->de_enabled;config->de_enabled=g->config.de_enabled;
        if(!mat_config_set_de_enabled(config,enabled,error))return 0;
    }
    return 1;
}
static int shared_assignment_same(const mat_config *a, const mat_config *b) {
    int a_de=a->de_enabled&&mat_isp_pin_role(a->mcu,a->de),b_de=b->de_enabled&&mat_isp_pin_role(b->mcu,b->de);
    int a_led=a->led_enabled&&mat_isp_pin_role(a->mcu,a->led),b_led=b->led_enabled&&mat_isp_pin_role(b->mcu,b->led);
    return !strcmp(a->mcu,b->mcu)&&a_de==b_de&&a_led==b_led&&
        (!a_de||(a->de.port==b->de.port&&a->de.bit==b->de.bit))&&
        (!a_led||(a->led.port==b->led.port&&a->led.bit==b->led.bit));
}
static int confirm_isp_selection(gui_state *g,const mat_config *config) {
    wchar_t text[1024],de_role[24]=L"",led_role[24]=L"",de_description[80];
    const char *role;
    if(!mat_shared_isp_required(config)) {g->shared_consent=0;g->accepted_pins=*config;return 1;}
    if(g->shared_consent&&shared_assignment_same(config,&g->accepted_pins)) {g->accepted_pins=*config;return 1;}
    role=config->de_enabled?mat_isp_pin_role(config->mcu,config->de):NULL;if(role) mat_win_utf8_to_wide(role,de_role,24);
    role=config->led_enabled?mat_isp_pin_role(config->mcu,config->led):NULL;if(role) mat_win_utf8_to_wide(role,led_role,24);
    if(config->de_enabled)swprintf(de_description,80,L"P%lc%u %ls",(wint_t)config->de.port,config->de.bit,de_role);
    else wcscpy(de_description,L"not used");
    swprintf(text,1024,L"DE/RE: %ls\nLED: %lsP%lc%u %ls\n\n"
        L"An ISP pin is selected. The LED or transceiver load must not interfere with MOSI/MISO/SCK. "
        L"Isolate RS-485 during ISP programming.\n\nUse this pin assignment?",
        de_description,config->led_enabled?L"":L"off / ",
        (wint_t)config->led.port,config->led.bit,led_role);
    if(MessageBoxW(g->window,text,L"Shared ISP — confirm pin assignment",MB_YESNO|MB_DEFBUTTON2|MB_ICONWARNING)!=IDYES) return 0;
    g->shared_consent=1;g->accepted_pins=*config;return 1;
}
static void restore_isp_selection(gui_state *g) {
    wchar_t pin[16];size_t i;g->updating=1;
    for(i=0;i<FIELD_COUNT;++i)if(fields[i].offset==offsetof(mat_config,de_enabled))populate_choice(g,i,&g->accepted_pins);
    swprintf(pin,16,L"%lc%u",(wint_t)g->accepted_pins.de.port,g->accepted_pins.de.bit);SetWindowTextW(CTRL(g,de),pin);
    swprintf(pin,16,L"%lc%u",(wint_t)g->accepted_pins.led.port,g->accepted_pins.led.bit);SetWindowTextW(CTRL(g,led),pin);
    SendMessageW(CTRL(g,led_enabled),BM_SETCHECK,g->accepted_pins.led_enabled?BST_CHECKED:BST_UNCHECKED,0);
    g->updating=0;
}
static int prepare_form_config(gui_state *g,mat_config *config,mat_error *error) {
    uint8_t low,high,extended;
    mark_config_input_errors(g,config);
    if(!mat_derive_fuses(config,&low,&high,error)||!mat_derive_efuse(config,&extended,error))return 0;
    config->lfuse=low;config->hfuse=high;config->efuse=extended;
    config->board_confirmed=0;
    config->shared_isp_pins_confirmed=g->shared_consent&&shared_assignment_same(config,&g->accepted_pins)&&mat_shared_isp_required(config);
    return mat_validate_config(config,0,error);
}
static void show_settings_validation(gui_state *g,int valid,const char *error) {
    wchar_t message[768];
    g->settings_valid=valid;
    if(valid) wcscpy(message,L"Settings valid.");
    else if(!mat_win_utf8_to_wide(error,message,768)) wcscpy(message,L"Check the settings.");
    SetWindowTextW(g->settings_status,message);
    /* Discovery may finish while the user is editing an invalid field. */
    EnableWindow(g->buttons[2],valid&&g->programmer_ready&&!g->worker);
    EnableWindow(g->buttons[3],valid&&g->programmer_ready&&!g->worker);
}
static void refresh_dependencies(gui_state *g) {
    mat_config config;mat_error error;size_t i;unsigned previous_bod;
    if(g->updating||(g->worker&&!g->discovering))return;
    if(!read_form(g,&config,&error,0)) {
        SetWindowTextW(g->fuse_summary,L"Fuses: unavailable until settings are valid.");
        show_settings_validation(g,0,error.message);return;
    }
    previous_bod=config.bod_mv;g->updating=1;
    for(i=0;i<FIELD_COUNT;++i) if(fields[i].offset==offsetof(mat_config,bod_mv)||fields[i].offset==offsetof(mat_config,clock_startup)||fields[i].offset==offsetof(mat_config,clock_divider))
        populate_choice(g,i,&config);
    if(config.supply_mv<2700u || strcmp(config.clock_type,"external_crystal") || !strcmp(config.mcu,"atmega328pb")) SendMessageW(CTRL(g,crystal_full_swing),BM_SETCHECK,BST_UNCHECKED,0);
    EnableWindow(CTRL(g,crystal_full_swing),config.supply_mv>=2700u && !strcmp(config.clock_type,"external_crystal") && strcmp(config.mcu,"atmega328pb"));
    if(!read_form(g,&config,&error,0)) {g->updating=0;show_settings_validation(g,0,error.message);return;}
    EnableWindow(CTRL(g,cpu_hz),TRUE);
    EnableWindow(CTRL(g,clock_divider),strcmp(config.clock_type,"internal_rc")&&mat_find_mcu_profile(config.mcu)->has_efuse&&config.cpu_hz==1000000u);
    EnableWindow(CTRL(g,de),config.de_enabled);
    EnableWindow(CTRL(g,led),config.led_enabled);EnableWindow(CTRL(g,led_active_level),config.led_enabled);
    if(prepare_form_config(g,&config,&error)) {
        wchar_t summary[128];
        const mat_mcu_profile *mcu=mat_find_mcu_profile(config.mcu);
        if(mcu&&mcu->has_efuse) swprintf(summary,128,L"Fuses (automatic): LF=%02X   HF=%02X   Extended=%02X   Lock=EF",config.lfuse,config.hfuse,config.efuse);
        else swprintf(summary,128,L"Fuses (automatic): LF=%02X   HF=%02X   Lock=EF",config.lfuse,config.hfuse);
        SetWindowTextW(g->fuse_summary,summary);
        show_settings_validation(g,1,NULL);
    } else {
        SetWindowTextW(g->fuse_summary,L"Fuses: unavailable until settings are valid.");
        show_settings_validation(g,0,error.message);
    }
    if(previous_bod!=config.bod_mv) SetWindowTextW(g->status,L"Brown-out adjusted to match the power supply.");
    g->updating=0;
}
static void display_config(gui_state *g) {
    size_t i;g->updating=1;
    for(i=0;i<FIELD_COUNT;++i) {
        const field_spec *f=&fields[i];const char *data=(const char*)&g->config+f->offset;wchar_t text[512];
        if(f->kind==FIELD_CHOICE_TEXT||f->kind==FIELD_CHOICE_UINT) populate_choice(g,i,&g->config);
        else if(f->kind==FIELD_BOOL) {
            int value;memcpy(&value,data,sizeof(value));SendMessageW(g->edits[i],BM_SETCHECK,value?BST_CHECKED:BST_UNCHECKED,0);
        } else {
            if(f->kind==FIELD_TEXT) {if(!mat_win_utf8_to_wide(data,text,512)) wcscpy(text,L"<invalid UTF-8>");}
            else if(f->kind==FIELD_UINT) {unsigned value;memcpy(&value,data,sizeof(value));swprintf(text,512,L"%u",value);}
            else {mat_pin pin;memcpy(&pin,data,sizeof(pin));swprintf(text,512,L"%lc%u",(wint_t)pin.port,pin.bit);}
            SetWindowTextW(g->edits[i],text);
        }
    }
    mat_win_utf8_to_wide(g->config.bootloader_version,g->boot_tip_text,160);
    SetWindowTextW(g->path_label,*g->path?g->path:L"New configuration — choose MCU and board settings; open or save JSON when needed");
    g->updating=0;refresh_dependencies(g);
}
static int change_mcu(gui_state *g,mat_error *error) {
    mat_config config;
    if(!read_form(g,&config,error,1)){display_config(g);return 0;}
    if(!confirm_isp_selection(g,&config)){display_config(g);return 1;}
    g->config=config;display_config(g);
    return 1;
}
static int change_clock(gui_state *g,mat_error *error) {
    mat_config config;
    if(!read_form(g,&config,error,1)){display_config(g);return 0;}
    if(!strcmp(config.clock_type,"internal_rc")) {
        if(config.cpu_hz!=1000000u&&config.cpu_hz!=8000000u)config.cpu_hz=8000000u;
        if(config.supply_mv<2700u)config.cpu_hz=1000000u;
        strcpy(config.clock_startup,"6ck_65ms");config.crystal_full_swing=0;
    } else if(!strcmp(config.clock_type,"external_clock")) {
        strcpy(config.clock_startup,"6ck_65ms");config.crystal_full_swing=0;
    } else {
        strcpy(config.clock_startup,"16k_65ms");
        if(!strcmp(config.mcu,"atmega328pb") && config.cpu_hz>16000000u)config.cpu_hz=7372800u;
    }
    if(config.cpu_hz!=1000000u)config.clock_divider=1u;
    if(!mat_config_set_clock(&config,config.cpu_hz,error)){display_config(g);return 0;}
    g->config=config;display_config(g);return 1;
}
static int collect_config(gui_state *g,mat_config *config,mat_error *error) {
    refresh_dependencies(g);
    return read_form(g,config,error,1)&&prepare_form_config(g,config,error);
}
static int profile_from_path(const wchar_t *path,mat_config *config,mat_error *error) {
    const wchar_t *name=path,*p;
    for(p=path;*p;++p) if(*p==L'\\'||*p==L'/') name=p+1;
    if(!*name||!mat_win_wide_to_utf8(name,config->profile_name,sizeof(config->profile_name))) {
        snprintf(error->message,sizeof(error->message),"JSON file name is too long for a profile (maximum 127 UTF-8 bytes).");return 0;
    }
    return 1;
}
/* A drop-down must never silently reinterpret an imported value. */
static int gui_config_supported(const mat_config *config,mat_error *error) {
    size_t i;int clock=0,supply=0;
    for(i=0;i<COUNT(frequency_choices);++i)if(config->cpu_hz==frequency_choices[i].value)clock=1;
    for(i=0;i<COUNT(supply_choices);++i)if(config->supply_mv==supply_choices[i].value)supply=1;
    if(!clock||!supply) {
        snprintf(error->message,sizeof(error->message),"This JSON uses a clock or supply outside the GUI choices. Use 1, 3.6864, 4, 7.3728, 8, 12 or 16 MHz and 1.8, 2.7, 3.3 or 5 V. The file was not changed.");
        return 0;
    }
    return 1;
}
