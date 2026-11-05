/* MAT USBasp SCK extension, 2026-11-03. GPL-3.0-or-later.
 * Shared by the patched AVRDUDE USBasp driver and its injected-transport test.
 */
#ifndef MAT_USBASP_SCK_H
#define MAT_USBASP_SCK_H
#include <string.h>
enum { MAT_SCK_AUTO = 0, MAT_SCK_SOFTWARE = 1, MAT_SCK_LEGACY = 2 };
enum { MAT_SCK_UNKNOWN = 0, MAT_SCK_CONFIGURED = 1, MAT_SCK_FIXED = 2 };
typedef int (*mat_sck_transfer)(void *, unsigned char, unsigned char *);
static inline int mat_sck_parse(const char *name) {
    if (!strcmp(name, "auto")) return MAT_SCK_AUTO;
    if (!strcmp(name, "software")) return MAT_SCK_SOFTWARE;
    if (!strcmp(name, "legacy")) return MAT_SCK_LEGACY;
    return -1;
}
static inline int mat_sck_skip(int mode, int resolved) {
    return mode == MAT_SCK_LEGACY || (mode == MAT_SCK_AUTO && resolved == MAT_SCK_FIXED);
}
static inline int mat_sck_apply(int mode, int *resolved, unsigned char option,
                                mat_sck_transfer transfer, void *context) {
    unsigned char status = 255;
    int count;
    if (mode < MAT_SCK_AUTO || mode > MAT_SCK_LEGACY || !resolved || !transfer) return -1;
    if (mat_sck_skip(mode, *resolved)) { *resolved = MAT_SCK_FIXED; return MAT_SCK_FIXED; }
    count = transfer(context, option, &status);
    if (count == 1 && status == 0) { *resolved = MAT_SCK_CONFIGURED; return MAT_SCK_CONFIGURED; }
    /* Only a zero-length unsupported command or LIBUSB_ERROR_PIPE (-9) can
     * select legacy. Timeouts, disconnects, access and malformed replies fail.
     * A modern connection must never silently change mode after detection. */
    if (mode == MAT_SCK_AUTO && *resolved == MAT_SCK_UNKNOWN && (count == 0 || count == -9)) {
        *resolved = MAT_SCK_FIXED; return MAT_SCK_FIXED;
    }
    return -1;
}
#endif
