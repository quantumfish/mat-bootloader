/* Exercise production scan ordering with simulated USB/COM endpoints. */
#include "mat_windows.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
typedef int (*mat_discovery_visitor)(void*,mat_programmer_device*);
static unsigned usb_count,com_count,com_opened,checks,matched,fail_id,usb_fail,serial_fail,lease_fail;
static unsigned released,closed,cancel_after,visited[MAT_PROGRAMMER_LIMIT];
static const char *expected_mcu="atmega8l";
static int discovery_error(mat_error *error,const char *message) {snprintf(error->message,sizeof(error->message),"%s",message);return 0;}
static int discovery_cancelled(HANDLE event) {(void)event;return cancel_after&&checks>=cancel_after;}
static void device_at(mat_programmer_device *device,unsigned id,int usb) {
    memset(device,0,sizeof(*device));device->pid=id;
    strcpy(device->type,usb?"usbasp":"stk500v2");
    snprintf(device->port,sizeof(device->port),usb?"usb:001:%03u":"COM%u",id);
    swprintf(device->label,256,L"candidate %u",id);
}
static int enumerate_usb(mat_programmer_list *list,HANDLE event,mat_error *error) {
    unsigned i;(void)event;
    if(usb_fail)return discovery_error(error,"USB failed");
    for(i=0;i<usb_count;++i)device_at(&list->devices[list->count++],i+1,1);
    return 1;
}
static int enumerate_serial(mat_programmer_list *list,HANDLE event,mat_error *error,mat_discovery_visitor visit,void *context) {
    unsigned i;(void)event;
    if(serial_fail)return discovery_error(error,"COM failed");
    for(i=0;i<com_count;++i) {
        mat_programmer_device device;int stop;
        /* The previous candidate was checked before opening this one. */
        assert(checks==usb_count+com_opened);
        ++com_opened;device_at(&device,usb_count+i+1,0);
        stop=visit(context,&device);if(stop<0)return 0;
        list->devices[list->count++]=device;
        if(stop)return 1;
    }
    return 1;
}
static int serial_lease(HANDLE *lease,mat_error *error) {
    if(lease_fail)return discovery_error(error,"busy");
    *lease=(HANDLE)(INT_PTR)1;return 1;
}
static BOOL fake_release(HANDLE lease){assert(lease==(HANDLE)(INT_PTR)1);++released;return TRUE;}
static BOOL fake_close(HANDLE lease){assert(lease==(HANDLE)(INT_PTR)1);++closed;return TRUE;}
int mat_win_check_target(mat_programmer_device *device,const char *mcu,HANDLE event,mat_error *error) {
    int match;
    (void)event;assert(!strcmp(mcu,expected_mcu));visited[checks++]=device->pid;
    if(device->pid==fail_id){discovery_error(error,"cancelled");return -1;}
    match=(matched&(1u<<device->pid))!=0;device->signature_valid=1;
    memcpy(device->signature,mat_find_mcu_profile(match?mcu:"atmega328p")->signature,3);
    return match;
}
void mat_win_remember_programmer(const mat_programmer_device *device){assert(device->target_checked&&device->target_matches);}
#define ReleaseMutex fake_release
#define CloseHandle fake_close
#include "../discovery_scan.h"
static void reset(unsigned usb,unsigned com,unsigned matches) {
    usb_count=usb;com_count=com;matched=matches;
    com_opened=checks=fail_id=usb_fail=serial_fail=lease_fail=released=closed=cancel_after=0;
    memset(visited,0,sizeof(visited));
}
int main(void) {
    mat_programmer_list list;mat_error error;unsigned cases=0;
    reset(2,3,1u<<1);assert(mat_discover_targets(&list,"atmega8l",NULL,&error,1));
    assert(list.count==1&&checks==1&&!com_opened&&released==1&&closed==1);++cases;
    reset(2,3,1u<<2);assert(mat_discover_targets(&list,"atmega8l",NULL,&error,1));
    assert(list.count==2&&checks==2&&!com_opened&&!list.devices[0].target_matches&&list.devices[1].target_matches);++cases;
    assert(wcsstr(list.devices[0].label,L"ATmega328P (signature 1E 95 0F); different MCU"));
    assert(wcsstr(list.devices[1].label,L"ATmega8/8L (signature 1E 93 07); selected MCU found"));++cases;
    reset(2,3,1u<<4);assert(mat_discover_targets(&list,"atmega8l",NULL,&error,1));
    assert(list.count==4&&checks==4&&com_opened==2&&visited[0]==1&&visited[3]==4);++cases;
    reset(0,3,1u<<1);assert(mat_discover_targets(&list,"atmega8l",NULL,&error,1));
    assert(list.count==1&&checks==1&&com_opened==1);++cases;
    reset(2,3,(1u<<1)|(1u<<4));assert(mat_discover_targets(&list,"atmega8l",NULL,&error,0));
    assert(list.count==5&&checks==5&&com_opened==3&&list.devices[0].target_matches&&list.devices[3].target_matches);++cases;
    reset(2,3,0);assert(mat_discover_targets(&list,"atmega8l",NULL,&error,1));
    assert(list.count==5&&checks==5&&com_opened==3);++cases;
    reset(0,0,0);assert(mat_discover_targets(&list,"atmega8l",NULL,&error,1)&&!list.count);++cases;
    reset(2,3,0);assert(!mat_discover_targets(&list,"unsupported",NULL,&error,1)&&!checks&&!closed);++cases;
    reset(2,3,0);usb_fail=1;assert(!mat_discover_targets(&list,"atmega8l",NULL,&error,1)&&!checks&&!closed);++cases;
    reset(2,3,0);lease_fail=1;assert(!mat_discover_targets(&list,"atmega8l",NULL,&error,1)&&!checks&&!closed);++cases;
    reset(2,3,0);serial_fail=1;assert(!mat_discover_targets(&list,"atmega8l",NULL,&error,1)&&checks==2&&released==1&&closed==1);++cases;
    reset(2,3,0);fail_id=1;assert(!mat_discover_targets(&list,"atmega8l",NULL,&error,1)&&checks==1&&!com_opened&&closed==1);++cases;
    reset(2,3,0);cancel_after=1;assert(!mat_discover_targets(&list,"atmega8l",NULL,&error,1)&&checks==1&&!com_opened&&closed==1);++cases;
    reset(0,3,0);fail_id=2;assert(!mat_discover_targets(&list,"atmega8l",NULL,&error,1)&&checks==2&&com_opened==2&&closed==1);++cases;
    expected_mcu="atmega16";reset(1,2,1u<<2);
    assert(mat_discover_targets(&list,"atmega16",NULL,&error,1));
    assert(checks==2&&com_opened==1&&list.devices[1].target_matches);++cases;
    printf("PASS production discovery scan: %u cases; immediate MCU checks, stop at first match, USB-before-COM, full scan, no match, cancellation/failures and lease release; no hardware.\n",cases);
    return 0;
}
