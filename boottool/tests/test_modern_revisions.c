/* Exact legacy image reproduction and explicit metadata migration, offline. */
#include "mat_boottool.h"
#include "../src/templates_modern_legacy.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %s:%d %s: %s\n",__FILE__,__LINE__,#x,error.message);exit(1); } } while(0)

int main(void)
{
    const char *names[]={"atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p"};
    mat_config current,legacy,roundtrip,before,normalized;
    mat_image a,b;
    mat_boot_layout layout;
    mat_error error={{0}};
    char json[MAT_MAX_JSON_BYTES];
    unsigned m,de,led,i,count=0;
    int upgraded;
    uint32_t identity;
    for(m=0;m<6;++m)for(de=0;de<2;++de)for(led=0;led<2;++led) {
        mat_config_defaults(&current);
        CHECK(mat_config_set_mcu(&current,names[m],&error));
        CHECK(mat_config_set_de_enabled(&current,(int)de,&error));
        current.led_enabled=(int)led;current.led=(mat_pin){'D',3};current.led_active_level=1;
        legacy=current;
        CHECK(mat_config_set_boot_revision(&legacy,MAT_BOOT_REVISION_LEGACY_MODERN,&error));
        CHECK(strcmp(current.bootloader_version,legacy.bootloader_version));
        CHECK(mat_validate_config(&legacy,0,&error));
        CHECK(mat_config_format(&legacy,json,sizeof(json),&error));
        CHECK(mat_config_parse(json,strlen(json),&roundtrip,&error));
        CHECK(!strcmp(roundtrip.bootloader_version,legacy.bootloader_version));
        CHECK(!strcmp(roundtrip.template_source_sha256,legacy.template_source_sha256));
        CHECK(mat_generate_image(&current,0x123456,&a,&error));
        CHECK(mat_generate_image(&legacy,0x123456,&b,&error));
        CHECK(mat_read_image_id(&legacy,b.flash,b.flash_bytes,&identity,&error) && identity==0x123456);
        CHECK(!memcmp(a.eeprom,b.eeprom,a.eeprom_bytes));
        CHECK(mat_get_boot_layout_revision(names[m],(int)led,(int)de,MAT_BOOT_REVISION_LEGACY_MODERN,&layout,&error));
        CHECK(layout.code_bytes==b.code_bytes && layout.boot_bytes==b.boot_bytes);
        if(m<4) CHECK(!memcmp(a.flash,b.flash,a.flash_bytes));
        else {
            const mat_firmware_template *old=de ? (led ? &mat_template_legacy_m328_led : &mat_template_legacy_m328_none)
                : (led ? &mat_template_legacy_no_de_m328_led : &mat_template_legacy_no_de_m328_none);
            CHECK(!memcmp(b.flash+b.boot_start,old->bytes,512));
            CHECK(memcmp(a.flash+a.boot_start,b.flash+b.boot_start,512));
            for(i=a.boot_start+a.code_bytes;i<a.flash_bytes;++i) CHECK(a.flash[i]==255);
            for(i=0x7ea6;i<0x7fa6;++i) CHECK(b.flash[i]==255);
        }
        before=legacy;
        CHECK(mat_config_upgrade_known_boot_metadata(&legacy,&upgraded,&error) && upgraded==1);
        normalized=legacy;
        memcpy(normalized.bootloader_version,before.bootloader_version,sizeof(normalized.bootloader_version));
        memcpy(normalized.template_source_sha256,before.template_source_sha256,sizeof(normalized.template_source_sha256));
        CHECK(!memcmp(&normalized,&before,sizeof(before)));
        CHECK(!strcmp(legacy.bootloader_version,current.bootloader_version));
        CHECK(!strcmp(legacy.template_source_sha256,current.template_source_sha256));
        CHECK(mat_generate_image(&legacy,0x123456,&b,&error));
        CHECK(!memcmp(a.flash,b.flash,a.flash_bytes));
        before=legacy;
        CHECK(mat_config_upgrade_known_boot_metadata(&legacy,&upgraded,&error) && upgraded==0);
        CHECK(!memcmp(&before,&legacy,sizeof(before)));
        legacy.template_source_sha256[0]=legacy.template_source_sha256[0]=='0'?'1':'0';before=legacy;
        CHECK(!mat_config_upgrade_known_boot_metadata(&legacy,&upgraded,&error) && upgraded==0);
        CHECK(!memcmp(&before,&legacy,sizeof(before)) && !mat_validate_config(&legacy,0,&error));
        ++count;
    }
    mat_config_defaults(&current);before=current;
    CHECK(!mat_config_set_boot_revision(&current,MAT_BOOT_REVISION_LEGACY_MODERN,&error));
    CHECK(!memcmp(&before,&current,sizeof(before)));
    CHECK(mat_config_upgrade_known_boot_metadata(&current,&upgraded,&error) && upgraded==0);
    printf("PASS modern revisions: %u current/legacy mode profiles; exact sparse templates, unchanged 88/168 bytes, explicit migration and unknown metadata rejection.\n",count);
    return 0;
}
