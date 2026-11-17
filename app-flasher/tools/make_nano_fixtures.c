/* Exact Nano 16 MHz / 250000 baud fixtures; never opens a target. */
#include "mat_boottool.h"
#include <stdio.h>

int main(int argc,char **argv)
{
    mat_config config;mat_error error;mat_image image;
    uint8_t low,high,extended;int de,pb;FILE *file;char path[512];
    const char *directory=argc>1?argv[1]:"tests/fixtures";
    if(argc>2) {fprintf(stderr,"Usage: %s [output_directory]\n",argv[0]);return 2;}
    for(pb=0;pb<=1;++pb)for(de=0;de<=1;++de) {
        mat_config_defaults(&config);
        if(!mat_config_set_mcu(&config,pb?"atmega328pb":"atmega328p",&error)||
           !mat_config_set_de_enabled(&config,de,&error)) {
            fprintf(stderr,"%s\n",error.message);return 1;
        }
        config.cpu_hz=16000000u;config.supply_mv=5000u;config.bod_mv=4300u;
        config.rs485_baud=250000u;config.de=(mat_pin){'D',2};
        config.led_enabled=1;config.led=(mat_pin){'D',5};config.led_active_level=1;
        if(!mat_derive_fuses(&config,&low,&high,&error)||
           !mat_derive_efuse(&config,&extended,&error)) {
            fprintf(stderr,"%s\n",error.message);return 1;
        }
        config.lfuse=low;config.hfuse=high;config.efuse=extended;
        if(!mat_generate_image(&config,0x123456u,&image,&error)) {
            fprintf(stderr,"%s\n",error.message);return 1;
        }
        if(image.code_bytes!=(de?256u:250u)||image.boot_bytes!=512u) {
            fprintf(stderr,"Unexpected Nano geometry\n");return 1;
        }
        snprintf(path,sizeof(path),"%s/%s_nano_16mhz_250000_%s_pd5_123456.flash.bin",
                 directory,pb?"atmega328pb":"atmega328",de?"de_pd2":"no_de");
        file=fopen(path,"wb");if(!file)return 1;
        if(fwrite(image.flash,1,image.flash_bytes,file)!=image.flash_bytes) {fclose(file);return 1;}
        if(fclose(file))return 1;
        printf("%s %s\n",path,image.flash_sha256);
    }
    return 0;
}
