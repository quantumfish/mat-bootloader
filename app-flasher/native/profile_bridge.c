/* GPL-3.0: exact boot verification through the matching BootTool generator. */
#include "mat_boottool.h"
#include <stdio.h>
#include <string.h>

static unsigned word(const unsigned char *bytes,unsigned offset)
{
    return bytes[offset]|((unsigned)bytes[offset+1u]<<8);
}

static unsigned pin_port(mat_pin pin)
{
    switch(pin.port) {
    case 'A':return 0x1bu;
    case 'B':return 0x18u;
    case 'C':return 0x15u;
    case 'D':return 0x12u;
    default:return 0xffu;
    }
}

/* Operand decoding only narrows candidates. Full regeneration and comparison
 * below is authoritative; no arbitrary code or merely matching metadata passes. */
static int decode_pin(unsigned instruction,int ddr,const char *mcu,mat_pin *pin)
{
    unsigned port;
    if((instruction&0xfd00u)!=0x9800u)return 0;
    port=((instruction>>3)&31u)+(ddr?1u:0u);
    pin->bit=instruction&7u;
    switch(port) {
    case 0x1b:pin->port='A';break;
    case 0x18:pin->port='B';break;
    case 0x15:pin->port='C';break;
    case 0x12:pin->port='D';break;
    default:return 0;
    }
    return mat_pin_allowed(mcu,*pin);
}

__declspec(dllexport) int inspect_flash_mcu(const char *mcu,const unsigned char *flash,unsigned length,
    unsigned baud,unsigned selected_id,char *out,unsigned capacity)
{
    mat_config config;mat_error error;mat_image image;uint32_t id;
    const mat_mcu_profile *target=mat_find_mcu_profile(mcu);
    const unsigned char *boot;
    unsigned enabled,on,off,ddr;
    if(!out||!capacity)return 0;
    if(!target||!flash||length!=target->flash_bytes||capacity<512u) {
        snprintf(out,capacity,"Complete Flash and a supported MCU profile are required.");return 0;
    }
    mat_config_defaults(&config);
    if(!mat_config_set_mcu(&config,mcu,&error)) {
        snprintf(out,capacity,"%s",error.message);return 0;
    }
    config.rs485_baud=baud;boot=flash+target->boot_start;
    if((word(boot,2u)&0xff00u)!=0x9a00u||!decode_pin(word(boot,2u),1,mcu,&config.de))goto mismatch;
    for(enabled=0;enabled<=1;++enabled) {
        config.led_enabled=(int)enabled;config.led=(mat_pin){'D',3};config.led_active_level=1;
        if(enabled) {
            off=word(boot,38u);on=word(boot,110u);ddr=word(boot,112u);
            if(!decode_pin(off,0,mcu,&config.led))continue;
            config.led_active_level=(off&0x0200u)?0u:1u;
            if(on!=(off^0x0200u)||ddr!=(0x9a00u|((pin_port(config.led)-1u)<<3)|config.led.bit))continue;
        }
        if(!mat_read_image_id(&config,flash,length,&id,&error)||id!=selected_id)continue;
        if(!mat_generate_image(&config,id,&image,&error))continue;
        if(memcmp(boot,image.flash+target->boot_start,MAT_BOOT_BYTES))continue;
        snprintf(out,capacity,
            "{\"profile\":\"%s\",\"mcu\":\"%s\",\"id\":\"%06X\",\"baud\":%u,"
            "\"flash_bytes\":%u,\"boot_start\":%u,\"page_bytes\":%u,\"info_address\":%u,"
            "\"de\":\"P%c%u\",\"led_enabled\":%s,\"led\":\"P%c%u\",\"led_active_level\":%u}",
            config.bootloader_version,!strcmp(mcu,"atmega8l")?"ATmega8L":"ATmega16",id,baud,
            target->flash_bytes,target->boot_start,target->page_bytes,target->info_address,
            config.de.port,config.de.bit,enabled?"true":"false",config.led.port,config.led.bit,config.led_active_level);
        return 1;
    }
mismatch:
    snprintf(out,capacity,"Exact boot profile/MCU/ID/CRC/baud did not match. No writes permitted.");return 0;
}

/* Retain the legacy native API for external ATmega8L integrations. */
__declspec(dllexport) int inspect_flash(const unsigned char *flash,unsigned length,unsigned baud,
    unsigned selected_id,char *out,unsigned capacity)
{
    return inspect_flash_mcu("atmega8l",flash,length,baud,selected_id,out,capacity);
}
