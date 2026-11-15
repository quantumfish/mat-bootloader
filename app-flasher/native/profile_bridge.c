/* GPL-3.0: exact boot verification through the matching BootTool generator. */
#include "mat_boottool.h"
#include <stdio.h>
#include <string.h>

static unsigned word(const unsigned char *bytes,unsigned offset)
{
    return bytes[offset]|((unsigned)bytes[offset+1u]<<8);
}

static const char *family_label(const char *mcu)
{
    if(!strncmp(mcu,"atmega328",9u))return "ATmega328";
    if(!strncmp(mcu,"atmega168",9u))return "ATmega168";
    if(!strncmp(mcu,"atmega88",8u))return "ATmega88";
    if(!strncmp(mcu,"atmega16",8u))return "ATmega16";
    return "ATmega8L";
}

/* Operand decoding only narrows candidates. Full regeneration and comparison
 * below is authoritative; no arbitrary code or merely matching metadata passes. */
static int decode_pin(unsigned instruction,int ddr,const char *mcu,
                      const mat_boot_layout *layout,mat_pin *pin)
{
    unsigned port,index;
    if((instruction&0xfd00u)!=0x9800u)return 0;
    port=(instruction>>3)&31u;
    pin->bit=instruction&7u;
    for(index=0;index<4u;++index) {
        if(port==(ddr?layout->gpio_ddr_io[index]:layout->gpio_port_io[index])) {
            pin->port=(char)('A'+index);
            return mat_pin_allowed(mcu,*pin);
        }
    }
    return 0;
}

__declspec(dllexport) int inspect_flash_mcu(const char *mcu,const unsigned char *flash,unsigned length,
    unsigned baud,unsigned selected_id,char *out,unsigned capacity)
{
    mat_config config;mat_error error;mat_image image;mat_boot_layout layout;uint32_t id;
    const mat_mcu_profile *target=mat_find_mcu_profile(mcu);
    const unsigned char *boot;
    unsigned enabled,on,off,ddr;int de_enabled,revision;char de_json[16];
    if(!out||!capacity)return 0;
    if(!target||!flash||length!=target->flash_bytes||capacity<512u) {
        snprintf(out,capacity,"Complete Flash and a supported MCU profile are required.");return 0;
    }
    mat_config_defaults(&config);
    if(!mat_config_set_mcu(&config,mcu,&error)) {
        snprintf(out,capacity,"%s",error.message);return 0;
    }
    config.rs485_baud=baud;boot=flash+target->boot_start;
    /* Current profiles take precedence where old/current code is identical.
     * The legacy revision is independently regenerated, never accepted by an
     * opcode prefix or a partial comparison of the sparse boot section. */
    for(revision=MAT_BOOT_REVISION_CURRENT;revision<=MAT_BOOT_REVISION_LEGACY_MODERN;++revision)
    for(de_enabled=1;de_enabled>=0;--de_enabled)for(enabled=0;enabled<=1;++enabled) {
        if(!mat_config_set_de_enabled(&config,de_enabled,&error))continue;
        if(!mat_config_set_boot_revision(&config,revision,&error))continue;
        if(!mat_get_boot_layout_revision(mcu,(int)enabled,de_enabled,revision,&layout,&error))continue;
        if(layout.boot_bytes!=target->boot_bytes)continue;
        if(de_enabled && (layout.de_offset+2u>layout.boot_bytes||
           (word(boot,layout.de_offset)&0xff00u)!=0x9a00u||
           !decode_pin(word(boot,layout.de_offset),0,mcu,&layout,&config.de)))continue;
        config.led_enabled=(int)enabled;config.led=(mat_pin){'D',3};config.led_active_level=1;
        if(enabled) {
            if(layout.led_off_offset+2u>layout.boot_bytes||layout.led_on_offset+2u>layout.boot_bytes||
               layout.led_ddr_offset+2u>layout.boot_bytes)continue;
            off=word(boot,layout.led_off_offset);on=word(boot,layout.led_on_offset);ddr=word(boot,layout.led_ddr_offset);
            if(!decode_pin(off,0,mcu,&layout,&config.led))continue;
            config.led_active_level=(off&0x0200u)?0u:1u;
            if(on!=(off^0x0200u)||ddr!=(0x9a00u|(layout.gpio_ddr_io[config.led.port-'A']<<3)|config.led.bit))continue;
        }
        if(!mat_read_image_id(&config,flash,length,&id,&error)||id!=selected_id)continue;
        if(!mat_generate_image(&config,id,&image,&error))continue;
        if(memcmp(boot,image.flash+target->boot_start,target->boot_bytes))continue;
        if(de_enabled)snprintf(de_json,sizeof(de_json),"\"P%c%u\"",config.de.port,config.de.bit);
        else strcpy(de_json,"null");
        snprintf(out,capacity,
            "{\"profile\":\"%s\",\"mcu\":\"%s\",\"id\":\"%06X\",\"baud\":%u,"
            "\"flash_bytes\":%u,\"boot_start\":%u,\"boot_bytes\":%u,\"code_bytes\":%u,\"page_bytes\":%u,\"info_address\":%u,"
            "\"boot_layout\":\"%s\","
            "\"de_enabled\":%s,\"de\":%s,\"led_enabled\":%s,\"led\":\"P%c%u\",\"led_active_level\":%u}",
            config.bootloader_version,family_label(mcu),id,baud,
            target->flash_bytes,target->boot_start,target->boot_bytes,image.code_bytes,target->page_bytes,target->info_address,
            target->flash_bytes==32768u&&revision==MAT_BOOT_REVISION_LEGACY_MODERN?"sparse":"contiguous",
            de_enabled?"true":"false",de_json,enabled?"true":"false",config.led.port,config.led.bit,config.led_active_level);
        return 1;
    }
    snprintf(out,capacity,"Exact boot profile/MCU/ID/CRC/baud did not match. No writes permitted.");return 0;
}

/* Retain the legacy native API for external ATmega8L integrations. */
__declspec(dllexport) int inspect_flash(const unsigned char *flash,unsigned length,unsigned baud,
    unsigned selected_id,char *out,unsigned capacity)
{
    return inspect_flash_mcu("atmega8l",flash,length,baud,selected_id,out,capacity);
}
