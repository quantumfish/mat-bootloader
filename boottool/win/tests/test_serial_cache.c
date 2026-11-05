#include "mat_windows.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
static wchar_t test_key[192];
#define MAT_SERIAL_CACHE_KEY test_key
#include "../serial_cache.h"
int main(void) {
    mat_programmer_device device;mat_serial_hint hint;HKEY key;DWORD disposition;unsigned cases=0;
    swprintf(test_key,192,L"Software\\MAT\\BootTool\\Tests\\Cache.%lu.%llu",(unsigned long)GetCurrentProcessId(),(unsigned long long)GetTickCount64());
    assert(RegCreateKeyExW(HKEY_CURRENT_USER,test_key,0,NULL,0,KEY_ALL_ACCESS,NULL,&key,&disposition)==ERROR_SUCCESS&&disposition==REG_CREATED_NEW_KEY);
    assert(!mat_load_serial_hint(&hint));++cases;
    memset(&device,0,sizeof(device));strcpy(device.type,"stk500v2");strcpy(device.port,"COM23");device.serial_baud=115200;wcscpy(device.instance_id,L"USB\\VID_067B&PID_2303\\instance");
    mat_save_serial_hint(&device);assert(!mat_load_serial_hint(&hint));++cases;
    device.target_checked=1;device.target_matches=1;mat_save_serial_hint(&device);
    assert(mat_load_serial_hint(&hint)&&hint.version==1&&hint.baud==115200&&!strcmp(hint.port,"COM23")&&!wcscmp(hint.instance_id,device.instance_id));++cases;
    hint.baud=1200;assert(!mat_serial_hint_valid(&hint));++cases;
    hint.baud=115200;strcpy(hint.port,"COM0");assert(!mat_serial_hint_valid(&hint));++cases;
    strcpy(hint.port,"COM23 -e");assert(!mat_serial_hint_valid(&hint));++cases;
    memset(hint.port,'X',sizeof(hint.port));assert(!mat_serial_hint_valid(&hint));++cases;
    strcpy(hint.port,"COM23");hint.version=2;assert(!mat_serial_hint_valid(&hint));++cases;
    assert(RegSetValueExW(key,L"LastSerial.v1",0,REG_BINARY,(const BYTE*)&hint,sizeof(hint)-1)==ERROR_SUCCESS&&!mat_load_serial_hint(&hint));++cases;
    mat_save_serial_hint(&device);assert(mat_load_serial_hint(&hint));++cases;
    assert(RegDeleteValueW(key,L"LastSerial.v1")==ERROR_SUCCESS);RegCloseKey(key);
    assert(RegDeleteKeyW(HKEY_CURRENT_USER,test_key)==ERROR_SUCCESS);
    printf("PASS serial hint cache: %u cases, isolated HKCU key, positive-MCU-only writes, round trip and corrupt/unsupported data rejection.\n",cases);
    return 0;
}
