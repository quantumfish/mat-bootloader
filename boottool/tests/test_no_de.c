#include "mat_boottool.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CHECK(x) do { if(!(x)){fprintf(stderr,"FAIL %d %s: %s\n",__LINE__,#x,e.message);exit(1);} } while(0)
int main(void) {
    const char *names[]={"atmega8l","atmega8","atmega16","atmega16l","atmega16a","atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};
    const unsigned rates[]={9600,19200,38400,57600,115200,230400,460800};
    mat_config c,on,parsed;mat_image before,off,after;mat_error e={{0}};mat_boot_layout layout;
    unsigned k,p,b,r,level,count=0;uint32_t id;char json[MAT_MAX_JSON_BYTES];
    for(k=0;k<sizeof(names)/sizeof(*names);++k) {
        mat_config_defaults(&c);CHECK(c.de_enabled==1);CHECK(mat_config_set_mcu(&c,names[k],&e));on=c;
        CHECK(mat_generate_image(&c,0x123456,&before,&e));
        CHECK(mat_config_set_de_enabled(&c,0,&e));CHECK(!c.de_enabled);
        CHECK(strcmp(c.bootloader_version,on.bootloader_version) && strcmp(c.template_source_sha256,on.template_source_sha256));
        CHECK(mat_generate_image(&c,0x123456,&off,&e));CHECK(off.code_bytes+(mat_find_mcu_profile(c.mcu)->has_efuse?2u:6u)==before.code_bytes);
        CHECK(mat_get_boot_layout_ex(c.mcu,1,0,&layout,&e) && !layout.de_enabled && layout.de_offset==65535u);
        CHECK(mat_config_format(&c,json,sizeof(json),&e) && mat_config_parse(json,strlen(json),&parsed,&e));
        CHECK(!parsed.de_enabled && mat_validate_config(&parsed,0,&e));
        CHECK(mat_config_set_de_enabled(&c,1,&e));CHECK(mat_generate_image(&c,0x123456,&after,&e));
        CHECK(!memcmp(before.flash,after.flash,before.flash_bytes));
        CHECK(!memcmp(&c,&on,sizeof(c)));
        CHECK(mat_get_boot_layout(c.mcu,1,&layout,&e) && layout.de_enabled && layout.de_offset<layout.boot_bytes);
        CHECK(mat_config_set_de_enabled(&c,0,&e));c.de=(mat_pin){'B',3};c.led_enabled=0;
        CHECK(!mat_shared_isp_required(&c));c.de=(mat_pin){'B',5};CHECK(!mat_shared_isp_required(&c));
        c.de=(mat_pin){'A',7};CHECK(mat_generate_image(&c,0x123456,&off,&e)); /* Unavailable stored pin is ignored. */
        CHECK(mat_config_format(&c,json,sizeof(json),&e) && mat_config_parse(json,strlen(json),&parsed,&e));
        CHECK(parsed.de.port=='A' && parsed.de.bit==7 && mat_validate_config(&parsed,0,&e));
        c.de=(mat_pin){'\"',2};CHECK(!mat_validate_config(&c,0,&e));
        c.led_enabled=1;c.de=(mat_pin){'D',2};c.led=c.de;
        CHECK(mat_generate_image(&c,0x123456,&off,&e)); /* Freed DE pin may be LED. */
        CHECK(mat_config_set_de_enabled(&c,1,&e));CHECK(!mat_validate_config(&c,0,&e));
        CHECK(mat_config_set_de_enabled(&c,0,&e));
        for(p='A';p<='D';++p)for(b=0;b<8;++b)if(mat_pin_allowed(c.mcu,(mat_pin){(char)p,b}))
        for(r=0;r<7;++r)for(level=0;level<2;++level) {
            c.led=(mat_pin){(char)p,b};c.de=c.led;c.led_active_level=level;c.rs485_baud=rates[r];
            CHECK(mat_generate_image(&c,0x123456,&off,&e));
            CHECK(mat_read_image_id(&c,off.flash,off.flash_bytes,&id,&e) && id==0x123456);
            CHECK(mat_get_boot_layout_ex(c.mcu,1,0,&layout,&e) && layout.code_bytes==off.code_bytes);
            ++count;
        }
    }
    mat_config_defaults(&c);CHECK(!mat_config_set_de_enabled(&c,2,&e));CHECK(c.de_enabled==1);
    puts("PASS no-DE core: original DE-on bytes restored, mode provenance/layout/JSON, freed LED pin, ignored DE/ISP and 12 MCU profiles.");
    printf("no-DE baud/LED/polarity configurations=%u\n",count);return 0;
}
