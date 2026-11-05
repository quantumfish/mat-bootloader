/* UI-only harness for the production picker; synthetic labels, no hardware. */
#include "mat_windows.h"
#include <stdio.h>
#include <string.h>
#include <wchar.h>
int main(void) {
    mat_programmer_list list;int selected;
    memset(&list,0,sizeof(list));list.count=2;
    wcscpy(list.devices[0].label,L"TEST USBasp A — USB 001:002 (synthetic)");
    wcscpy(list.devices[1].label,L"TEST USBasp B — USB 001:003 (synthetic)");
    selected=mat_win_choose_programmer(NULL,&list);printf("PICKER_SELECTION=%d\n",selected);
    return selected<0?8:0;
}
