/* Hardware-free device geometry, fuses, generator and compatibility checks. */
#include "mat_boottool.h"
#include "../src/templates_m16.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d %s\n",__FILE__,__LINE__,#x);exit(1); } } while(0)
static unsigned word(const uint8_t *p,unsigned offset) { return p[offset]|((unsigned)p[offset+1]<<8); }

int main(void) {
    mat_config c,before;
    mat_image image;
    mat_error error;
    mat_pin pins[30];
    unsigned n=0,port,bit,rate,de,led,level,count=0,i;
    uint32_t identity;
    const unsigned rates[]={9600,19200,38400,57600,115200,230400,460800};
    const char *variants[]={"atmega16","atmega16l","atmega16a"};
    uint8_t lf,hf;
    for(i=0;i<3;++i) {
        const mat_mcu_profile *p=mat_find_mcu_profile(variants[i]);
        CHECK(p && p->flash_bytes==16384 && p->boot_start==0x3f00 && p->page_bytes==128);
        CHECK(p->info_address==0x8000 && p->eeprom_bytes==512 && !p->watchdog_fuse);
        CHECK(!memcmp(p->signature,"\x1e\x94\x03",3));
        mat_config_defaults(&c);c.led.bit=5;
        CHECK(mat_config_set_mcu(&c,variants[i],&error));
        CHECK(c.supply_mv==(i?3300u:5000u) && c.lfuse==0xbf && c.hfuse==0xce && c.led.bit==5);
        CHECK(mat_validate_config(&c,0,&error));
        CHECK(mat_generate_image(&c,0x123456,&image,&error));
        CHECK(image.flash_bytes==16384 && image.eeprom_bytes==512 && image.factory_stub_bytes==4);
        CHECK(word(image.flash,0)==0x940c && word(image.flash,2)==image.boot_enable_address/2u);
        CHECK(image.boot_enable_address==0x3f3a);
        CHECK(mat_read_image_id(&c,image.flash,image.flash_bytes,&identity,&error) && identity==0x123456);
        CHECK(!mat_read_image_id(&c,image.flash,8192,&identity,&error));
        c.supply_mv=i?2699:4499; CHECK(!mat_derive_fuses(&c,&lf,&hf,&error));
    }
    mat_config_defaults(&c);before=c;
    CHECK(!mat_config_set_mcu(&c,"atmega32",&error) && !memcmp(&c,&before,sizeof(c)));
    CHECK(mat_config_set_mcu(&c,"atmega16",&error));
    c.supply_mv=5000;
    for(i=0;i<4;++i) {
        c.eesave=i&1;c.crystal_full_swing=!(i&2);
        CHECK(mat_derive_fuses(&c,&lf,&hf,&error));
        CHECK(hf==(0xc6u|(c.eesave?0u:8u)|(c.crystal_full_swing?0u:16u)));
        CHECK((hf&0xc0u)==0xc0u && !(hf&0x20u));
    }
    CHECK(!strcmp(mat_isp_pin_role("atmega16",(mat_pin){'B',5}),"MOSI"));
    CHECK(!strcmp(mat_isp_pin_role("atmega16",(mat_pin){'B',6}),"MISO"));
    CHECK(!strcmp(mat_isp_pin_role("atmega16",(mat_pin){'B',7}),"SCK"));
    CHECK(!mat_isp_pin_role("atmega16",(mat_pin){'B',3}));
    for(port='A';port<='D';++port)for(bit=0;bit<8;++bit) {
        mat_pin pin={(char)port,bit};
        if(mat_pin_allowed("atmega16",pin))pins[n++]=pin;
    }
    CHECK(n==30);
    mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,"atmega16",&error));
    for(rate=0;rate<7;++rate)for(de=0;de<n;++de)for(led=0;led<=n;++led)for(level=0;level<(led==n?1u:2u);++level) {
        if(de==led)continue;
        c.rs485_baud=rates[rate];c.de=pins[de];c.led_enabled=led<n;c.led_active_level=level;
        c.led=led<n?pins[led]:(mat_pin){'D',3};
        CHECK(mat_generate_image(&c,0x123456,&image,&error));
        CHECK(image.code_bytes==(led<n?256u:250u));
        for(i=4;i<image.boot_start;++i)CHECK(image.flash[i]==255);
        for(i=image.boot_start+image.code_bytes;i<image.flash_bytes;++i)CHECK(image.flash[i]==255);
        CHECK(mat_read_image_id(&c,image.flash,16384,&identity,&error) && identity==0x123456);
        ++count;
    }
    mat_config_defaults(&c);CHECK(mat_generate_image(&c,0x123456,&image,&error));
    CHECK(image.flash_bytes==8192 && image.factory_stub_bytes==2 && word(image.flash,0)==0xcf9c);
    CHECK(!memcmp(image.flash+0x1f00,mat_template_led_bytes,256));
    printf("PASS ATmega16 portable core: %u baud/GPIO/LED configurations, all voltage variants, fuses, full image/ID and ATmega8 compatibility.\n",count);
    return 0;
}
