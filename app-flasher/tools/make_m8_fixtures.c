/* Synthetic current m8 profiles. No device access. Run in app-flasher/. */
#include "mat_boottool.h"
#include <stdio.h>

int main(int argc,char **argv)
{
    mat_config config;mat_error error;mat_image image;FILE *file;char path[512];int de,led;
    const char *directory=argc>1?argv[1]:"tests/fixtures";
    if(argc>2) {fprintf(stderr,"Usage: %s [output_directory]\n",argv[0]);return 2;}
    for(de=0;de<=1;++de)for(led=0;led<=1;++led) {
        mat_config_defaults(&config);
        if(!mat_config_set_mcu(&config,"atmega8l",&error)||!mat_config_set_de_enabled(&config,de,&error)) {
            fprintf(stderr,"%s\n",error.message);return 1;
        }
        config.led_enabled=led;config.led=(mat_pin){'D',de?5u:2u};config.led_active_level=de?1u:0u;
        if(!mat_generate_image(&config,0x123456,&image,&error)) {
            fprintf(stderr,"%s\n",error.message);return 1;
        }
        snprintf(path,sizeof(path),"%s/m8_fftail_de%d_led%d_123456.flash.bin",directory,de,led);
        file=fopen(path,"wb");if(!file)return 1;
        if(fwrite(image.flash,1,image.flash_bytes,file)!=image.flash_bytes) {fclose(file);return 1;}
        if(fclose(file))return 1;
    }
    return 0;
}
