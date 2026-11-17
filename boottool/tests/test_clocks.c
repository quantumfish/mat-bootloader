/* Hardware-free exact clock/UART, oscillator fuse and MCU-grade matrix. */
#include "mat_boottool.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static mat_error error;
#define CHECK(x) do { if(!(x)){fprintf(stderr,"FAIL line %d: %s: %s\n",__LINE__,#x,error.message);exit(1);} }while(0)
int main(void) {
    const char *mcus[]={"atmega8l","atmega8","atmega16","atmega16l","atmega16a","atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};
    const unsigned hz[]={3686400,4000000,7372800,8000000,12000000,16000000,20000000,1000000};
    const unsigned rates[]={9600,19200,38400,57600,115200,230400,250000,460800,4800};
    unsigned m,f,s,b,de,images=0,negative=0,clock_cases=0;
    mat_config c,before,bad,reference;mat_image image,original;uint8_t low,high,extended;
    for(m=0;m<sizeof(mcus)/sizeof(*mcus);++m)for(f=0;f<sizeof(hz)/sizeof(*hz);++f)for(s=0;s<3;++s){
        const mat_mcu_profile *profile=mat_find_mcu_profile(mcus[m]);
        int low_grade=!strcmp(mcus[m],"atmega8l")||!strcmp(mcus[m],"atmega16l");
        unsigned limit=low_grade?8000000u:profile->has_efuse?20000000u:16000000u;
        int clock_ok=hz[f]<=limit,osc_ok=!(s==2&&!strcmp(mcus[m],"atmega328pb"))&&!(s==1&&hz[f]>(profile->has_efuse?16000000u:8000000u));
        CHECK(mat_clock_allowed(mcus[m],hz[f])==clock_ok);
        mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,mcus[m],&error));
        c.supply_mv=5000;c.bod_mv=0;c.cpu_hz=hz[f];c.crystal_full_swing=s==2;
        strcpy(c.clock_type,s?"external_crystal":"external_clock");strcpy(c.clock_startup,s?"16k_65ms":"6ck_65ms");
        CHECK(mat_derive_fuses(&c,&low,&high,&error)==(clock_ok&&osc_ok));++clock_cases;
        if(!(clock_ok&&osc_ok)){++negative;continue;}
        CHECK(mat_derive_efuse(&c,&extended,&error));c.lfuse=low;c.hfuse=high;c.efuse=extended;
        /* The application may disable/re-enable WDT: hardware WDTON must be 1.
         * ATmega16/L/A has no WDTON; bit6 is JTAGEN and remains disabled. */
        CHECK(!profile->watchdog_fuse || (high & (profile->has_efuse?0x10u:0x40u)));
        if(profile->has_efuse) CHECK(low==(!s?0xe0u:s==2?0xf7u:hz[f]<3000000u?0xfbu:hz[f]<8000000u?0xfdu:0xffu));
        else {CHECK(low==(!s?0xe0u:s==1&&hz[f]<3000000u?0xfdu:0xffu));CHECK(((high&0x10u)==0)==(s==2));}
        for(b=0;b<sizeof(rates)/sizeof(*rates);++b){
            unsigned n=(hz[f]+8u*rates[b])/(16u*rates[b]);
            double actual=n?(double)hz[f]/(16.0*n):0.0;
            double error_fraction=actual/rates[b]-1.0;
            int exact=n>=1&&n<=256&&error_fraction>=-0.02&&error_fraction<=0.02;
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
        CHECK(mat_derive_fuses(&bad,&low,&high,&error)==(hz[f]<=8000000u&&profile->minimum_supply_mv<=4499u));
        bad=c;bad.supply_mv=5501u;CHECK(!mat_derive_fuses(&bad,&low,&high,&error));
    }
    CHECK(!mat_clock_allowed("ATmega328P",16000000)&&!mat_clock_allowed("atmega328p",999999));
    CHECK(!mat_baud_allowed(16000000,115200)&&!mat_baud_allowed(3686400,460800));
    CHECK(!mat_baud_allowed(0,0)&&!mat_baud_allowed(16000000,0xffffffffu));
    mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,"atmega328p",&error));
    before=c;CHECK(!mat_config_set_clock(&c,16000000,&error)&&!memcmp(&c,&before,sizeof(c)));
    c.supply_mv=5000;CHECK(mat_config_set_clock(&c,20000000,&error));
    CHECK(c.crystal_full_swing&&c.rs485_baud==115200&&c.lfuse==0xf7);
    CHECK(mat_config_set_mcu(&c,"atmega328pb",&error));CHECK(c.cpu_hz==7372800&&!c.crystal_full_swing&&c.lfuse==0xfd);
    before=c;CHECK(!mat_config_set_clock(&c,20000000,&error)&&!memcmp(&c,&before,sizeof(c)));
    strcpy(c.clock_type,"external_clock");strcpy(c.clock_startup,"6ck_65ms");
    CHECK(mat_config_set_clock(&c,20000000,&error)&&c.cpu_hz==20000000&&c.lfuse==0xe0);
    for(m=0;m<sizeof(mcus)/sizeof(*mcus);++m){
        mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,"atmega328pb",&error));c.supply_mv=5000;
        CHECK(mat_config_set_clock(&c,16000000,&error));CHECK(mat_config_set_mcu(&c,mcus[m],&error));
        CHECK(c.cpu_hz==((!strcmp(mcus[m],"atmega8l")||!strcmp(mcus[m],"atmega16l"))?7372800u:16000000u));CHECK(mat_validate_config(&c,0,&error));
    }
    /* WDT-off Nano uses WDTON unprogrammed; equal UART divisors keep code identical. */
    mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,"atmega328pb",&error));c.supply_mv=5000;c.bod_mv=4300;
    c.led=(mat_pin){'D',5};CHECK(mat_config_set_de_enabled(&c,0,&error));CHECK(mat_config_set_clock(&c,16000000,&error));
    CHECK(c.lfuse==0xff&&c.hfuse==0xde&&c.efuse==0xf4);CHECK(mat_generate_image(&c,0x123456,&image,&error));
    reference=c;CHECK(mat_config_set_clock(&reference,7372800,&error));CHECK(reference.rs485_baud==115200);
    CHECK(mat_generate_image(&reference,0x123456,&original,&error));CHECK(!memcmp(image.flash,original.flash,sizeof(image.flash)));
    /* Independent pin of the exact 328P image tested on Pro Mini/CP210x. */
    CHECK(mat_config_set_mcu(&c,"atmega328p",&error));
    c.supply_mv=3300;c.bod_mv=2700;CHECK(mat_config_set_clock(&c,8000000,&error));
    c.led=(mat_pin){'B',5};c.led_enabled=1;c.led_active_level=1;c.de=(mat_pin){'D',2};
    CHECK(mat_config_set_de_enabled(&c,1,&error));CHECK(mat_generate_image(&c,0x0112e1,&image,&error));
    {char digest[65];mat_sha256_hex(image.flash+image.boot_start,256,digest);
     CHECK(!strcmp(digest,"06c1b2269855d5d797ffe077641970b8952dcfb6b385f6fa855f0fdd1731943d"));
     mat_sha256_hex(image.flash+image.boot_start,512,digest);
     CHECK(!strcmp(digest,"c8a5c2ee7e5308152e96bfcadd5760e97c77b289c3e3364cf88bc2fbabe0470c"));}
    /* Exact distinct classic image installed and read back on MAT/FT232. */
    mat_config_defaults(&c);c.led=(mat_pin){'D',5};
    CHECK(mat_generate_image(&c,0x01132e,&image,&error));
    {char digest[65];mat_sha256_hex(image.flash+image.boot_start,256,digest);
     CHECK(!strcmp(digest,"242d835fcce125b5c7b40ad153bfb502e6e542aa5de90bf9b28a71f2b493965f"));}
    for(m=0;m<sizeof(mcus)/sizeof(*mcus);++m){
        char json[8192];mat_config restored;const mat_mcu_profile *p=mat_find_mcu_profile(mcus[m]);
        mat_config_defaults(&c);c.supply_mv=5000;c.bod_mv=0;
        CHECK(mat_config_set_mcu(&c,mcus[m],&error));
        strcpy(c.clock_type,"internal_rc");strcpy(c.clock_startup,"6ck_65ms");c.crystal_full_swing=0;
        CHECK(mat_config_set_clock(&c,8000000,&error));
        CHECK(c.lfuse==(p->has_efuse?0xe2:0xe4));
        CHECK(mat_generate_image(&c,0x123456,&image,&error));
        CHECK(mat_config_format(&c,json,sizeof(json),&error)&&mat_config_parse(json,strlen(json),&restored,&error));
        CHECK(!strcmp(restored.clock_type,"internal_rc")&&restored.cpu_hz==8000000&&restored.lfuse==c.lfuse);
        CHECK(mat_generate_image(&restored,0x123456,&original,&error));
        CHECK(!memcmp(image.flash,original.flash,sizeof(image.flash)));
        reference=c;strcpy(reference.clock_type,"external_clock");CHECK(mat_config_set_clock(&reference,8000000,&error));
        CHECK(mat_generate_image(&reference,0x123456,&original,&error));
        CHECK(!memcmp(image.flash,original.flash,sizeof(image.flash)));
        bad=c;bad.cpu_hz=4000000;CHECK(!mat_derive_fuses(&bad,&low,&high,&error));
        c=reference;c.supply_mv=1800;
        CHECK(!mat_derive_fuses(&c,&low,&high,&error));
        CHECK(mat_config_set_clock(&c,4000000,&error)==p->has_efuse);
        if(p->has_efuse)CHECK(mat_generate_image(&c,0x123456,&image,&error));
    }
    printf("PASS clock matrix: %u MCU/frequency/source cases, %u generated exact-baud DE/no-DE images, %u rejected combinations; voltage/CKSEL/source limits, atomic changes, PB16 byte equivalence and exact MAT8L/ProMini328P power-entry code hashes.\n",clock_cases,images,negative);
    return 0;
}
