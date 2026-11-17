/* Offline checks for the narrow Nano 16 MHz / 250000 baud host profile.
 * The existing UBRR=3 executable bytes and pinned AVR sources stay unchanged. */
#include "mat_boottool.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d %s: %s\n",__FILE__,__LINE__,#x,error.message);exit(1); } } while(0)

static mat_error error;

static void derive(mat_config *config)
{
    uint8_t low,high,extended;
    CHECK(mat_derive_fuses(config,&low,&high,&error));
    CHECK(mat_derive_efuse(config,&extended,&error));
    config->lfuse=low;config->hfuse=high;config->efuse=extended;
}

static mat_config nano(const char *mcu,int de_enabled,int led_enabled)
{
    mat_config config;
    mat_config_defaults(&config);
    CHECK(mat_config_set_mcu(&config,mcu,&error));
    CHECK(mat_config_set_de_enabled(&config,de_enabled,&error));
    config.cpu_hz=16000000u;config.rs485_baud=250000u;
    config.supply_mv=5000u;config.bod_mv=4300u;config.crystal_full_swing=0;
    config.led=(mat_pin){'D',5};config.led_enabled=led_enabled;config.led_active_level=1;
    derive(&config);
    CHECK(mat_validate_config(&config,1,&error));
    return config;
}

int main(void)
{
    const char *mcu[]={"atmega328","atmega328p","atmega328pb"};
    const char *unsupported[]={"atmega8l","atmega16l"};
    const unsigned original_rates[]={9600,19200,38400,57600,115200,230400,460800};
    mat_config config,reference,parsed,bad;
    mat_image image,original;
    unsigned i,de,led,count=0;
    uint8_t low,high;
    char json[MAT_MAX_JSON_BYTES];
    FILE *file;
    size_t size;

    CHECK(16000000u/(16u*250000u)-1u==3u);
    CHECK(7372800u/(16u*115200u)-1u==3u);
    for(i=0;i<sizeof(mcu)/sizeof(*mcu);++i)for(de=0;de<2;++de)for(led=0;led<2;++led) {
        config=nano(mcu[i],(int)de,(int)led);
        CHECK(config.lfuse==0xff && config.hfuse==0xde && config.efuse==(i==2?0xf4u:0xfcu) && config.lock==0xef);
        CHECK(mat_generate_image(&config,0x123456,&image,&error));
        reference=config;reference.cpu_hz=7372800u;reference.rs485_baud=115200u;
        derive(&reference);
        CHECK(mat_generate_image(&reference,0x123456,&original,&error));
        CHECK(image.flash_bytes==32768u && image.boot_start==0x7e00u && image.boot_bytes==512u);
        CHECK(image.code_bytes==(de?(led?256u:250u):(led?250u:244u)));
        CHECK(image.code_bytes==original.code_bytes);
        CHECK(!memcmp(image.flash,original.flash,sizeof(image.flash)));
        CHECK(!memcmp(image.eeprom,original.eeprom,sizeof(image.eeprom)));
        for(unsigned at=0x7e00u+image.code_bytes;at<32768u;++at)CHECK(image.flash[at]==0xffu);
        CHECK(mat_config_format(&config,json,sizeof(json),&error));
        CHECK(mat_config_parse(json,strlen(json),&parsed,&error));
        CHECK(parsed.cpu_hz==16000000u && parsed.rs485_baud==250000u && parsed.de_enabled==(int)de);
        CHECK(mat_validate_config(&parsed,1,&error));
        if(i==2) {
            reference=config;CHECK(mat_config_set_mcu(&reference,"atmega328p",&error));
            CHECK(mat_generate_image(&reference,0x123456,&original,&error));
            CHECK(!memcmp(image.flash,original.flash,sizeof(image.flash)));
            CHECK(!memcmp(image.eeprom,original.eeprom,sizeof(image.eeprom)));
        }
        ++count;
    }

    config=nano("atmega328p",0,1);
    for(i=0;i<sizeof(original_rates)/sizeof(original_rates[0]);++i) {
        bad=config;bad.rs485_baud=original_rates[i];
        CHECK(mat_validate_config(&bad,0,&error)==(original_rates[i]<=38400u));
        CHECK(mat_generate_image(&bad,0x123456,&image,&error)==(original_rates[i]<=38400u));
    }
    bad=config;bad.cpu_hz=7372800u;CHECK(!mat_validate_config(&bad,0,&error));
    bad=config;bad.cpu_hz=8000000u;derive(&bad);CHECK(mat_validate_config(&bad,0,&error));
    bad=config;bad.rs485_baud=500000u;CHECK(!mat_validate_config(&bad,0,&error));
    bad=config;bad.supply_mv=4499u;CHECK(!mat_derive_fuses(&bad,&low,&high,&error));
    bad=config;bad.supply_mv=3300u;CHECK(!mat_validate_config(&bad,0,&error));
    bad=config;bad.supply_mv=5501u;CHECK(!mat_validate_config(&bad,0,&error));
    bad=config;bad.supply_mv=4500u;bad.bod_mv=0;derive(&bad);CHECK(mat_validate_config(&bad,0,&error));
    bad=config;bad.supply_mv=4500u;CHECK(!mat_derive_fuses(&bad,&low,&high,&error)); /* BOD4.3 margin */
    for(i=0;i<sizeof(unsupported)/sizeof(unsupported[0]);++i) {
        mat_config_defaults(&bad);CHECK(mat_config_set_mcu(&bad,unsupported[i],&error));
        bad.cpu_hz=16000000u;bad.rs485_baud=250000u;bad.supply_mv=5000u;
        CHECK(!mat_derive_fuses(&bad,&low,&high,&error));
        CHECK(!mat_validate_config(&bad,0,&error));
        bad=config;CHECK(mat_config_set_mcu(&bad,unsupported[i],&error));
        CHECK(bad.cpu_hz==7372800u && bad.rs485_baud==115200u);
        CHECK(bad.supply_mv==5000u && !bad.crystal_full_swing && !bad.de_enabled);
        CHECK(bad.led_enabled && bad.led.port=='D' && bad.led.bit==5 && bad.led_active_level==1);
        CHECK(mat_validate_config(&bad,0,&error));
    }
    bad=config;CHECK(mat_config_set_mcu(&bad,"atmega328",&error));
    CHECK(bad.cpu_hz==16000000u && bad.rs485_baud==250000u && mat_validate_config(&bad,0,&error));
    CHECK(mat_config_set_mcu(&bad,"atmega328p",&error));
    CHECK(bad.cpu_hz==16000000u && bad.rs485_baud==250000u && mat_validate_config(&bad,0,&error));
    reference=config;CHECK(!mat_config_set_mcu(&reference,"unsupported",&error));
    CHECK(!memcmp(&reference,&config,sizeof(config))); /* failed selection is atomic */
    bad=config;CHECK(!mat_config_set_boot_revision(&bad,1,&error));
    CHECK(!memcmp(&bad,&config,sizeof(config)));
    bad.cpu_hz=7372800u;bad.rs485_baud=115200u;derive(&bad);CHECK(mat_validate_config(&bad,0,&error));

    /* PB has distinct ISP identity, no full-swing oscillator, active-high CFD,
     * and only the current pinned binary revision. */
    config=nano("atmega328pb",0,1);
    CHECK(mat_find_mcu_profile(config.mcu)->efuse_mask==15u);
    CHECK(!memcmp(mat_find_mcu_profile(config.mcu)->signature,(uint8_t[]){0x1e,0x95,0x16},3));
    CHECK(!strcmp(mat_find_mcu_profile(config.mcu)->avrdude_part,"m328pb"));
    bad=config;bad.crystal_full_swing=1;CHECK(!mat_derive_fuses(&bad,&low,&high,&error));
    bad=config;bad.efuse=0xfc;CHECK(!mat_validate_config(&bad,0,&error));
    bad=config;bad.bod_mv=0;derive(&bad);CHECK(bad.efuse==0xf7 && mat_validate_config(&bad,0,&error));
    bad=config;bad.bod_mv=2700;derive(&bad);CHECK(bad.efuse==0xf5 && mat_validate_config(&bad,0,&error));
    bad=config;CHECK(!mat_config_set_boot_revision(&bad,1,&error));
    CHECK(!memcmp(&bad,&config,sizeof(config)));
    reference=nano("atmega328p",0,1);
    strcpy(reference.bootloader_version,"mat-guard24-discovery01-id24-256-r4-modern-node");
    strcpy(reference.template_source_sha256,"eb2ca6a566c779d7c752c2ebf8cf30a0c9c5a879efec7268de7c71abe2d1d299");
    bad=config;strcpy(bad.bootloader_version,reference.bootloader_version);strcpy(bad.template_source_sha256,reference.template_source_sha256);
    bad.cpu_hz=7372800;bad.rs485_baud=115200;CHECK(!mat_validate_config(&bad,0,&error));
    for(i=0;i<sizeof(unsupported)/sizeof(*unsupported);++i) {
        bad=config;CHECK(mat_config_set_mcu(&bad,unsupported[i],&error));
        CHECK(bad.cpu_hz==7372800u && bad.rs485_baud==115200u && mat_validate_config(&bad,0,&error));
    }
    mat_config_defaults(&bad);CHECK(bad.crystal_full_swing);CHECK(mat_config_set_mcu(&bad,"atmega328pb",&error));
    CHECK(!bad.crystal_full_swing && bad.lfuse==0xfd && bad.efuse==0xf5 && mat_validate_config(&bad,0,&error));

    file=fopen("examples/nano-atmega328p-16mhz-auto485-pd5.json","rb");CHECK(file!=NULL);
    size=fread(json,1,sizeof(json),file);CHECK(!ferror(file) && size<sizeof(json));fclose(file);
    CHECK(mat_config_parse(json,size,&parsed,&error));CHECK(mat_validate_config(&parsed,1,&error));
    CHECK(!strcmp(parsed.profile_name,"nano-atmega328p-16mhz-auto485-pd5.json"));
    CHECK(!strcmp(parsed.mcu,"atmega328p") && parsed.cpu_hz==16000000u && parsed.rs485_baud==250000u);
    CHECK(parsed.supply_mv==5000u && parsed.bod_mv==4300u && !parsed.crystal_full_swing);
    CHECK(!parsed.de_enabled && parsed.led_enabled && parsed.led.port=='D' && parsed.led.bit==5 && parsed.led_active_level==1);
    CHECK(parsed.lfuse==0xff && parsed.hfuse==0xde && parsed.efuse==0xfc && parsed.lock==0xef);
    CHECK(mat_generate_image(&parsed,0x123456,&image,&error));
    CHECK(mat_generate_image(&config,0x123456,&original,&error));
    CHECK(!memcmp(image.flash,original.flash,sizeof(image.flash)));
    file=fopen("examples/nano-atmega328pb-16mhz-auto485-pd5.json","rb");CHECK(file!=NULL);
    size=fread(json,1,sizeof(json),file);CHECK(!ferror(file) && size<sizeof(json));fclose(file);
    CHECK(mat_config_parse(json,size,&parsed,&error) && mat_validate_config(&parsed,1,&error));
    CHECK(!strcmp(parsed.mcu,"atmega328pb") && parsed.efuse==0xf4 && !parsed.crystal_full_swing);
    CHECK(mat_generate_image(&parsed,0x123456,&image,&error));
    CHECK(!memcmp(image.flash,original.flash,sizeof(image.flash)));
    printf("PASS Nano clock: %u byte-identical 328/P/PB DE/LED variants, exact JSON/fuses/CFD, PB exact signature/current-only, invalid clock/baud/MCU/voltage/legacy rejection; no hardware access.\n",count);
    return 0;
}
