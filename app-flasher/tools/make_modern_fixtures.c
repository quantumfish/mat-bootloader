/* Synthetic images for native/session tests. No device access. Run in app-flasher/. */
#include "mat_boottool.h"
#include <stdio.h>
#include <string.h>

int main(int argc,char **argv)
{
    static const char *mcus[]={"atmega88","atmega168","atmega328"};
    static const char *variants[]={"pd5","pc5_low_pb2","noled_pb1"};
    mat_config config;mat_error error;mat_image image;FILE *file;char path[512];unsigned i,j;
    int legacy=argc>1&&!strcmp(argv[1],"--legacy");
    const char *directory=argc>1+legacy?argv[1+legacy]:"tests/fixtures";
    if(argc>2+legacy) {fprintf(stderr,"Usage: %s [--legacy] [output_directory]\n",argv[0]);return 2;}
    for(i=0;i<3u;++i)for(j=0;j<3u;++j) {
        if(legacy&&i!=2u)continue;
        mat_config_defaults(&config);
        if(!mat_config_set_mcu(&config,mcus[i],&error)) {fprintf(stderr,"%s\n",error.message);return 1;}
        config.led=(mat_pin){'D',5};
        if(j==1u) {
            config.led=(mat_pin){'C',5};config.led_active_level=0;
            config.de=(mat_pin){'B',2};config.rs485_baud=57600;
        }
        if(j==2u) {
            config.led_enabled=0;config.de=(mat_pin){'B',1};config.rs485_baud=9600;
        }
        if(legacy&&!mat_config_set_boot_revision(&config,MAT_BOOT_REVISION_LEGACY_MODERN,&error)) {
            fprintf(stderr,"%s\n",error.message);return 1;
        }
        if(!mat_generate_image(&config,0x123456,&image,&error)) {
            fprintf(stderr,"%s/%s: %s\n",mcus[i],variants[j],error.message);return 1;
        }
        snprintf(path,sizeof(path),"%s/%s_%s%s_123456.flash.bin",directory,mcus[i],legacy?"sparse_":"",variants[j]);
        file=fopen(path,"wb");if(!file)return 1;
        if(fwrite(image.flash,1,image.flash_bytes,file)!=image.flash_bytes) {fclose(file);return 1;}
        if(fclose(file))return 1;
    }
    return 0;
}
