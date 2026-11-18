#include "mat_windows.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
#include "../target_policy.h"
#include "../target_signature.h"
int main(void)
{
    mat_programmer_list list;unsigned indices[MAT_PROGRAMMER_LIMIT],cases=0;
    const mat_mcu_profile *profile=mat_find_mcu_profile("atmega8l");
    assert(profile&&!strcmp(profile->avrdude_part,"m8")&&!memcmp(profile->signature,(uint8_t[]){0x1e,0x93,0x07},3));++cases;
    profile=mat_find_mcu_profile("atmega16");
    assert(profile&&!strcmp(profile->avrdude_part,"m16")&&!memcmp(profile->signature,(uint8_t[]){0x1e,0x94,0x03},3));++cases;
    assert(profile->flash_bytes==16384u&&profile->page_bytes==128u&&profile->boot_start==0x3f00u);++cases;
    assert(mat_find_mcu_profile("atmega16l")&&mat_find_mcu_profile("atmega16a"));++cases;
    {const char *names[]={"atmega88","atmega88p","atmega168","atmega168p","atmega328","atmega328p","atmega328pb"};
     const char *parts[]={"m88","m88p","m168","m168p","m328","m328p","m328pb"};
     const uint8_t signatures[][3]={{0x1e,0x93,0x0a},{0x1e,0x93,0x0f},{0x1e,0x94,0x06},{0x1e,0x94,0x0b},{0x1e,0x95,0x14},{0x1e,0x95,0x0f},{0x1e,0x95,0x16}};
     unsigned i;for(i=0;i<sizeof(names)/sizeof(*names);++i){profile=mat_find_mcu_profile(names[i]);
        assert(profile&&!strcmp(profile->avrdude_part,parts[i])&&!memcmp(profile->signature,signatures[i],3));
        assert(profile->flash_bytes==(i<2?8192u:i<4?16384u:32768u)&&profile->boot_bytes==(i<4?256u:512u));
        assert(profile->has_efuse&&profile->efuse_mask==(i==6?15u:7u));++cases;
     }}
    assert(!mat_find_mcu_profile("unsupported")&&!mat_find_mcu_profile(NULL));++cases;
    {uint8_t signature[3];mat_programmer_device device;wchar_t text[96];
     const char *bad[]={"", "Expected signature for ATmega328P is 1E 95 0F", "Device signature = 00 00 00",
        "Device signature = FF FF FF", "Device signature = 1E 95", "Device signature = 1E 95 0G",
        "Device signature = 1E 95 0F 00", "Device signature = 0x1e950f0",
        "Device signature = 1E 95 0F\nDevice signature = 1E 95 16", "Device signature = 1E 95 0F\nDevice signature = FF FF FF"};
     unsigned i;
     assert(mat_observed_signature("Device signature = 1E 95 0F (ATmega328P, ATA6614Q, LGT8F328P)\r\nError: expected signature for ATmega8 is 1E 93 07",signature));
     assert(!memcmp(signature,(uint8_t[]){0x1e,0x95,0x0f},3));++cases;
     assert(mat_observed_signature("avrdude: Device signature = 0x1e950f\n",signature));++cases;
     assert(mat_observed_signature("Device signature = 1E 95 0F\nDevice signature = 1E 95 0F\n",signature));++cases;
     for(i=0;i<sizeof(bad)/sizeof(*bad);++i){memset(signature,255,3);assert(!mat_observed_signature(bad[i],signature));assert(!signature[0]&&!signature[1]&&!signature[2]);++cases;}
     memset(&device,0,sizeof(device));mat_target_description(&device,text,96);assert(wcsstr(text,L"No valid MCU signature"));++cases;
     device.signature_valid=1;memcpy(device.signature,(uint8_t[]){0x1e,0x95,0x0f},3);
     mat_target_description(&device,text,96);assert(wcsstr(text,L"ATmega328P")&&wcsstr(text,L"1E 95 0F"));++cases;
     memcpy(device.signature,(uint8_t[]){0x1e,0x93,0x07},3);mat_target_description(&device,text,96);assert(wcsstr(text,L"ATmega8/8L"));++cases;
     memcpy(device.signature,(uint8_t[]){0x1e,0x94,0x03},3);mat_target_description(&device,text,96);assert(wcsstr(text,L"ATmega16/16L/16A"));++cases;
     memcpy(device.signature,(uint8_t[]){0x1e,0x99,0x01},3);mat_target_description(&device,text,96);assert(wcsstr(text,L"Unknown MCU")&&wcsstr(text,L"1E 99 01"));++cases;
    }
    memset(&list,0,sizeof(list));assert(!mat_target_candidates(&list,indices));++cases;
    list.count=2;list.devices[0].target_checked=list.devices[1].target_checked=1;
    assert(!mat_target_candidates(&list,indices));++cases;
    list.devices[0].target_matches=1;assert(mat_target_candidates(&list,indices)==1&&indices[0]==0);++cases;
    list.devices[0].target_matches=0;list.devices[1].target_matches=1;assert(mat_target_candidates(&list,indices)==1&&indices[0]==1);++cases;
    list.devices[0].target_matches=1;assert(mat_target_candidates(&list,indices)==2&&indices[0]==0&&indices[1]==1);++cases;
    list.devices[0].target_checked=0;assert(mat_target_candidates(&list,indices)==1&&indices[0]==1);++cases;
    list.devices[1].target_checked=0;assert(mat_target_candidates(&list,indices)==2);++cases;
    printf("PASS target-aware choice: %u cases, MCU/part/signature map, no match, unique match, multiple matches, incomplete probes and UI preview fallback; no hardware.\n",cases);
    return 0;
}
