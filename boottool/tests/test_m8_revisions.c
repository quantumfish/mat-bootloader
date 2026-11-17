/* WDT-off exports and strict rejection of old r2 profiles; no hardware. */
#include "mat_boottool.h"
#define MAT_BOOT_VERSION_M8_LEGACY "mat-guard24-discovery01-id24-256-r2-holdbreak"
#define MAT_SOURCE_SHA256_M8_LEGACY "e16a781abbbcd0fca1f013dc61870882ee531c57581cdf21c002a9c91087a07b"
#define MAT_BOOT_VERSION_NO_DE_M8_LEGACY "mat-guard24-discovery01-id24-256-r2-holdbreak-node"
#define MAT_SOURCE_SHA256_NO_DE_M8_LEGACY "ffa8d4dc46fd9bd817aaa5c105498158226d0f889cd2587c9fc9d6acd3c097ca"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %d: %s (%s)\n",__LINE__,#x,error.message); exit(1); } } while(0)
int main(void)
{
    static const unsigned rates[]={9600,19200,38400,57600,115200,230400,460800};
    static const mat_pin pins[]={{'B',4},{'C',5},{'D',3},{'D',5}};
    mat_config current,legacy,before,parsed;
    mat_image a,b;mat_error error={{0}};mat_boot_layout layout;
    unsigned de,led,active,p,r,i,count=0;int upgraded;uint32_t id;
    char json[MAT_MAX_JSON_BYTES];
    for(de=0;de<2;++de)for(led=0;led<2;++led)for(active=0;active<2;++active)
    for(p=0;p<sizeof(pins)/sizeof(*pins);++p)for(r=0;r<sizeof(rates)/sizeof(*rates);++r) {
        mat_config_defaults(&current);CHECK(mat_config_set_de_enabled(&current,(int)de,&error));
        current.led_enabled=(int)led;current.led=pins[p];current.led_active_level=active;
        current.rs485_baud=rates[r];legacy=current;
        before=current;CHECK(!mat_config_set_boot_revision(&current,2,&error));
        CHECK(!memcmp(&current,&before,sizeof(before)));
        CHECK(mat_generate_image(&current,0x123456,&a,&error));
        CHECK(a.code_bytes==(de ? (led?256u:250u):(led?250u:244u)));
        for(i=a.boot_start+a.code_bytes;i<8192u;++i) CHECK(a.flash[i]==255u);
        CHECK(mat_read_image_id(&current,a.flash,8192u,&id,&error) && id==0x123456);
        CHECK(mat_get_boot_layout_ex(current.mcu,(int)led,(int)de,&layout,&error));
        b=a;b.flash[b.boot_start+layout.id_offsets[3]]^=1u; /* corrupted ID CRC */
        CHECK(!mat_read_image_id(&current,b.flash,8192u,&id,&error));
        strcpy(legacy.bootloader_version,de ? MAT_BOOT_VERSION_M8_LEGACY : MAT_BOOT_VERSION_NO_DE_M8_LEGACY);
        strcpy(legacy.template_source_sha256,de ? MAT_SOURCE_SHA256_M8_LEGACY : MAT_SOURCE_SHA256_NO_DE_M8_LEGACY);
        CHECK(mat_config_format(&legacy,json,sizeof(json),&error));
        CHECK(mat_config_parse(json,strlen(json),&parsed,&error));
        CHECK(!mat_validate_config(&parsed,0,&error));
        CHECK(!mat_generate_image(&legacy,0x123456,&b,&error));
        before=legacy;CHECK(!mat_config_upgrade_known_boot_metadata(&legacy,&upgraded,&error) && upgraded==0);
        CHECK(!memcmp(&legacy,&before,sizeof(before)));
        CHECK(!mat_get_boot_layout_revision("atmega8l",(int)led,(int)de,2,&layout,&error));
        CHECK(mat_config_upgrade_known_boot_metadata(&current,&upgraded,&error) && upgraded==0);
        ++count;
    }
    mat_config_defaults(&current);CHECK(mat_config_set_mcu(&current,"atmega16",&error));before=current;
    CHECK(!mat_config_set_boot_revision(&current,2,&error));
    CHECK(!memcmp(&current,&before,sizeof(before)));
    printf("PASS m8 revisions: %u DE/no-DE LED/polarity/GPIO/baud profiles; erased current tail, old metadata/config/revision rejected, no migration.\n",count);
    return 0;
}
