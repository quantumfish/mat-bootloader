#include "mat_boottool.h"
#include "templates.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
int main(void) {
    const uint32_t ids[]={1,0x123456,0x010000,0x000100,0x0000ff,0xfffffe};
    const unsigned rates[]={9600,19200,38400,57600,115200,230400,460800};
    mat_config config;mat_image image;mat_error error;uint32_t decoded;
    unsigned led,r,i,k,bit,cases=0;
    for(led=0;led<2;++led)for(r=0;r<7;++r)for(i=0;i<6;++i){
        const mat_firmware_template *t=led?&mat_template_led:&mat_template_none;
        mat_config_defaults(&config);config.led_enabled=(int)led;config.rs485_baud=rates[r];
        assert(mat_generate_image(&config,ids[i],&image,&error));
        assert(mat_read_image_id(&config,image.flash,image.flash_bytes,&decoded,&error)&&decoded==ids[i]);++cases;
        for(k=0;k<4;++k)for(bit=0;bit<8;++bit){
            unsigned offset=MAT_BOOT_START+t->id_offsets[k]+(bit>=4u);
            uint8_t mask=(uint8_t)(1u<<(bit%4u));
            image.flash[offset]^=mask;
            assert(!mat_read_image_id(&config,image.flash,image.flash_bytes,&decoded,&error));++cases;
            image.flash[offset]^=mask;
        }
        image.flash[MAT_BOOT_START+t->id_offsets[0]+1]^=0x80;
        assert(!mat_read_image_id(&config,image.flash,image.flash_bytes,&decoded,&error));++cases;
        image.flash[MAT_BOOT_START+t->id_offsets[0]+1]^=0x80;
        if(image.code_bytes<image.boot_bytes){
            image.flash[MAT_BOOT_START+image.code_bytes]^=1;
            assert(!mat_read_image_id(&config,image.flash,image.flash_bytes,&decoded,&error));++cases;
        }
        assert(!mat_read_image_id(&config,image.flash,image.flash_bytes-1,&decoded,&error));++cases;
    }
    for(led=0;led<2;++led)for(r=0;r<7;++r)for(i=0;i<6;++i){
        mat_config_defaults(&config);assert(mat_config_set_mcu(&config,"atmega16",&error));
        config.led_enabled=(int)led;config.rs485_baud=rates[r];
        assert(mat_generate_image(&config,ids[i],&image,&error));
        assert(mat_read_image_id(&config,image.flash,image.flash_bytes,&decoded,&error)&&decoded==ids[i]);++cases;
        assert(!mat_read_image_id(&config,image.flash,8192,&decoded,&error));++cases;
        if(image.code_bytes<image.boot_bytes){
            image.flash[image.boot_start+image.code_bytes]^=1;
            assert(!mat_read_image_id(&config,image.flash,image.flash_bytes,&decoded,&error));++cases;
        }
    }
    {const char *names[]={"atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};unsigned m;
     for(m=0;m<sizeof(names)/sizeof(*names);++m)for(led=0;led<2;++led){
        mat_boot_layout layout;
        mat_config_defaults(&config);assert(mat_config_set_mcu(&config,names[m],&error));config.led_enabled=(int)led;
        assert(mat_get_boot_layout(config.mcu,(int)led,&layout,&error));
        assert(mat_generate_image(&config,0x123456,&image,&error));
        assert(mat_read_image_id(&config,image.flash,image.flash_bytes,&decoded,&error)&&decoded==0x123456);++cases;
        for(k=0;k<4;++k)for(bit=0;bit<8;++bit){
            unsigned offset=image.boot_start+layout.id_offsets[k]+(bit>=4u);uint8_t mask=(uint8_t)(1u<<(bit%4u));
            image.flash[offset]^=mask;assert(!mat_read_image_id(&config,image.flash,image.flash_bytes,&decoded,&error));++cases;image.flash[offset]^=mask;}
        assert(!mat_read_image_id(&config,image.flash,image.flash_bytes-1,&decoded,&error));++cases;
     }}
    {const char *names[]={"atmega8l","atmega8","atmega16","atmega16l","atmega16a","atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};unsigned m;
     for(m=0;m<sizeof(names)/sizeof(*names);++m)for(led=0;led<2;++led){
        mat_boot_layout layout;
        mat_config_defaults(&config);assert(mat_config_set_mcu(&config,names[m],&error));
        assert(mat_config_set_de_enabled(&config,0,&error));config.led_enabled=(int)led;
        assert(mat_get_boot_layout_ex(config.mcu,(int)led,0,&layout,&error)&&!layout.de_enabled&&layout.de_offset==0xffffu);
        assert(mat_generate_image(&config,0x123456,&image,&error));
        assert(mat_read_image_id(&config,image.flash,image.flash_bytes,&decoded,&error)&&decoded==0x123456);++cases;
        for(k=0;k<4;++k)for(bit=0;bit<8;++bit){
            unsigned offset=image.boot_start+layout.id_offsets[k]+(bit>=4u);uint8_t mask=(uint8_t)(1u<<(bit%4u));
            image.flash[offset]^=mask;assert(!mat_read_image_id(&config,image.flash,image.flash_bytes,&decoded,&error));++cases;image.flash[offset]^=mask;}
     }}
    printf("PASS automatic readback ID: %u cases, all families, DE/no-DE and LED/no-LED, baud rates, ID/CRC corruption and required full read length; no hardware.\n",cases);
    return 0;
}
