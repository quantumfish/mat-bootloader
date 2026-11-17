#include "mat_boottool.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned tests;
static void replace_once(char *s,size_t capacity,const char *old,const char *fresh){
    char *at=strstr(s,old);size_t before,tail,old_length=strlen(old),new_length=strlen(fresh);
    assert(at);before=(size_t)(at-s);tail=strlen(at+old_length);
    assert(before+new_length+tail+1<=capacity);
    memmove(at+new_length,at+old_length,tail+1);memcpy(at,fresh,new_length);
}
static void rejects(const char *json){
    mat_config sentinel,before;mat_error e;
    memset(&sentinel,0x5a,sizeof(sentinel));before=sentinel;
    assert(!mat_config_parse(json,strlen(json),&sentinel,&e));assert(e.message[0]);
    assert(!memcmp(&sentinel,&before,sizeof(sentinel)));++tests;
}
int main(void){
    mat_config a,b;mat_error e;char json[MAT_MAX_JSON_BYTES],work[MAT_MAX_JSON_BYTES],small[8];size_t n,i;
    mat_config_defaults(&a);
    assert(mat_config_format(&a,json,sizeof(json),&e));
    assert(mat_config_parse(json,strlen(json),&b,&e));assert(!memcmp(&a,&b,sizeof(a)));++tests;
    assert(!mat_config_format(&a,small,sizeof(small),&e));++tests;
    assert(!a.board_confirmed && a.cpu_hz==7372800 && a.hfuse==0xce && a.lfuse==0xbf && a.lock==0xef);++tests;
    assert(a.supply_mv==3300 && a.bod_mv==2700);++tests;
    assert(!strcmp(a.usbasp_sck_mode,"auto"));++tests;
    strcpy(work,json);replace_once(work,sizeof(work),",\n    \"usbasp_sck_mode\": \"auto\"","");
    assert(mat_config_parse(work,strlen(work),&b,&e));
    assert(!strcmp(b.usbasp_sck_mode,"auto"));++tests; /* 0.1.0 JSON compatibility */
    strcpy(work,json);replace_once(work,sizeof(work),", \"efuse\": 255","");
    assert(mat_config_parse(work,strlen(work),&b,&e));
    assert(b.efuse==0xff && mat_validate_config(&b,0,&e));++tests;
    strcpy(work,json);replace_once(work,sizeof(work),"\"de\": {\"enabled\": true, ","\"de\": {");
    assert(mat_config_parse(work,strlen(work),&b,&e));
    assert(b.de_enabled==1 && mat_validate_config(&b,0,&e));++tests;
    strcpy(work,json);replace_once(work,sizeof(work),",\n    \"divider\": 1","");
    assert(mat_config_parse(work,strlen(work),&b,&e));
    assert(b.clock_divider==1 && mat_validate_config(&b,0,&e));++tests;
    {int upgraded;const char *names[]={"atmega8l","atmega16","atmega328p"};
     const char *prior[]={
         "111728d119803084b4a8390d15d9d57266d2441f71361fa2c65e41ef07bf3c57",
         "10a05aab8ed9f9572d738b0236e4912f3065f7c26b125c84ab76d098c3c405fb",
         "87e0da108d22615b761e05d6d6d71587859665a85abc19f5d9a65816255361c8",
         "25e18bf9b2d3f9aa568c7f1e4772a026dbe6a89ecae89ba841eb7b2796ed8b96",
         "3cdad4e121506818f21c15bc471bf83ec500194879ee8ce8d50e897296a9ad34",
         "325814cd8314cba3b5c729f0b17c5b991f81a20b408bc8ccaf0132419f99b4e6"};
     for(i=0;i<6;++i){mat_config_defaults(&b);b.supply_mv=5000;
         assert(mat_config_set_mcu(&b,names[i/2],&e));
         assert(mat_config_set_de_enabled(&b,i%2?0:1,&e));a=b;
         strcpy(b.template_source_sha256,prior[i]);
         assert(mat_config_upgrade_known_boot_metadata(&b,&upgraded,&e)&&upgraded);
         assert(!memcmp(&a,&b,sizeof(a)));
         assert(mat_config_upgrade_known_boot_metadata(&b,&upgraded,&e)&&!upgraded);
         b.template_source_sha256[0]=b.template_source_sha256[0]=='0'?'1':'0';
         assert(!mat_config_upgrade_known_boot_metadata(&b,&upgraded,&e));++tests;}
     mat_config_defaults(&a);}
    {const char *modes[]={"auto","software","legacy"};
     for(i=0;i<3;++i){mat_config_defaults(&b);strcpy(b.usbasp_sck_mode,modes[i]);
       assert(mat_validate_config(&b,0,&e));
       assert(mat_config_format(&b,work,sizeof(work),&e));
       assert(mat_config_parse(work,strlen(work),&a,&e));
       assert(!strcmp(a.usbasp_sck_mode,modes[i]));++tests;}
     mat_config_defaults(&a);strcpy(a.usbasp_sck_mode,"skip");
     assert(!mat_validate_config(&a,0,&e));++tests;mat_config_defaults(&a);}
    strcpy(a.profile_name,"Плата № 1 — тест");
    assert(mat_config_format(&a,work,sizeof(work),&e));
    assert(mat_config_parse(work,strlen(work),&b,&e));assert(!strcmp(a.profile_name,b.profile_name));++tests;
    strcpy(work,json);replace_once(work,sizeof(work),"\"atmega8l\"","\"atmega\\u0038l\"");
    assert(mat_config_parse(work,strlen(work),&b,&e));assert(!strcmp(b.mcu,"atmega8l"));++tests;
    strcpy(work,json);replace_once(work,sizeof(work),"\"atmega8l\"","\"\\uD83D\\uDE00\"");
    assert(mat_config_parse(work,strlen(work),&b,&e));assert(!strcmp(b.mcu,"\xf0\x9f\x98\x80"));++tests;
    {const char *invalid[]={"null","[]","{}","{\"schema_version\":1,}","{\"unknown\":0}","{\"clock\":{},\"clock\":{}}",
         "{\"schema_version\":01}","{\"schema_version\":-1}","{\"schema_version\":1.0}","{\"schema_version\":4294967296}",
         "{\"profile_name\":\"\\uD800\"}","{\"profile_name\":\"\\uDC00\"}","{\"profile_name\":\"\\u0000\"}",
         "{\"profile_name\":\"\\n\"}","{\"profile_name\":\"\xc0\xaf\"}","{\"profile_name\":\"\xed\xa0\x80\"}",
         "{\"profile_name\":\"\xf4\x90\x80\x80\"}"};
     for(i=0;i<sizeof(invalid)/sizeof(invalid[0]);++i)rejects(invalid[i]);}
    strcpy(work,json);replace_once(work,sizeof(work),"\"schema_version\": 1","\"schema_version\": 1, \"schema_version\": 1");rejects(work);
    strcpy(work,json);replace_once(work,sizeof(work),"\"enabled\": true","\"enabled\": 1");rejects(work);
    strcpy(work,json);replace_once(work,sizeof(work),"\"bit\": 2","\"bit\": \"2\"");rejects(work);
    strcpy(work,json);replace_once(work,sizeof(work),"\"schema_version\": 1,","\"unrecognized_setting\": 1,");rejects(work);
    strcpy(work,json);strcat(work,"garbage");rejects(work);
    n=strlen(json);
    for(i=0;i<n;++i){
        mat_config out;memset(&out,0,sizeof(out));
        /* Final whitespace after a complete root object is valid. */
        if(i && json[i-1]=='}')continue;
        if(mat_config_parse(json,i,&out,&e))assert(i>=n-2);
        ++tests;
    }
    {char bom[MAT_MAX_JSON_BYTES];memcpy(bom,"\xef\xbb\xbf",3);memcpy(bom+3,json,n);
     assert(mat_config_parse(bom,n+3,&b,&e));++tests;}
    mat_config_defaults(&a);a.led_enabled=2;
    assert(!mat_config_format(&a,work,sizeof(work),&e));++tests;
    {
        unsigned state=0x2562026u,j;
        for(j=0;j<12000;++j){
            size_t at;mat_config mutated,again;char formatted[MAT_MAX_JSON_BYTES];
            memcpy(work,json,n+1);state=state*1664525u+1013904223u;at=state%n;
            state=state*1664525u+1013904223u;work[at]=(char)(state>>24);
            if(mat_config_parse(work,n,&mutated,&e)){
                assert(mat_config_format(&mutated,formatted,sizeof(formatted),&e));
                assert(mat_config_parse(formatted,strlen(formatted),&again,&e));
                assert(!memcmp(&mutated,&again,sizeof(mutated)));
            }
            ++tests;
        }
    }
    puts("test_config PASS");printf("checks=%u\n",tests);return 0;
}
