#ifndef MAT_BUS256_REQUEST_BOOT_H
#define MAT_BUS256_REQUEST_BOOT_H

/* Finish EEPROM/critical operations and release the shared bus before calling.
 * This overwrites two old stack bytes and never returns. Link request_boot.S
 * into the application; the BUS256 bootloader accepts only the D3 FF key. */
#ifdef __cplusplus
extern "C" {
#endif
void mat_boot_request(void) __attribute__((noreturn));
#ifdef __cplusplus
}
#endif

#endif
