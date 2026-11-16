/* Exercise the production complete preflight against an in-memory backend. */
#include "mat_windows.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
typedef struct {uint8_t flash[MAT_MAX_FLASH_BYTES],eeprom[MAT_MAX_EEPROM_BYTES],signature[3],lfuse,hfuse,efuse,lock;} target_snapshot;
typedef struct {const mat_win_request *request;unsigned calls,reads;int mismatch,missing,code;} engine;
static int fail(engine *e,int code,const char *message){assert(message&&*message);e->code=code;return 0;}
static int run_backend(engine *e,const wchar_t *message,const wchar_t *const *arguments,size_t count){
    static const wchar_t *memories[]={L"signature",L"flash",L"eeprom",L"lfuse",L"hfuse",L"lock",L"efuse"};
    const mat_mcu_profile *m=mat_find_mcu_profile(e->request->config.mcu);unsigned i;
    assert(message&&*message&&count==(m->has_efuse?14u:12u));++e->calls;
    for(i=0;i<count/2;++i){wchar_t expected[128];swprintf(expected,128,L"%ls:r:before_%ls.bin:r",memories[i],memories[i]);
        assert(!wcscmp(arguments[2*i],L"-U")&&!wcscmp(arguments[2*i+1],expected));}
    return 1;
}
static int read_exact(engine *e,const wchar_t *name,void *data,DWORD length){
    const mat_mcu_profile *m=mat_find_mcu_profile(e->request->config.mcu);++e->reads;
    if((int)e->reads==e->missing)return fail(e,MAT_EXIT_PREFLIGHT,"Missing backup data");
    memset(data,0xa5,length);
    if(wcsstr(name,L"signature")){assert(length==3);memcpy(data,m->signature,3);if(e->mismatch)((uint8_t*)data)[2]^=1;}
    else if(wcsstr(name,L"flash"))assert(length==m->flash_bytes);
    else if(wcsstr(name,L"eeprom"))assert(length==m->eeprom_bytes);
    else assert(length==1);
    return 1;
}
#include "../target_snapshot.h"
int main(void){
    const char *names[]={"atmega8l","atmega8","atmega16","atmega16l","atmega16a","atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};
    mat_win_request request;mat_error error;target_snapshot state;engine e;unsigned n,i,cases=0;
    mat_config_defaults(&request.config);
    for(n=0;n<sizeof(names)/sizeof(*names);++n){
        const mat_mcu_profile *m=mat_find_mcu_profile(names[n]);
        assert(mat_config_set_mcu(&request.config,names[n],&error));
        memset(&e,0,sizeof(e));e.request=&request;memset(&state,0xcc,sizeof(state));
        assert(snapshot(&e,L"before",&state)&&e.calls==1&&e.reads==(m->has_efuse?7u:6u));++cases;
        for(i=m->flash_bytes;i<sizeof(state.flash);++i)assert(state.flash[i]==0);
        for(i=m->eeprom_bytes;i<sizeof(state.eeprom);++i)assert(state.eeprom[i]==0);
        assert(state.efuse==(m->has_efuse?0xa5u:0xffu));
        memset(&e,0,sizeof(e));e.request=&request;e.mismatch=1;
        assert(!snapshot(&e,L"before",&state)&&e.code==MAT_EXIT_PREFLIGHT);++cases;
        for(i=1;i<=(m->has_efuse?7u:6u);++i){memset(&e,0,sizeof(e));e.request=&request;e.missing=(int)i;
            assert(!snapshot(&e,L"before",&state)&&e.code==MAT_EXIT_PREFLIGHT);++cases;}
    }
    printf("PASS complete preflight: %u cases, twelve MCU profiles with exact signatures, full Flash/EEPROM, extended fuse only where supported, missing data and deterministic unused capacity; no hardware.\n",cases);
    return 0;
}
