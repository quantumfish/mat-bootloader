/* MAT USBasp/libusb bus:device matching. Decimal values, never string prefixes.
 * Accept the GUI's zero-padded selectors and libusb's unpadded numbers. */
#ifndef MAT_USBASP_PORT_H
#define MAT_USBASP_PORT_H
#include <stddef.h>
#include <string.h>
static int mat_usbasp_decimal(const char *first, const char *last, unsigned *value)
{
    unsigned number = 0;
    const char *p;
    if (last <= first || last - first > 3) return 0;
    for (p = first; p < last; ++p) {
        if (*p < '0' || *p > '9') return 0;
        number = number * 10u + (unsigned)(*p - '0');
    }
    if (number > 255u) return 0;
    *value = number;
    return 1;
}
static int mat_usbasp_bus_device_match(const char *requested, const char *bus, const char *device)
{
    const char *colon;
    unsigned wanted_bus,wanted_device,actual_bus,actual_device;
    if (!requested || !bus || !device || !(colon = strchr(requested, ':'))) return 0;
    if (!mat_usbasp_decimal(requested,colon,&wanted_bus) ||
        !mat_usbasp_decimal(colon+1,requested+strlen(requested),&wanted_device) ||
        !mat_usbasp_decimal(bus,bus+strlen(bus),&actual_bus) ||
        !mat_usbasp_decimal(device,device+strlen(device),&actual_device)) return 0;
    return wanted_device && wanted_bus == actual_bus && wanted_device == actual_device;
}
#endif
