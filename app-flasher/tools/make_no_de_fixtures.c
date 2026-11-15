/* Synthetic no-DE images for exact native verification; no target access. */
#include "mat_boottool.h"
#include <stdio.h>
#include <string.h>
int main(int argc,char **argv)
{
    static const char *mcus[]={"atmega8l","atmega16","atmega88","atmega168","atmega328"};
    mat_config config;mat_error error;mat_image image;FILE *file;char path[512];unsigned i,led;
    int legacy=argc>1&&!strcmp(argv[1],"--legacy");
    const char *directory=argc>1+legacy?argv[1+legacy]:"tests/fixtures";
    if(argc>2+legacy) {fprintf(stderr,"Usage: %s [--legacy] [output_directory]\n",argv[0]);return 2;}
    for(i=0;i<5u;++i)for(led=0;led<2u;++led) {
        if(legacy&&i!=4u)continue;
        mat_config_defaults(&config);
        if(!mat_config_set_mcu(&config,mcus[i],&error)||!mat_config_set_de_enabled(&config,0,&error)) {
            fprintf(stderr,"%s\n",error.message);return 1;
        }
        config.led_enabled=(int)led;config.led=(mat_pin){'D',2};config.led_active_level=0;
        if(legacy&&!mat_config_set_boot_revision(&config,MAT_BOOT_REVISION_LEGACY_MODERN,&error)) {
            fprintf(stderr,"%s\n",error.message);return 1;
        }
        if(!mat_generate_image(&config,0x123456,&image,&error)) {
            fprintf(stderr,"%s: %s\n",mcus[i],error.message);return 1;
        }
        snprintf(path,sizeof(path),"%s/%s_%sno_de_%s_123456.flash.bin",directory,mcus[i],legacy?"sparse_":"",led?"pd2_low":"noled");
        file=fopen(path,"wb");if(!file)return 1;
        if(fwrite(image.flash,1,image.flash_bytes,file)!=image.flash_bytes) {fclose(file);return 1;}
        if(fclose(file))return 1;
    }
    return 0;
}
