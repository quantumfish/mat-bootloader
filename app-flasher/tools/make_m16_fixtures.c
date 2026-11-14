/* Synthetic test identities only. No device access. Run from app-flasher/. */
#include "mat_boottool.h"
#include <stdio.h>
#include <string.h>
int main(void)
{
    static const char *names[]={"m16_pd5_115200_123456.flash.bin","m16_pa7_low_pc7_57600_123456.flash.bin","m16_noled_pb7_9600_123456.flash.bin"};
    mat_config config;mat_error error;mat_image image;FILE *file;char path[256];unsigned i;
    for(i=0;i<3u;++i) {
        mat_config_defaults(&config);
        if(!mat_config_set_mcu(&config,"atmega16",&error))return 1;
        config.led=(mat_pin){'D',5};
        if(i==1u) {
            config.led=(mat_pin){'A',7};config.led_active_level=0;
            config.de=(mat_pin){'C',7};config.rs485_baud=57600;
        }
        if(i==2u) {
            config.led_enabled=0;config.de=(mat_pin){'B',7};config.rs485_baud=9600;
        }
        if(!mat_generate_image(&config,0x123456,&image,&error)) {
            fprintf(stderr,"%s\n",error.message);return 1;
        }
        snprintf(path,sizeof(path),"tests/fixtures/%s",names[i]);
        file=fopen(path,"wb");if(!file)return 1;
        if(fwrite(image.flash,1,image.flash_bytes,file)!=image.flash_bytes) {fclose(file);return 1;}
        if(fclose(file))return 1;
    }
    return 0;
}
