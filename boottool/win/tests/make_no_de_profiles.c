/* Offline fixture producer for the Windows EXE's JSON/HEX boundary tests. */
#include "mat_boottool.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
int main(int argc,char **argv){
    const char *names[]={"atmega8l","atmega8","atmega16","atmega16l","atmega16a","atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};
    mat_config c;mat_error error;unsigned n,led;char json[8192],path[2048];FILE *f;
    assert(argc==2);
    for(n=0;n<sizeof(names)/sizeof(*names);++n)for(led=0;led<2;++led){
        mat_config_defaults(&c);assert(mat_config_set_mcu(&c,names[n],&error));
        assert(mat_config_set_de_enabled(&c,0,&error));c.led_enabled=(int)led;c.led.port='D';c.led.bit=3;c.led_active_level=1;
        assert(mat_config_format(&c,json,sizeof(json),&error));
        assert(snprintf(path,sizeof(path),"%s/%s-led%u.json",argv[1],names[n],led)>0);
        f=fopen(path,"wb");assert(f&&fwrite(json,1,strlen(json),f)==strlen(json)&&!fclose(f));
    }
    puts("PASS emitted22 no-DE profiles using the public profile setter; no hardware.");return 0;
}
