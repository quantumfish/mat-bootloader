/* GPL-3.0: exact r2 boot verification through the frozen BootTool generator. */
#include "mat_boottool.h"
#include <stdio.h>
#include <string.h>

__declspec(dllexport) int inspect_flash(const unsigned char *flash,unsigned length,unsigned baud,unsigned selected_id,char *out,unsigned capacity)
{
    mat_config config;mat_error error;mat_image image;uint32_t id;
    unsigned de,led,enabled,level;mat_pin pins[18];unsigned count=0,port,bit;
    if(!flash||length!=8192||!out||capacity<512)return 0;
    for(port=0;port<3;++port)for(bit=port==2?2:0;bit<6u+(port==2?2u:0u);++bit)
        pins[count++]=(mat_pin){(char)('B'+port),bit};
    mat_config_defaults(&config);config.rs485_baud=baud;
    for(enabled=0;enabled<=1;++enabled) {
        config.led_enabled=(int)enabled;config.de=(mat_pin){'D',2};config.led=(mat_pin){'D',3};
        if(!mat_read_image_id(&config,flash,length,&id,&error)||id!=selected_id)continue;
        for(de=0;de<count;++de)for(led=0;led<(enabled?count:1u);++led)for(level=0;level<(enabled?2u:1u);++level) {
            config.de=pins[de];config.led=pins[led];config.led_active_level=level;
            if(!mat_generate_image(&config,id,&image,&error))continue;
            if(memcmp(flash+MAT_BOOT_START,image.flash+MAT_BOOT_START,MAT_BOOT_BYTES))continue;
            snprintf(out,capacity,"{\"profile\":\"%s\",\"mcu\":\"ATmega8L\",\"id\":\"%06X\",\"baud\":%u,\"de\":\"P%c%u\",\"led_enabled\":%s,\"led\":\"P%c%u\",\"led_active_level\":%u}",
                MAT_BOOT_VERSION,id,baud,config.de.port,config.de.bit,enabled?"true":"false",config.led.port,config.led.bit,level);
            return 1;
        }
    }
    snprintf(out,capacity,"Exact guard24 r2 boot profile/ID/CRC/baud did not match. No writes permitted.");return 0;
}
