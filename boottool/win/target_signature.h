#ifndef MAT_TARGET_SIGNATURE_H
#define MAT_TARGET_SIGNATURE_H

/* Read only AVRDUDE's observed signature, never its expected-part diagnostic.
 * This is descriptive evidence: it must never override AVRDUDE's exit status. */
static inline int mat_signature_hex(char c)
{
    if(c>='0'&&c<='9')return c-'0';
    if(c>='A'&&c<='F')return c-'A'+10;
    if(c>='a'&&c<='f')return c-'a'+10;
    return -1;
}

static inline int mat_observed_signature(const char *log,uint8_t signature[3])
{
    const char *p=log;uint8_t found[3]={0};int seen=0;
    memset(signature,0,3);
    while((p=strstr(p,"Device signature = "))!=NULL) {
        uint8_t next[3];unsigned i;
        p+=strlen("Device signature = ");
        if(p[0]=='0'&&p[1]=='x')p+=2;
        for(i=0;i<3;++i) {
            int high,low;
            while(*p==' '||*p=='\t')++p;
            high=mat_signature_hex(*p);if(high<0)return 0;++p;
            low=mat_signature_hex(*p);if(low<0)return 0;++p;
            next[i]=(uint8_t)((high<<4)|low);
        }
        while(*p==' '||*p=='\t')++p;
        if(*p&&*p!='('&&*p!='\r'&&*p!='\n')return 0;
        if((!next[0]&&!next[1]&&!next[2])||
           (next[0]==255&&next[1]==255&&next[2]==255)||
           (seen&&memcmp(found,next,3)))return 0;
        memcpy(found,next,3);seen=1;
    }
    if(seen)memcpy(signature,found,3);
    return seen;
}

static inline int mat_target_differs(const mat_programmer_device *device,const char *selected_mcu)
{
    const mat_mcu_profile *profile=mat_find_mcu_profile(selected_mcu);
    return profile&&device->signature_valid&&memcmp(profile->signature,device->signature,3)!=0;
}

static inline void mat_target_description(const mat_programmer_device *device,wchar_t *text,size_t capacity)
{
    /* Shared signatures cannot distinguish the speed/voltage suffixes. */
    static const struct {const char *profile;const wchar_t *label;} names[]={
        {"atmega8",L"ATmega8/8L"},{"atmega16",L"ATmega16/16L/16A"},
        {"atmega88",L"ATmega88"},{"atmega88p",L"ATmega88P"},
        {"atmega168",L"ATmega168"},{"atmega168p",L"ATmega168P"},
        {"atmega328",L"ATmega328"},{"atmega328p",L"ATmega328P"},{"atmega328pb",L"ATmega328PB"}
    };
    const wchar_t *name=L"Unknown MCU";size_t i;
    if(!device->signature_valid) {
        swprintf(text,capacity,L"%ls",device->target_matches?L"Selected MCU found":L"No valid MCU signature read");return;
    }
    for(i=0;i<sizeof(names)/sizeof(*names);++i) {
        const mat_mcu_profile *profile=mat_find_mcu_profile(names[i].profile);
        if(profile&&!memcmp(profile->signature,device->signature,3)){name=names[i].label;break;}
    }
    swprintf(text,capacity,L"%ls (signature %02X %02X %02X)",name,
        device->signature[0],device->signature[1],device->signature[2]);
}

#endif
