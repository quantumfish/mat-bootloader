/* Hardware-free exact clock/UART, oscillator fuse and MCU-grade matrix. */
#include "mat_boottool.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static mat_error error;
#define CHECK(x) do { if(!(x)){fprintf(stderr,"FAIL line %d: %s: %s\n",__LINE__,#x,error.message);exit(1);} }while(0)
int main(void) {
    const char *mcus[]={"atmega8l","atmega16","atmega16l","atmega16a","atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};
    const unsigned hz[]={3686400,4000000,7372800,8000000,12000000,16000000,20000000};
    const unsigned rates[]={9600,19200,38400,57600,115200,230400,250000,460800};
    unsigned m,f,s,b,de,images=0,negative=0,clock_cases=0;
    mat_config c,before,bad,reference;mat_image image,original;uint8_t low,high,extended;
    for(m=0;m<11;++m)for(f=0;f<7;++f)for(s=0;s<3;++s){
        unsigned limit=(m==0||m==2)?8000000u:m<4?16000000u:20000000u;
        int clock_ok=hz[f]<=limit,osc_ok=!(s==2&&m==10)&&!(s==1&&hz[f]>(m<4?8000000u:16000000u));
        CHECK(mat_clock_allowed(mcus[m],hz[f])==clock_ok);
        mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,mcus[m],&error));
        c.supply_mv=5000;c.bod_mv=0;c.cpu_hz=hz[f];c.crystal_full_swing=s==2;
        strcpy(c.clock_type,s?"external_crystal":"external_clock");strcpy(c.clock_startup,s?"16k_65ms":"6ck_65ms");
        CHECK(mat_derive_fuses(&c,&low,&high,&error)==(clock_ok&&osc_ok));++clock_cases;
        if(!(clock_ok&&osc_ok)){++negative;continue;}
        CHECK(mat_derive_efuse(&c,&extended,&error));c.lfuse=low;c.hfuse=high;c.efuse=extended;
        if(m>=4) CHECK(low==(!s?0xe0u:s==2?0xf7u:hz[f]<8000000u?0xfdu:0xffu));
        else {CHECK(low==(!s?0xe0u:0xffu));CHECK(((high&0x10u)==0)==(s==2));}
        for(b=0;b<8;++b){
            int exact=hz[f]%(16u*rates[b])==0u&&hz[f]/(16u*rates[b])<=256u;
            CHECK(mat_baud_allowed(hz[f],rates[b])==exact);c.rs485_baud=rates[b];
            CHECK(mat_validate_config(&c,0,&error)==exact);
            if(!exact){CHECK(!mat_generate_image(&c,0x123456,&image,&error));++negative;continue;}
            for(de=0;de<2;++de){
                CHECK(mat_config_set_de_enabled(&c,(int)de,&error));
                CHECK(mat_generate_image(&c,0x123456,&image,&error));
                CHECK(image.code_bytes<=256u);++images;
            }
        }
        bad=c;bad.supply_mv=4499u;bad.bod_mv=0;
        CHECK(mat_derive_fuses(&bad,&low,&high,&error)==(hz[f]<=8000000u&&m!=1));
        bad=c;bad.supply_mv=5501u;CHECK(!mat_derive_fuses(&bad,&low,&high,&error));
    }
    CHECK(!mat_clock_allowed("ATmega328P",16000000)&&!mat_clock_allowed("atmega328p",1000000));
    CHECK(!mat_baud_allowed(16000000,115200)&&!mat_baud_allowed(3686400,460800));
    CHECK(!mat_baud_allowed(0,0)&&!mat_baud_allowed(16000000,0xffffffffu));
    mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,"atmega328p",&error));
    before=c;CHECK(!mat_config_set_clock(&c,16000000,&error)&&!memcmp(&c,&before,sizeof(c)));
    c.supply_mv=5000;CHECK(mat_config_set_clock(&c,20000000,&error));
    CHECK(c.crystal_full_swing&&c.rs485_baud==250000&&c.lfuse==0xf7);
    CHECK(mat_config_set_mcu(&c,"atmega328pb",&error));CHECK(c.cpu_hz==7372800&&!c.crystal_full_swing&&c.lfuse==0xfd);
    before=c;CHECK(!mat_config_set_clock(&c,20000000,&error)&&!memcmp(&c,&before,sizeof(c)));
    strcpy(c.clock_type,"external_clock");strcpy(c.clock_startup,"6ck_65ms");
    CHECK(mat_config_set_clock(&c,20000000,&error)&&c.cpu_hz==20000000&&c.lfuse==0xe0);
    for(m=0;m<11;++m){
        mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,"atmega328pb",&error));c.supply_mv=5000;
        CHECK(mat_config_set_clock(&c,16000000,&error));CHECK(mat_config_set_mcu(&c,mcus[m],&error));
        CHECK(c.cpu_hz==((m==0||m==2)?7372800u:16000000u));CHECK(mat_validate_config(&c,0,&error));
    }
    /* The physically qualified Nano factory bytes/fuses are unchanged. */
    mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,"atmega328pb",&error));c.supply_mv=5000;c.bod_mv=4300;
    c.led=(mat_pin){'D',5};CHECK(mat_config_set_de_enabled(&c,0,&error));CHECK(mat_config_set_clock(&c,16000000,&error));
    CHECK(c.lfuse==0xff&&c.hfuse==0xce&&c.efuse==0xf4);CHECK(mat_generate_image(&c,0x123456,&image,&error));
    reference=c;CHECK(mat_config_set_clock(&reference,7372800,&error));CHECK(reference.rs485_baud==115200);
    CHECK(mat_generate_image(&reference,0x123456,&original,&error));CHECK(!memcmp(image.flash,original.flash,sizeof(image.flash)));
    printf("PASS clock matrix: %u MCU/frequency/source cases, %u generated exact-baud DE/no-DE images, %u rejected combinations; voltage/CKSEL/source limits, atomic changes, PB16 byte equivalence.\n",clock_cases,images,negative);
    return 0;
}
