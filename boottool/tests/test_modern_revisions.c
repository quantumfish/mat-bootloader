/* Current-only profiles: historical definitions are test data, never runtime. */
#include "mat_boottool.h"
#define MAT_BOOT_VERSION_MODERN_LEGACY "mat-guard24-discovery01-id24-256-r3-modern"
#define MAT_SOURCE_SHA256_MODERN_LEGACY "e63327123dccdb663ebb4c12e7b7c31825277a5718180bdacc05b015568397c0"
#define MAT_BOOT_VERSION_NO_DE_MODERN_LEGACY "mat-guard24-discovery01-id24-256-r4-modern-node"
#define MAT_SOURCE_SHA256_NO_DE_MODERN_LEGACY "46cddbe9cf2706da17bae0d10155eabea5fe673ccd58fdfd875b6a1c61377f41"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr,"FAIL %d: %s (%s)\n",__LINE__,#x,error.message); exit(1); } } while(0)
int main(void) {
 const char *names[]={"atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};
 mat_config current,old,before;mat_error error={{0}};mat_image image;mat_boot_layout layout;
 unsigned m,de,led,count=0;int upgraded;
 for(m=0;m<sizeof(names)/sizeof(*names);++m)for(de=0;de<2;++de)for(led=0;led<2;++led) {
  mat_config_defaults(&current);CHECK(mat_config_set_mcu(&current,names[m],&error));
  CHECK(mat_config_set_de_enabled(&current,(int)de,&error));current.led_enabled=(int)led;
  CHECK(mat_generate_image(&current,0x123456,&image,&error));
  before=current;CHECK(!mat_config_set_boot_revision(&current,1,&error));CHECK(!memcmp(&current,&before,sizeof(before)));
  CHECK(!mat_get_boot_layout_revision(names[m],(int)led,(int)de,1,&layout,&error));
  old=current;strcpy(old.bootloader_version,de ? MAT_BOOT_VERSION_MODERN_LEGACY : MAT_BOOT_VERSION_NO_DE_MODERN_LEGACY);
  strcpy(old.template_source_sha256,de ? MAT_SOURCE_SHA256_MODERN_LEGACY : MAT_SOURCE_SHA256_NO_DE_MODERN_LEGACY);
  CHECK(!mat_validate_config(&old,0,&error));CHECK(!mat_generate_image(&old,0x123456,&image,&error));
  before=old;CHECK(!mat_config_upgrade_known_boot_metadata(&old,&upgraded,&error) && upgraded==0);
  CHECK(!memcmp(&old,&before,sizeof(before)));
  CHECK(mat_config_upgrade_known_boot_metadata(&current,&upgraded,&error) && upgraded==0);
  ++count;
 }
 printf("PASS current-only modern revisions: %u mode profiles; historical source/version pairs and revision requests rejected without mutation.\n",count);return 0;
}
