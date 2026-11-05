#include "mat_windows.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "../discovery_policy.h"
int main(void) {
    mat_programmer_list list;mat_programmer_device selected;mat_error error;unsigned i,cases=0;
    const char *bad[]={"", "usb:", "usb:serial", "usb:001:000", "usb:256:001", "usb:001:256", "usb:1:2", "usb:001:002 -e", "COM1"};
    memset(&list,0,sizeof(list));assert(!mat_choose_usbasp(&list,"usb",&selected,&error));++cases;
    strcpy(list.devices[0].type,"usbasp");strcpy(list.devices[0].port,"usb:001:002");list.count=1;
    assert(mat_choose_usbasp(&list,"usb",&selected,&error)&&!strcmp(selected.port,"usb:001:002"));++cases;
    list.devices[1]=list.devices[0];strcpy(list.devices[1].port,"usb:001:003");list.count=2;
    assert(!mat_choose_usbasp(&list,"usb",&selected,&error));++cases;
    assert(mat_choose_usbasp(&list,"usb:001:003",&selected,&error)&&!strcmp(selected.port,"usb:001:003"));++cases;
    assert(!mat_choose_usbasp(&list,"usb:001:004",&selected,&error));++cases;
    for(i=0;i<sizeof(bad)/sizeof(bad[0]);++i){assert(!mat_choose_usbasp(&list,bad[i],&selected,&error));++cases;}
    strcpy(list.devices[1].type,"arduino_as_isp");strcpy(list.devices[1].port,"COM4");
    assert(mat_choose_usbasp(&list,"usb",&selected,&error));++cases;
    for(i=1;i<=255u;++i){char port[32];snprintf(port,sizeof(port),"usb:000:%03u",i);assert(mat_usbasp_port_valid(port));++cases;}
    printf("PASS programmer selection: %u cases, zero/one/multiple/missing/exact USBasp, serial separation, canonical selectors; no hardware.\n",cases);
    return 0;
}
