/* USB/COM identification followed by read-only target signature checks. */
#define WIN32_LEAN_AND_MEAN
#include "mat_windows.h"
#include "../backend/libusb/libusb.h"
#include <setupapi.h>
#include <sddl.h>
#include <stdio.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>

static int discovery_error(mat_error *error, const char *message)
{
    snprintf(error->message, sizeof(error->message), "%s", message);
    return 0;
}

static int discovery_cancelled(HANDLE event)
{
    return event && WaitForSingleObject(event, 0) == WAIT_OBJECT_0;
}

static int append_device(mat_programmer_list *list, const mat_programmer_device *device, mat_error *error)
{
    unsigned i;
    for (i = 0; i < list->count; ++i)
        if (!strcmp(list->devices[i].type, device->type) && !strcmp(list->devices[i].port, device->port)) return 1;
    if (list->count == MAT_PROGRAMMER_LIMIT) return discovery_error(error, "Too many programmer candidates; disconnect unused devices.");
    list->devices[list->count++] = *device;
    return 1;
}

static void append_port_error(mat_programmer_list *list,const wchar_t *port,DWORD code)
{
    wchar_t reason[256]=L"",line[384];size_t used=wcslen(list->diagnostics),length;
    FormatMessageW(FORMAT_MESSAGE_FROM_SYSTEM|FORMAT_MESSAGE_IGNORE_INSERTS,NULL,code,0,reason,256,NULL);
    length=wcslen(reason);while(length&&(reason[length-1]==L'\r'||reason[length-1]==L'\n'))reason[--length]=0;
    swprintf(line,384,L"%ls: Win32 %lu — %ls\r\n",port,(unsigned long)code,reason);
    length=wcslen(line);
    if(used+length<sizeof(list->diagnostics)/sizeof(list->diagnostics[0]))wcscat(list->diagnostics,line);
}

static int enumerate_usb(mat_programmer_list *list, HANDLE event, mat_error *error)
{
    libusb_context *context = NULL;
    libusb_device **devices = NULL;
    ssize_t count, i;
    int ok = 0;
    if (libusb_init(&context) < 0) return discovery_error(error, "Cannot initialize USB enumeration.");
    count = libusb_get_device_list(context, &devices);
    if (count < 0) { discovery_error(error, "Cannot enumerate USB devices."); goto done; }
    for (i = 0; i < count; ++i) {
        struct libusb_device_descriptor descriptor;
        mat_programmer_device device;
        unsigned bus, address;
        if (discovery_cancelled(event)) { discovery_error(error, "Programmer search cancelled."); goto done; }
        if (libusb_get_device_descriptor(devices[i], &descriptor) < 0) continue;
        if (!((descriptor.idVendor == 0x16c0 && descriptor.idProduct == 0x05dc) ||
              (descriptor.idVendor == 0x03eb && descriptor.idProduct == 0xc7b4))) continue;
        bus = libusb_get_bus_number(devices[i]); address = libusb_get_device_address(devices[i]);
        memset(&device, 0, sizeof(device));
        strcpy(device.type, "usbasp");
        snprintf(device.port, sizeof(device.port), "usb:%03u:%03u", bus, address);
        device.vid = descriptor.idVendor; device.pid = descriptor.idProduct;
        swprintf(device.label, 256, L"USBasp — USB %03u:%03u (%04X:%04X)", bus, address, device.vid, device.pid);
        if (!mat_usbasp_port_valid(device.port) || !append_device(list, &device, error)) goto done;
    }
    ok = 1;
done:
    if (devices) libusb_free_device_list(devices, 1);
    libusb_exit(context);
    return ok;
}

typedef int (*mat_discovery_visitor)(void *context,mat_programmer_device *device);
#include "serial_cache.h"
#include "serial_scan.h"

static int enumerate_serial(mat_programmer_list *list, HANDLE event, mat_error *error,mat_discovery_visitor visit,void *context)
{
    static const GUID ports = {0x4d36e978,0xe325,0x11ce,{0xbf,0xc1,0x08,0x00,0x2b,0xe1,0x03,0x18}};
    HDEVINFO devices = SetupDiGetClassDevsW(&ports, NULL, NULL, DIGCF_PRESENT);
    SP_DEVINFO_DATA info;
    DWORD index;
    int ok = 0;unsigned candidate_count=0;
    mat_serial_candidate candidates[MAT_PROGRAMMER_LIMIT];mat_serial_hint hint;
    mat_load_serial_hint(&hint);
    if (devices == INVALID_HANDLE_VALUE) return discovery_error(error, "Cannot enumerate serial device descriptions.");
    for (index = 0;; ++index) {
        wchar_t ids[4096] = {0}, name[256] = {0}, upper[256], port[64] = {0};
        DWORD type, needed, bytes;
        HKEY key;

        size_t j;
        if (discovery_cancelled(event)) { discovery_error(error, "Programmer search cancelled."); goto done; }
        memset(&info, 0, sizeof(info)); info.cbSize = sizeof(info);
        if (!SetupDiEnumDeviceInfo(devices, index, &info)) {
            if (GetLastError() != ERROR_NO_MORE_ITEMS) { discovery_error(error, "Serial enumeration failed."); goto done; }
            break;
        }
        SetupDiGetDeviceRegistryPropertyW(devices, &info, SPDRP_HARDWAREID, &type, (BYTE *)ids, sizeof(ids)-4, &needed);
        SetupDiGetDeviceRegistryPropertyW(devices, &info, SPDRP_FRIENDLYNAME, &type, (BYTE *)name, sizeof(name)-2, &needed);
        for (j = 0; j < sizeof(ids)/sizeof(ids[0]); ++j) ids[j] = towupper(ids[j]);
        for (j = 0; j < 256u; ++j) upper[j] = towupper(name[j]);
        /* The MAT RS-485 link and explicitly identified field-bus adapters
         * are not programmer candidates. Other available COM ports get only
         * protocol sign-on/synchronization/version queries. */
        if((wcsstr(ids,L"VID_CAFE")&&wcsstr(ids,L"PID_4403"))||wcsstr(upper,L"CNTR")||
           wcsstr(upper,L"RS-485")||wcsstr(upper,L"RS485")||wcsstr(upper,L"MODBUS")) continue;
        key = SetupDiOpenDevRegKey(devices, &info, DICS_FLAG_GLOBAL, 0, DIREG_DEV, KEY_QUERY_VALUE);
        if (key == INVALID_HANDLE_VALUE) continue;
        bytes = sizeof(port)-2;
        j = RegQueryValueExW(key, L"PortName", NULL, &type, (BYTE *)port, &bytes);
        RegCloseKey(key);
        if (j != ERROR_SUCCESS || type != REG_SZ || wcsncmp(port, L"COM", 3) || port[3] < L'1' || port[3] > L'9') continue;
        for (j = 3; port[j] >= L'0' && port[j] <= L'9'; ++j) {}
        if (port[j] || j > 8u) continue;
        {
            mat_serial_candidate *candidate;unsigned k;
            for(k=0;k<candidate_count&&wcscmp(candidates[k].port,port);++k){}
            if(k<candidate_count)continue;
            if(candidate_count==MAT_PROGRAMMER_LIMIT){discovery_error(error,"Too many COM candidates.");goto done;}
            candidate=&candidates[candidate_count++];memset(candidate,0,sizeof(*candidate));wcscpy(candidate->port,port);
            SetupDiGetDeviceInstanceIdW(devices,&info,candidate->instance_id,256,NULL);
            candidate->native_usb=wcsstr(upper,L"LEONARDO")||wcsstr(upper,L"ARDUINO MICRO")||wcsstr(ids,L"PID_8036")||wcsstr(ids,L"PID_8037")||
                (wcsstr(ids,L"VID_1B4F")&&wcsstr(ids,L"PID_9206"))||(wcsstr(ids,L"VID_16C0")&&wcsstr(ids,L"PID_0483"));
            {wchar_t hinted_port[128];
             if(hint.version&&mat_win_utf8_to_wide(hint.port,hinted_port,128)&&
                ((*hint.instance_id&&!wcscmp(hint.instance_id,candidate->instance_id))||(!*hint.instance_id&&!wcscmp(hinted_port,port)))) {
                 mat_serial_candidate preferred;candidate->preferred_baud=hint.baud;preferred=*candidate;
                 memmove(candidates+1,candidates,(candidate_count-1)*sizeof(*candidates));candidates[0]=preferred;
             }}
        }
    }
    ok = 1;
done:
    SetupDiDestroyDeviceInfoList(devices);
    return ok?mat_scan_serial_candidates(list,candidates,candidate_count,event,error,visit,context):0;
}

static int serial_lease(HANDLE *mutex,mat_error *error)
{
    PSECURITY_DESCRIPTOR descriptor=NULL;SECURITY_ATTRIBUTES sa;DWORD status;
    *mutex=NULL;
    if(!ConvertStringSecurityDescriptorToSecurityDescriptorW(L"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;0x00100001;;;AU)",SDDL_REVISION_1,&descriptor,NULL))
        return discovery_error(error,"Cannot prepare programmer discovery lease.");
    sa.nLength=sizeof(sa);sa.lpSecurityDescriptor=descriptor;sa.bInheritHandle=FALSE;
    *mutex=CreateMutexExW(&sa,L"Global\\MATBootTool.Provisioning.v1",0,SYNCHRONIZE|MUTEX_MODIFY_STATE);LocalFree(descriptor);
    if(!*mutex)return discovery_error(error,"Cannot acquire programmer discovery lease.");
    status=WaitForSingleObject(*mutex,0);
    if(status==WAIT_OBJECT_0)return 1;
    if(status==WAIT_ABANDONED)ReleaseMutex(*mutex);
    CloseHandle(*mutex);*mutex=NULL;
    return discovery_error(error,"Another programming transaction is active or abandoned; serial discovery deferred.");
}

int mat_win_discover_programmers(mat_programmer_list *list, int usb_only, HANDLE event, mat_error *error)
{
    memset(list, 0, sizeof(*list)); error->message[0] = 0;
    if(discovery_cancelled(event)) return discovery_error(error,"Programmer search cancelled.");
    {HANDLE lease;int ok;
     if(!enumerate_usb(list,event,error))return 0;
     if(usb_only)return 1;
     if(!serial_lease(&lease,error))return 0;
     ok=enumerate_serial(list,event,error,NULL,NULL);ReleaseMutex(lease);CloseHandle(lease);return ok;}

}

#include "discovery_policy.h"

int mat_win_select_usbasp(const char *port, mat_programmer_device *device, mat_error *error)
{
    mat_programmer_list list;
    if (!mat_usbasp_port_valid(port)) return discovery_error(error, "Invalid USBasp selector.");
    if (!mat_win_discover_programmers(&list, 1, NULL, error)) return 0;
    return mat_choose_usbasp(&list,port,device,error);
}


#include "discovery_scan.h"

int mat_win_discover_for_mcu(mat_programmer_list *list,const char *mcu,HANDLE event,mat_error *error)
{
    return mat_discover_targets(list,mcu,event,error,0);
}

int mat_win_find_for_mcu(mat_programmer_list *list,const char *mcu,HANDLE event,mat_error *error)
{
    return mat_discover_targets(list,mcu,event,error,1);
}

void mat_win_remember_programmer(const mat_programmer_device *device)
{
    mat_save_serial_hint(device);
}
