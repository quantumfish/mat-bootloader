/* Offline integration fixtures from every current MCU/clock/UART/mode profile. */
#include "mat_boottool.h"
#include <stdio.h>
#include <string.h>

int main(int argc,char **argv)
{
    static const char *names[]={"atmega8","atmega8l","atmega16","atmega16l","atmega16a","atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};
    static const unsigned clocks[]={1000000u,3686400u,4000000u,7372800u,8000000u,12000000u,16000000u,20000000u};
    static const unsigned bauds[]={4800u,9600u,19200u,38400u,57600u,115200u,230400u,250000u,460800u};
    unsigned m,c,b,count=0;int de,led;char path[1024];FILE *file;
    mat_config config;mat_error error;mat_image image;
    if(argc!=2){fprintf(stderr,"Usage: %s output_directory\n",argv[0]);return 2;}
    for(m=0;m<sizeof(names)/sizeof(names[0]);++m)for(c=0;c<sizeof(clocks)/sizeof(clocks[0]);++c) {
        if(!mat_clock_allowed(names[m],clocks[c]))continue;
        for(b=0;b<sizeof(bauds)/sizeof(bauds[0]);++b) {
            if(!mat_baud_allowed(clocks[c],bauds[b]))continue;
            for(de=0;de<=1;++de)for(led=0;led<=1;++led) {
                mat_config_defaults(&config);config.supply_mv=5000u;
                if(!mat_config_set_mcu(&config,names[m],&error))goto failed;
                if(clocks[c]==20000000u&&!strcmp(names[m],"atmega328pb")) {
                    strcpy(config.clock_type,"external_clock");strcpy(config.clock_startup,"6ck_65ms");config.crystal_full_swing=0;
                }
                if(!mat_config_set_clock(&config,clocks[c],&error)||
                   !mat_config_set_de_enabled(&config,de,&error))goto failed;
                config.rs485_baud=bauds[b];config.led_enabled=led;
                config.de=(mat_pin){'D',2};config.led=(mat_pin){'D',5};
                if(!mat_generate_image(&config,0x123456u,&image,&error))goto failed;
                snprintf(path,sizeof(path),"%s/%s_%u_%u_%d_%d.bin",argv[1],names[m],clocks[c],bauds[b],de,led);
                file=fopen(path,"wb");if(!file){fprintf(stderr,"Cannot open %s\n",path);return 1;}
                if(fwrite(image.flash,1,image.flash_bytes,file)!=image.flash_bytes){fclose(file);return 1;}
                if(fclose(file))return 1;
                ++count;
            }
        }
    }
    printf("Generated %u offline MCU/clock/baud/DE/LED profiles\n",count);return 0;
failed:
    fprintf(stderr,"%s %u %u: %s\n",names[m],clocks[c],bauds[b],error.message);return 1;
}
