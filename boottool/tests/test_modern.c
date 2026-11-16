/* Hardware-free modern AVR geometry, fuses, patch layout and JSON checks. */
#include "mat_boottool.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d %s: %s\n",__FILE__,__LINE__,#x,error.message);exit(1); } } while(0)
int main(void) {
    const char *names[]={"atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};
    const uint8_t signatures[][3]={{30,147,10},{30,147,15},{30,148,6},{30,148,11},{30,149,20},{30,149,15},{30,149,22}};
    const unsigned rates[]={9600,19200,38400,57600,115200,230400,460800};
    const unsigned bod[]={0,2700,4300};
    mat_config c,roundtrip;mat_image image;mat_error error={{0}};mat_boot_layout layout;
    mat_pin pins[18];unsigned count=0,n=0,k,i,j,rate,de,led,level;uint8_t lf,hf,ef;uint32_t id;
    char json[MAT_MAX_JSON_BYTES],digest[65];
    for(i='A';i<='D';++i)for(j=0;j<8;++j)if(mat_pin_allowed("atmega88",(mat_pin){(char)i,j}))pins[n++]=(mat_pin){(char)i,j};
    CHECK(n==18);
    for(k=0;k<sizeof(names)/sizeof(*names);++k) {
        const mat_mcu_profile *p=mat_find_mcu_profile(names[k]);
        CHECK(p && p->flash_bytes==(k<2?8192u:k<4?16384u:32768u));
        CHECK(p->page_bytes==(k<2?64u:128u) && p->boot_bytes==(k<4?256u:512u));
        CHECK(p->eeprom_bytes==(k<4?512u:1024u) && p->has_efuse && p->efuse_mask==(k==6?15u:7u));
        CHECK(p->watchdog_fuse && p->info_address==0x8000 && !memcmp(p->signature,signatures[k],3));
        mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,names[k],&error));
        CHECK(c.lfuse==(k==6?0xfdu:0xf7u) && c.hfuse==(k<4?0xddu:0xdeu) && c.efuse==(k<4?0xfeu:k==6?0xf5u:0xfdu));
        CHECK(!strcmp(mat_isp_pin_role(c.mcu,(mat_pin){'B',3}),"MOSI"));
        CHECK(!strcmp(mat_isp_pin_role(c.mcu,(mat_pin){'B',4}),"MISO"));
        CHECK(!strcmp(mat_isp_pin_role(c.mcu,(mat_pin){'B',5}),"SCK"));
        for(i=0;i<3;++i)for(j=0;j<2;++j) {
            c.bod_mv=bod[i];c.supply_mv=5000;c.eesave=j;
            CHECK(mat_derive_fuses(&c,&lf,&hf,&error) && mat_derive_efuse(&c,&ef,&error));
            CHECK(lf==(k==6?0xfdu:0xf7u) && !(hf&0x20) && (hf&0x10) && (hf&0xc0)==0xc0 && (!!(hf&8)==!j));
            CHECK((k<4?(hf&7):(ef&7))==(i==0?7u:i==1?5u:4u));
            CHECK((k<4?(ef&7):(hf&7))==6u);
        }
        c.bod_mv=1800;CHECK(!mat_derive_fuses(&c,&lf,&hf,&error));
        c.bod_mv=4300;c.supply_mv=3300;CHECK(!mat_derive_fuses(&c,&lf,&hf,&error));
        mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,names[k],&error));
        c.crystal_full_swing=0;CHECK(mat_derive_fuses(&c,&lf,&hf,&error) && lf==0xfd);
        strcpy(c.clock_type,"external_clock");strcpy(c.clock_startup,"6ck_65ms");
        CHECK(mat_derive_fuses(&c,&lf,&hf,&error) && lf==0xe0);
        mat_config_defaults(&c);CHECK(mat_config_set_mcu(&c,names[k],&error));
        CHECK(mat_config_format(&c,json,sizeof(json),&error) && mat_config_parse(json,strlen(json),&roundtrip,&error));
        CHECK(roundtrip.efuse==c.efuse && mat_validate_config(&roundtrip,0,&error));
        c.efuse^=1;CHECK(!mat_validate_config(&c,0,&error));c.efuse^=1;
        for(rate=0;rate<7;++rate)for(de=0;de<n;++de)for(led=0;led<=n;++led)for(level=0;level<(led==n?1u:2u);++level) {
            if(de==led)continue;
            c.rs485_baud=rates[rate];c.de=pins[de];c.led_enabled=led<n;c.led_active_level=level;c.led=led<n?pins[led]:(mat_pin){'D',3};
            CHECK(mat_generate_image(&c,0x123456,&image,&error));
            CHECK(image.code_bytes==(led<n?256u:(k<4?252u:250u)) && image.boot_bytes==p->boot_bytes);
            CHECK(mat_read_image_id(&c,image.flash,image.flash_bytes,&id,&error) && id==0x123456);
            CHECK(mat_get_boot_layout(c.mcu,c.led_enabled,&layout,&error));
            CHECK(layout.boot_bytes==image.boot_bytes && layout.code_bytes==image.code_bytes);
            CHECK(layout.gpio_port_io[0]==255 && layout.gpio_port_io[1]==5 && layout.gpio_port_io[2]==8 && layout.gpio_port_io[3]==11);
            for(i=0;i<4;++i)CHECK(layout.id_offsets[i]+1<layout.boot_bytes);
            if(k>=4)for(i=p->boot_start+image.code_bytes;i<p->flash_bytes;++i)CHECK(image.flash[i]==255);
            mat_sha256_hex(image.eeprom,image.eeprom_bytes,digest);CHECK(!strcmp(digest,image.eeprom_sha256));
            ++count;
        }
    }
    printf("PASS modern portable core: %u baud/GPIO/LED configurations; 7 exact signatures, fuses/EF, geometry, layout, JSON and ID.\n",count);
    return 0;
}
