#include "mat_boottool.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int digit(char c){if(c>='0'&&c<='9')return c-'0';if(c>='A'&&c<='F')return c-'A'+10;assert(0);return 0;}
static unsigned byte(const char *p){return (unsigned)(digit(p[0])*16+digit(p[1]));}
static void decode_compare(const char *text,const uint8_t *expected,size_t length,uint32_t base){
    size_t n=0;uint32_t high=0;int eof=0;
    while(*text){unsigned count,at,type,i,sum=0;assert(*text++==':');count=byte(text);at=byte(text+2)*256+byte(text+4);type=byte(text+6);
        for(i=0;i<count+5;++i)sum+=byte(text+2*i);
        assert(!(sum&255));
        if(type==4){assert(count==2);high=(byte(text+8)*256+byte(text+10))<<16;}
        else if(type==0){assert((uint64_t)high+at==(uint64_t)base+n);for(i=0;i<count;++i){assert(n<length);assert(byte(text+8+2*i)==expected[n++]);}}
        else {assert(type==1 && count==0 && at==0);eof=1;}
        text+=2*(count+5);assert(*text++=='\n');if(eof)assert(!*text);
    }
    assert(eof && n==length);
}
int main(void){
    char sha[65],hex[25000];uint8_t data[8192];mat_error e;size_t i;char *million;
    mat_sha256_hex("",0,sha);assert(!strcmp(sha,"e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"));
    mat_sha256_hex("abc",3,sha);assert(!strcmp(sha,"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"));
    million=malloc(1000000);assert(million);memset(million,'a',1000000);mat_sha256_hex(million,1000000,sha);free(million);
    assert(!strcmp(sha,"cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"));
    for(i=0;i<sizeof(data);++i)data[i]=(uint8_t)(i*37+11);
    assert(mat_ihex_encode(data,sizeof(data),0,hex,sizeof(hex),&e));decode_compare(hex,data,sizeof(data),0);
    assert(mat_ihex_encode(data,100,0xfff3,hex,sizeof(hex),&e));decode_compare(hex,data,100,0xfff3);
    assert(mat_ihex_encode(data,16,0xfffffff0u,hex,sizeof(hex),&e));decode_compare(hex,data,16,0xfffffff0u);
    assert(!mat_ihex_encode(data,17,0xfffffff0u,hex,sizeof(hex),&e));
    assert(mat_ihex_encode(NULL,0,0,hex,sizeof(hex),&e));assert(!strcmp(hex,":00000001FF\n"));
    assert(!mat_ihex_encode(data,1,0,hex,8,&e));
    assert(!mat_ihex_encode(NULL,1,0,hex,sizeof(hex),&e));
    puts("test_util PASS");return 0;
}
