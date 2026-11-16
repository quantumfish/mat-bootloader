/* Execute the actual production write/verify sequence with an in-memory AVR.
 * No programmer, subprocess, job directory or identity journal is accessed. */
#include "mat_windows.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
typedef struct {
    uint8_t flash[MAT_MAX_FLASH_BYTES],eeprom[MAT_MAX_EEPROM_BYTES],signature[3],lfuse,hfuse,efuse,lock;
} target_snapshot;
typedef struct {
    mat_win_result *result;
    const mat_win_request *request;
    const mat_image *image;
    char calls[16];unsigned count,last_percent;
    int fail_at,corrupt_flash,corrupt_eeprom,corrupt_fuse,corrupt_lock,cancelled,read_file_failure;
} engine;
static int fail(engine *e,int code,const char *message) {
    e->result->exit_code=code;snprintf(e->result->message,sizeof(e->result->message),"%s",message);return 0;
}
static int event(engine *e,char kind) {
    e->calls[e->count++]=kind;e->calls[e->count]=0;
    return (int)e->count==e->fail_at?fail(e,MAT_EXIT_PROGRAM,"Injected transport failure"):1;
}
static void stage(engine *e,unsigned percent,const wchar_t *title) {
    assert(title&&*title&&percent>e->last_percent&&percent<100u);e->last_percent=percent;
}
static int run_backend(engine *e,const wchar_t *title,const wchar_t *const *ops,size_t count) {
    size_t i;(void)title;
    for(i=0;i<count;++i) assert(wcscmp(ops[i],L"-V"));
    if(!wcscmp(ops[0],L"-e")){assert(count==1);return event(e,'E');}
    if(!wcscmp(ops[0],L"-D")) {
        unsigned extra=mat_find_mcu_profile(e->request->config.mcu)->has_efuse?2u:0u;
        wchar_t expected[40];
        assert(count==9u+extra&&!wcscmp(ops[2],L"flash:w:expected_flash.bin:r")&&!wcscmp(ops[4],L"eeprom:w:expected_eeprom.bin:r"));
        if(extra){swprintf(expected,40,L"efuse:w:0x%02X:m",e->image->efuse);assert(!wcscmp(ops[6],expected));}
        swprintf(expected,40,L"hfuse:w:0x%02X:m",e->image->hfuse);assert(!wcscmp(ops[6u+extra],expected));
        swprintf(expected,40,L"lfuse:w:0x%02X:m",e->image->lfuse);assert(!wcscmp(ops[8u+extra],expected));return event(e,'W');
    }
    assert(count==2&&!wcscmp(ops[0],L"-U"));
    if(!wcscmp(ops[1],L"lock:w:0xEF:m")){assert(!strcmp(e->calls,"EWR"));return event(e,'L');}
    assert(!wcscmp(ops[1],L"lock:r:final_lock.bin:r"));return event(e,'K');
}
static int snapshot(engine *e,const wchar_t *prefix,target_snapshot *state) {
    assert(!wcscmp(prefix,L"after"));if(!event(e,'R'))return 0;
    memcpy(state->flash,e->image->flash,sizeof(state->flash));memcpy(state->eeprom,e->image->eeprom,sizeof(state->eeprom));
    state->lfuse=e->image->lfuse;state->hfuse=e->image->hfuse;state->efuse=e->image->efuse;state->lock=0x2f;
    if(e->corrupt_flash>=0)state->flash[e->corrupt_flash]^=1;
    if(e->corrupt_eeprom>=0)state->eeprom[e->corrupt_eeprom]^=1;
    if(e->corrupt_fuse==1)state->lfuse^=1;
    if(e->corrupt_fuse==2)state->hfuse^=1;
    if(e->corrupt_fuse>=3)state->efuse^=(uint8_t)(1u<<(e->corrupt_fuse-3));
    return 1;
}
static int stop_if_cancelled(engine *e) {if(e->cancelled){fail(e,MAT_EXIT_CANCELLED,"Cancelled");return 1;}return 0;}
static int read_exact(engine *e,const wchar_t *name,void *out,DWORD length) {
    assert(!wcscmp(name,L"final_lock.bin")&&length==1);
    if(e->read_file_failure)return fail(e,MAT_EXIT_VERIFY,"Missing final lock readback");
    *(uint8_t*)out=e->corrupt_lock?0x0f:0x2f;return 1;
}
#include "../image_compare.h"
#include "../factory_sequence.h"
static mat_win_request request;
static void reset(engine *e,mat_win_result *result,const mat_image *image) {
    memset(e,0,sizeof(*e));memset(result,0,sizeof(*result));result->exit_code=MAT_EXIT_INTERNAL;
    e->result=result;e->request=&request;e->image=image;e->corrupt_flash=e->corrupt_eeprom=-1;
}
int main(void) {
    mat_config config;mat_error error;mat_image image;target_snapshot state;mat_win_result result;engine e;unsigned i,cases=0;
    mat_config_defaults(&config);request.config=config;assert(mat_generate_image(&config,0x123456,&image,&error));
    reset(&e,&result,&image);assert(factory_write_verify(&e,&state,&image));assert(!strcmp(e.calls,"EWRLK")&&e.last_percent==98);++cases;
    for(i=0;i<image.flash_bytes;++i){reset(&e,&result,&image);e.corrupt_flash=(int)i;assert(!factory_write_verify(&e,&state,&image));assert(result.exit_code==MAT_EXIT_VERIFY&&!strcmp(e.calls,"EWR"));++cases;}
    for(i=0;i<image.eeprom_bytes;++i){reset(&e,&result,&image);e.corrupt_eeprom=(int)i;assert(!factory_write_verify(&e,&state,&image));assert(result.exit_code==MAT_EXIT_VERIFY&&!strcmp(e.calls,"EWR"));++cases;}
    for(i=1;i<=2;++i){reset(&e,&result,&image);e.corrupt_fuse=(int)i;assert(!factory_write_verify(&e,&state,&image));assert(result.exit_code==MAT_EXIT_VERIFY&&!strcmp(e.calls,"EWR"));++cases;}
    for(i=1;i<=5;++i){reset(&e,&result,&image);e.fail_at=(int)i;assert(!factory_write_verify(&e,&state,&image));assert(e.count==i&&result.exit_code!=MAT_EXIT_OK);++cases;}
    reset(&e,&result,&image);e.cancelled=1;assert(!factory_write_verify(&e,&state,&image));assert(result.exit_code==MAT_EXIT_CANCELLED&&!strcmp(e.calls,"EWR"));++cases;
    reset(&e,&result,&image);e.corrupt_lock=1;assert(!factory_write_verify(&e,&state,&image));assert(result.exit_code==MAT_EXIT_VERIFY);++cases;
    reset(&e,&result,&image);e.read_file_failure=1;assert(!factory_write_verify(&e,&state,&image));assert(result.exit_code==MAT_EXIT_VERIFY);++cases;
    assert(mat_config_set_mcu(&config,"atmega16",&error));
    request.config=config;
    assert(mat_generate_image(&config,0x123456,&image,&error));
    assert(image.flash_bytes==16384u&&image.eeprom_bytes==512u&&image.boot_start==0x3f00u&&image.page_bytes==128u);
    reset(&e,&result,&image);assert(factory_write_verify(&e,&state,&image));assert(!strcmp(e.calls,"EWRLK"));++cases;
    /* Exercise every byte, including the additional 8 KiB and boot tail, so a
     * lingering ATmega8 loop bound cannot pass the ATmega16 transaction. */
    for(i=0;i<image.flash_bytes;++i){reset(&e,&result,&image);e.corrupt_flash=(int)i;assert(!factory_write_verify(&e,&state,&image));assert(result.exit_code==MAT_EXIT_VERIFY&&!strcmp(e.calls,"EWR"));++cases;}
    reset(&e,&result,&image);image.flash_bytes=0;assert(!factory_write_verify(&e,&state,&image));assert(result.exit_code==MAT_EXIT_VERIFY);++cases;
    {const char *modern[]={"atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};unsigned m;
     for(m=0;m<sizeof(modern)/sizeof(*modern);++m){
        assert(mat_config_set_mcu(&config,modern[m],&error));request.config=config;
        assert(mat_generate_image(&config,0x123456,&image,&error));
        reset(&e,&result,&image);assert(factory_write_verify(&e,&state,&image)&&!strcmp(e.calls,"EWRLK"));++cases;
        /* Every byte of each geometry, including the entire 328 reserved boot tail and upper EEPROM. */
        if(!(m&1u)){
            for(i=0;i<image.flash_bytes;++i){reset(&e,&result,&image);e.corrupt_flash=(int)i;assert(!factory_write_verify(&e,&state,&image));assert(result.exit_code==MAT_EXIT_VERIFY&&!strcmp(e.calls,"EWR"));++cases;}
            for(i=0;i<image.eeprom_bytes;++i){reset(&e,&result,&image);e.corrupt_eeprom=(int)i;assert(!factory_write_verify(&e,&state,&image));assert(result.exit_code==MAT_EXIT_VERIFY&&!strcmp(e.calls,"EWR"));++cases;}
        }
        for(i=3;i<11;++i){reset(&e,&result,&image);e.corrupt_fuse=(int)i;
            if(i<6 || (m==6 && i==6))assert(!factory_write_verify(&e,&state,&image)&&result.exit_code==MAT_EXIT_VERIFY&&!strcmp(e.calls,"EWR"));
            else assert(factory_write_verify(&e,&state,&image));
            ++cases;
        }
     }}
    {const char *names[]={"atmega8l","atmega8","atmega16","atmega16l","atmega16a","atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};unsigned m,led;
     for(m=0;m<sizeof(names)/sizeof(*names);++m)for(led=0;led<2;++led){
        mat_config_defaults(&config);assert(mat_config_set_mcu(&config,names[m],&error));
        assert(mat_config_set_de_enabled(&config,0,&error));config.led_enabled=(int)led;config.led.port=config.de.port;config.led.bit=config.de.bit;
        request.config=config;assert(mat_generate_image(&config,0x123456,&image,&error));
        reset(&e,&result,&image);assert(factory_write_verify(&e,&state,&image)&&!strcmp(e.calls,"EWRLK"));++cases;
        for(i=image.boot_start;i<image.flash_bytes;++i){reset(&e,&result,&image);e.corrupt_flash=(int)i;
            assert(!factory_write_verify(&e,&state,&image)&&result.exit_code==MAT_EXIT_VERIFY&&!strcmp(e.calls,"EWR"));++cases;}
     }}
    printf("PASS factory Program+Verify: %u cases; full memories, no-DE LED/no-LED exact boot comparison, extended fuse, lock, failures, cancellation and progress; no hardware.\n",cases);
    return 0;
}
