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
    if(!strcmp(mcu,"atmega328pb"))return "ATmega328PB";
    if(!strcmp(mcu,"atmega328p"))return "ATmega328P";
    if(!strcmp(mcu,"atmega168p"))return "ATmega168P";
    if(!strcmp(mcu,"atmega88p"))return "ATmega88P";
    if(!strcmp(mcu,"atmega16l"))return "ATmega16L";
    if(!strcmp(mcu,"atmega16a"))return "ATmega16A";
    if(!strncmp(mcu,"atmega328",9u))return "ATmega328";
    if(!strncmp(mcu,"atmega168",9u))return "ATmega168";
    if(!strncmp(mcu,"atmega88",8u))return "ATmega88";
    if(!strncmp(mcu,"atmega16",8u))return "ATmega16";
    if(!strcmp(mcu,"atmega8"))return "ATmega8";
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

__declspec(dllexport) int inspect_boot_profile(const char *mcu,const unsigned char *boot,unsigned length,
    unsigned baud,unsigned cpu_hz,unsigned selected_id,char *out,unsigned capacity)
{
    mat_config config;mat_error error;mat_image image;mat_boot_layout layout;uint32_t id;
    const mat_mcu_profile *target=mat_find_mcu_profile(mcu);
    unsigned enabled,on,off,ddr;int de_enabled,written;char de_json[16];
    uint8_t low,high,extended;
    if(!out||!capacity)return 0;
    if(!target||!boot||length!=target->boot_bytes||capacity<512u) {
        snprintf(out,capacity,"Complete boot section and a supported MCU profile are required.");return 0;
    }
    mat_config_defaults(&config);
    if(!mat_config_set_mcu(&config,mcu,&error)) {
        snprintf(out,capacity,"%s",error.message);return 0;
    }
    /* Frequency is explicitly selected, never measured or inferred from UART.
     * The same UBRR operand can belong to different clock/baud pairs. Supply
     * and fuse values below only permit local image regeneration; UART does
     * not read them and no ISP configuration is changed by this inspector. */
    config.supply_mv=5000u;
    if(cpu_hz==20000000u&&!strcmp(mcu,"atmega328pb")) {
        strcpy(config.clock_type,"external_clock");
        strcpy(config.clock_startup,"6ck_65ms");
        config.crystal_full_swing=0;
    }
    if(!mat_config_set_clock(&config,cpu_hz,&error)) {
        snprintf(out,capacity,"%s",error.message);return 0;
    }
    config.rs485_baud=baud;id=selected_id;
    if(!mat_baud_allowed(cpu_hz,baud)) {
        snprintf(out,capacity,"Selected clock/baud exceeds the 2 percent normal-UART divider error limit.");return 0;
    }
    if(!mat_derive_fuses(&config,&low,&high,&error)||!mat_derive_efuse(&config,&extended,&error)) {
        snprintf(out,capacity,"%s",error.message);return 0;
    }
    config.lfuse=low;config.hfuse=high;config.efuse=extended;
    /* Accept only exact current generated images. No historical revision,
     * metadata-bearing m8 table or sparse 328 layout is a fallback. */
    for(de_enabled=1;de_enabled>=0;--de_enabled)for(enabled=0;enabled<=1;++enabled) {
        if(!mat_config_set_de_enabled(&config,de_enabled,&error))continue;
        if(!mat_get_boot_layout_ex(mcu,(int)enabled,de_enabled,&layout,&error))continue;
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
        /* Regeneration includes the selected ID and its CRC; comparing every
         * boot byte below proves both without reading application memory. */
        if(!mat_generate_image(&config,id,&image,&error))continue;
        if(memcmp(boot,image.flash+target->boot_start,target->boot_bytes))continue;
        if(de_enabled)snprintf(de_json,sizeof(de_json),"\"P%c%u\"",config.de.port,config.de.bit);
        else strcpy(de_json,"null");
        written=snprintf(out,capacity,
            "{\"profile\":\"%s\",\"mcu\":\"%s\",\"id\":\"%06X\",\"baud\":%u,\"cpu_hz\":%u,"
            "\"selected_mcu\":\"%s\",\"silicon_identified\":false,\"clock_measured\":false,"
            "\"flash_bytes\":%u,\"boot_start\":%u,\"boot_bytes\":%u,\"code_bytes\":%u,\"page_bytes\":%u,\"info_address\":%u,"
            "\"boot_layout\":\"%s\","
            "\"power_entry_supported\":true,\"entry_zero_baud\":600,"
            "\"watchdog_on_in_boot\":true,\"watchdog_on_at_application\":false,"
            "\"watchdog_fuse_checked\":false,\"wdton_must_be_unprogrammed\":%s,"
            "\"de_enabled\":%s,\"de\":%s,\"led_enabled\":%s,\"led\":\"P%c%u\",\"led_active_level\":%u}",
            config.bootloader_version,family_label(mcu),id,baud,config.cpu_hz,mcu,
            target->flash_bytes,target->boot_start,target->boot_bytes,image.code_bytes,target->page_bytes,target->info_address,
            "contiguous",
            target->watchdog_fuse?"true":"false",
            de_enabled?"true":"false",de_json,enabled?"true":"false",config.led.port,config.led.bit,config.led_active_level);
        if(written<0||(unsigned)written>=capacity) {
            snprintf(out,capacity,"Profile output buffer is too small.");return 0;
        }
        return 1;
    }
    snprintf(out,capacity,"Exact boot profile/MCU/ID/CRC/clock/baud did not match. No writes permitted.");return 0;
}

__declspec(dllexport) int inspect_flash_profile(const char *mcu,const unsigned char *flash,unsigned length,
    unsigned baud,unsigned cpu_hz,unsigned selected_id,char *out,unsigned capacity)
{
    const mat_mcu_profile *target=mat_find_mcu_profile(mcu);
    if(!out||!capacity)return 0;
    if(!target||!flash||length!=target->flash_bytes) {
        snprintf(out,capacity,"Complete Flash and a supported MCU profile are required.");return 0;
    }
    return inspect_boot_profile(mcu,flash+target->boot_start,target->boot_bytes,
                                baud,cpu_hz,selected_id,out,capacity);
}

/* Preserve existing native callers' explicitly documented default profiles. */
__declspec(dllexport) int inspect_flash_mcu(const char *mcu,const unsigned char *flash,unsigned length,
    unsigned baud,unsigned selected_id,char *out,unsigned capacity)
{
    return inspect_flash_profile(mcu,flash,length,baud,baud==250000u?16000000u:7372800u,selected_id,out,capacity);
}

__declspec(dllexport) int profile_clock_allowed(const char *mcu,unsigned hz)
{
    return mat_clock_allowed(mcu,hz);
}

__declspec(dllexport) int profile_baud_allowed(unsigned hz,unsigned baud)
{
    return mat_baud_allowed(hz,baud);
}

/* Convenience native API using the default ATmega8L MCU. */
__declspec(dllexport) int inspect_flash(const unsigned char *flash,unsigned length,unsigned baud,
    unsigned selected_id,char *out,unsigned capacity)
{
    return inspect_flash_mcu("atmega8l",flash,length,baud,selected_id,out,capacity);
}
