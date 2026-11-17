/* Offline reference CLI for native verification. It cannot open an ISP device.
 * The Windows entry point is win/entry.c (see Windows build script). */
#define _POSIX_C_SOURCE 200809L
#include "mat_boottool.h"
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static void usage(void) {
    puts("MAT BootTool " MAT_TOOL_VERSION " - offline reference CLI (NO hardware access)\n"
         "  default-config --out FILE [--mcu atmega8|atmega8l|atmega16[l/a]|atmega88[p]|atmega168[p]|atmega328[p/pb]]\n"
         "  validate --config FILE\n"
         "  plan --config FILE\n"
         "  generate-test --config FILE --id HEX --out NEW_DIRECTORY\n"
         "  id-at --unix-ms INTEGER [--last-slot INTEGER]\n"
         "Test images are not personalized production images; their IDs are NOT reserved.\n"
         "Production personalization/ISP is implemented by the Windows entry point.");
}
static int load_config(const char *path,mat_config *c,mat_error *e) {
    char bytes[MAT_MAX_JSON_BYTES+1];size_t n;FILE *f=fopen(path,"rb");
    if(!f){snprintf(e->message,sizeof(e->message),"Cannot open configuration: %s",strerror(errno));return 0;}
    n=fread(bytes,1,sizeof(bytes),f);
    if(ferror(f)){fclose(f);snprintf(e->message,sizeof(e->message),"Cannot read configuration");return 0;}
    if(fclose(f)){snprintf(e->message,sizeof(e->message),"Cannot close configuration");return 0;}
    if(!mat_config_parse(bytes,n,c,e) || !mat_config_upgrade_known_boot_metadata(c,NULL,e))return 0;
    return 1;
}
static int write_new(const char *path,const void *data,size_t length) {
    FILE *f=fopen(path,"wbx");int good;
    if(!f){fprintf(stderr,"Cannot create new file %s: %s\n",path,strerror(errno));return 0;}
    good=fwrite(data,1,length,f)==length;
    if(fflush(f))good=0;
    if(fclose(f))good=0;
    if(!good)fprintf(stderr,"Incomplete write: %s\n",path);
    return good;
}
static int child(const char *directory,const char *name,const void *data,size_t length) {
    char path[4096];int n=snprintf(path,sizeof(path),"%s/%s",directory,name);
    if(n<0 || (size_t)n>=sizeof(path)){fputs("Output path too long\n",stderr);return 0;}
    return write_new(path,data,length);
}
static int number(const char *text,unsigned base,uint64_t *result) {
    char *end;unsigned long long v;
    if(!text || !*text || *text=='-' || *text=='+' || *text==' ' || *text=='\t')return 0;
    errno=0;v=strtoull(text,&end,(int)base);
    if(errno || *end)return 0;
    *result=(uint64_t)v;return 1;
}
static void plan(const mat_config *c) {
    const mat_mcu_profile *profile=mat_find_mcu_profile(c->mcu);
    printf("BootTool: %s\nProfile: %s\nMCU: %s\nBoot version: %s\nTemplate source SHA256: %s\n",
           MAT_TOOL_VERSION,c->profile_name,c->mcu,c->bootloader_version,c->template_source_sha256);
    printf("Clock: %s, %u Hz, %s, full_swing=%d\nSupply: %u mV, BOD: %u mV\n",
           c->clock_type,(unsigned)c->cpu_hz,c->clock_startup,c->crystal_full_swing,c->supply_mv,c->bod_mv);
    printf("UART: %u baud, EEPROM[0]=%u\n",c->rs485_baud,c->bus_address);
    if(c->de_enabled)printf("DE=/RE: P%c%u\n",c->de.port,c->de.bit);else puts("DE=/RE: unused");
    printf("LED: %s P%c%u active=%u\n",c->led_enabled?"enabled":"disabled",c->led.port,c->led.bit,c->led_active_level);
    printf("Fuses: LF=%02X HF=%02X LOCK=%02X (read protection OFF)\n",c->lfuse,c->hfuse,c->lock);
    if(profile->has_efuse) printf("Extended fuse: EF=%02X (implemented mask %02X)\n",c->efuse,profile->efuse_mask);
    printf("Flash: %u bytes; factory %u-byte jump at 0000; boot at %04X..%04X, page %u; INFO %04X\n",
           profile->flash_bytes,profile->flash_bytes==8192u?2u:4u,profile->boot_start,profile->flash_bytes-1u,profile->page_bytes,profile->info_address);
    printf("EEPROM: %u bytes; address at 000; remaining bytes FF, regardless of EESAVE\n",profile->eeprom_bytes);
    puts("Watchdog: enabled in boot; disabled before application; application may enable its own WDT.");
    puts(
         "Identity: floor((UTC-2026-11-01T00:00:00Z)/20s) modulo 2^24\n"
         "Reserved 000000/FFFFFF and already-reserved full slots wait; no future IDs\n"
         "Program order: preflight, durable ID reservation, erase, write, full readback, locks last");
    printf("Programmer: %s, port %s, serial_baud %u, ISP SCK %u Hz\n",
           c->programmer,c->programmer_port,c->programmer_baud,c->isp_sck_hz);
    puts("OFFLINE PLAN ONLY: no device opened and no ID reserved.");
}

int main(int argc,char **argv) {
    const char *config_path=NULL,*out=NULL,*id_string=NULL,*now_string=NULL,*last_string=NULL;
    const char *command,*mcu_name=NULL;mat_config c;mat_error error={{0}};int i;
    if(argc<2 || !strcmp(argv[1],"--help") || !strcmp(argv[1],"help")){usage();return 0;}
    command=argv[1];
    for(i=2;i<argc;++i){
        const char **destination=NULL;
        if(!strcmp(argv[i],"--mcu"))destination=&mcu_name;
        else if(!strcmp(argv[i],"--config"))destination=&config_path;
        else if(!strcmp(argv[i],"--out"))destination=&out;
        else if(!strcmp(argv[i],"--id"))destination=&id_string;
        else if(!strcmp(argv[i],"--unix-ms"))destination=&now_string;
        else if(!strcmp(argv[i],"--last-slot"))destination=&last_string;
        else{fprintf(stderr,"Unknown option: %s\n",argv[i]);return 2;}
        if(*destination || ++i==argc){fputs("Duplicate option or missing option value\n",stderr);return 2;}
        *destination=argv[i];
    }
    if(!strcmp(command,"default-config")){
        char json[MAT_MAX_JSON_BYTES];
        if(!out || config_path || id_string || now_string || last_string){usage();return 2;}
        mat_config_defaults(&c);
        if(mcu_name && !mat_config_set_mcu(&c,mcu_name,&error))goto failed;
        if(!mat_config_format(&c,json,sizeof(json),&error))goto failed;
        if(!write_new(out,json,strlen(json)))return 3;
        puts("Example configuration created; board_confirmed is false. Check actual hardware.");return 0;
    }
    if(mcu_name){fputs("--mcu is only valid with default-config\n",stderr);return 2;}
    if(!strcmp(command,"id-at")){
        uint64_t now,last=0;mat_identity identity;int result;
        if(!now_string || out || config_path || id_string || !number(now_string,10,&now) || (last_string && !number(last_string,10,&last))){usage();return 2;}
        result=mat_identity_next(now,last_string!=NULL,last,&identity,&error);
        if(result<0)goto failed;
        if(!result)printf("WAIT until Unix milliseconds %" PRIu64 " (recompute from actual UTC; not reserved)\n",identity.wait_until_unix_ms);
        else printf("slot=%" PRIu64 " cycle=%" PRIu64 " id=%06X (calculation only; not reserved)\n",identity.slot,identity.cycle,(unsigned)identity.device_id);
        return result?0:4;
    }
    if(strcmp(command,"validate") && strcmp(command,"plan") && strcmp(command,"generate-test")){
        fputs("Unknown/offline-unavailable command. Hardware programming requires the Windows executable.\n",stderr);return 2;
    }
    if(!config_path || now_string || last_string || (strcmp(command,"generate-test") && (out || id_string))){usage();return 2;}
    if(!load_config(config_path,&c,&error) || !mat_validate_config(&c,0,&error))goto failed;
    if(!strcmp(command,"validate")){
        puts("Configuration structurally and semantically valid.");
        if(!mat_validate_config(&c,1,&error))printf("Not ready for production programming: %s\n",error.message);
        return 0;
    }
    if(!strcmp(command,"plan")){plan(&c);return 0;}
    {
        mat_image image;uint64_t id;char flash_hex[96000],ee_hex[3200],json[MAT_MAX_JSON_BYTES],manifest[2000];int n;
        if(!out || !id_string || !number(id_string,16,&id) || id>0xffffff){usage();return 2;}
        if(!mat_generate_image(&c,(uint32_t)id,&image,&error))goto failed;
        if(!mat_ihex_encode(image.flash,image.flash_bytes,0,flash_hex,sizeof(flash_hex),&error) ||
           !mat_ihex_encode(image.eeprom,image.eeprom_bytes,0,ee_hex,sizeof(ee_hex),&error) ||
           !mat_config_format(&c,json,sizeof(json),&error))goto failed;
        n=snprintf(manifest,sizeof(manifest),
            "{\n  \"kind\": \"UNRESERVED_TEST_IMAGE_NOT_FOR_PROVISIONING\",\n"
            "  \"hardware_access\": false,\n  \"identity_reserved\": false,\n"
            "  \"tool_version\": \"%s\",\n  \"bootloader_version\": \"%s\",\n"
            "  \"template_source_sha256\": \"%s\",\n  \"test_id_hex\": \"%06X\",\n"
            "  \"id_crc8\": %u,\n  \"boot_enable_address\": %u,\n  \"factory_stub_word\": %u,\n"
            "  \"boot_code_bytes\": %u,\n  \"flash_sha256\": \"%s\",\n  \"eeprom_sha256\": \"%s\",\n"
            "  \"lfuse\": %u,\n  \"hfuse\": %u,\n  \"efuse\": %u,\n  \"lock\": %u\n}\n",
            MAT_TOOL_VERSION,c.bootloader_version,c.template_source_sha256,(unsigned)id,image.identity_crc,
            image.boot_enable_address,image.factory_stub_word,image.code_bytes,image.flash_sha256,image.eeprom_sha256,
            image.lfuse,image.hfuse,image.efuse,image.lock);
        if(n<0 || (size_t)n>=sizeof(manifest)){fputs("Manifest overflow\n",stderr);return 3;}
#ifdef _WIN32
        if(mkdir(out)){fprintf(stderr,"Cannot create NEW output directory: %s\n",strerror(errno));return 3;}
#else
        if(mkdir(out,0700)){fprintf(stderr,"Cannot create NEW output directory: %s\n",strerror(errno));return 3;}
#endif
        if(!child(out,"test_flash.bin",image.flash,image.flash_bytes) ||
           !child(out,"test_bootloader.bin",image.flash+image.boot_start,image.boot_bytes) ||
           !child(out,"test_flash.hex",flash_hex,strlen(flash_hex)) ||
           !child(out,"test_eeprom.bin",image.eeprom,image.eeprom_bytes) ||
           !child(out,"test_eeprom.hex",ee_hex,strlen(ee_hex)) ||
           !child(out,"config.json",json,strlen(json)) ||
           !child(out,"test_manifest.json",manifest,(size_t)n)){
            fputs("Export failed. Partial files are left for inspection; do not program them.\n",stderr);return 3;
        }
        printf("UNRESERVED TEST IMAGE ONLY: %s\nID %06X, boot %u code bytes in the %u-byte section, factory jump %04X\nFlash SHA256 %s\nNo hardware opened; no production ID allocated.\n",
               out,(unsigned)id,image.code_bytes,image.boot_bytes,image.factory_stub_word,image.flash_sha256);
        return 0;
    }
failed:
    fprintf(stderr,"Error: %s\n",error.message);return 3;
}
