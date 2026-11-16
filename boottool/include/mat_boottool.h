#ifndef MAT_BOOTTOOL_H
#define MAT_BOOTTOOL_H

#include <stddef.h>
#include <stdint.h>

#define MAT_TOOL_VERSION "0.7.0"
#define MAT_CONFIG_VERSION 1u
#define MAT_BOOT_VERSION "mat-guard24-discovery01-id24-256-r6-wdt-off-m8"
#define MAT_SOURCE_SHA256 "3d0eb5079169c5b523b496cc971ae43cf20b8719a733d9000e20c1d875406b0d"
#define MAT_FLASH_BYTES 8192u
#define MAT_MAX_FLASH_BYTES 32768u
#define MAT_MAX_EEPROM_BYTES 1024u
#define MAT_MAX_BOOT_BYTES 512u
#define MAT_BOOT_START 0x1f00u
#define MAT_BOOT_BYTES 256u
#define MAT_EEPROM_BYTES 512u
#define MAT_EPOCH_UNIX_MS UINT64_C(1793491200000)
#define MAT_ID_INTERVAL_MS UINT64_C(20000)
#define MAT_ID_MODULUS UINT64_C(16777216)
#define MAT_MAX_JSON_BYTES 32768u

typedef struct { char port; unsigned bit; } mat_pin;

/* Board settings and workstation settings are deliberately separate in JSON.
 * The instance ID is never part of a reusable configuration. */
typedef struct {
    unsigned schema_version;
    char profile_name[128];
    char mcu[16];
    char bootloader_version[80];
    char template_source_sha256[65];
    char clock_type[24];             /* external_crystal / external_clock */
    uint32_t cpu_hz;                 /* Selected oscillator frequency; exact UART divisor required. */
    char clock_startup[24];          /* conservative supported preset */
    int crystal_full_swing;
    unsigned supply_mv;
    unsigned bod_mv;                 /* legacy0/2700/4000, modern0/2700/4300 */
    unsigned rs485_baud;
    int de_enabled;                 /* 0: USART only; no DE GPIO instructions */
    mat_pin de;
    int led_enabled;
    mat_pin led;
    unsigned led_active_level;
    unsigned bus_address;            /* EEPROM[0] */
    int eesave;                     /* future chip-erase policy; initial EEPROM is cleared */
    unsigned lfuse, hfuse, efuse, lock;
    int board_confirmed;            /* deprecated v1 JSON field; no longer a programming gate */
    int shared_isp_pins_confirmed;
    char programmer[24];            /* usbasp / arduino_as_isp */
    char programmer_port[128];      /* usb or COMn */
    unsigned programmer_baud;       /* PC <-> Arduino, never RS-485 */
    unsigned isp_sck_hz;            /* requested USBasp SCK; informational for Arduino sketch */
    char arduino_variant[24];       /* classic / native_usb */
    int arduino_autoreset_disabled;
    char usbasp_sck_mode[16];         /* auto / software / legacy; optional in v1 JSON */
} mat_config;

typedef struct {
    const char *name, *avrdude_part;
    uint8_t signature[3];
    unsigned flash_bytes, boot_start, page_bytes, eeprom_bytes, info_address;
    const char *boot_version, *source_sha256;
    unsigned minimum_supply_mv;
    int watchdog_fuse;
    unsigned boot_bytes;
    int has_efuse;
    uint8_t efuse_mask;
} mat_mcu_profile;
const mat_mcu_profile *mat_find_mcu_profile(const char *name);
int mat_pin_allowed(const char *mcu, mat_pin pin);

const char *mat_isp_pin_role(const char *mcu, mat_pin pin);
int mat_shared_isp_required(const mat_config *config);
int mat_usbasp_port_valid(const char *port);

typedef struct { char message[512]; } mat_error;

typedef struct {
    uint8_t flash[MAT_MAX_FLASH_BYTES];
    uint8_t eeprom[MAT_MAX_EEPROM_BYTES];
    uint8_t lfuse, hfuse, efuse, lock;
    uint32_t device_id;
    uint8_t identity_crc;
    uint16_t boot_enable_address;
    uint16_t factory_stub_word;
    unsigned code_bytes;
    char flash_sha256[65];
    char eeprom_sha256[65];
    unsigned flash_bytes, eeprom_bytes, boot_start, page_bytes, info_address;
    unsigned factory_stub_bytes, boot_bytes;
} mat_image;

/* These functions are read-only with respect to hardware and files. */
void mat_config_defaults(mat_config *config);
/* Change profile atomically, preserve compatible settings and derive fuses.
 * A plain ATmega8/16 requires >=4.5 V; selecting it raises a lower nominal supply
 * to 5 V. ATmega16L/A retain their distinct voltage ratings in the profile. */
int mat_config_set_mcu(mat_config *config, const char *name, mat_error *error);
/* Explicit clock whitelist and MCU speed grade; does not measure clock/power.
 * Fuse derivation additionally enforces oscillator source and voltage limits. */
int mat_clock_allowed(const char *mcu, uint32_t hz);
int mat_baud_allowed(uint32_t hz, unsigned baud);
/* Atomic clock/baud/fuse selection; preserves declared voltage and BOD. */
int mat_config_set_clock(mat_config *config, uint32_t hz, mat_error *error);
/* Select pinned DE/no-DE template metadata, preserving the stored pin. */
int mat_config_set_de_enabled(mat_config *config, int enabled, mat_error *error);
#define MAT_BOOT_REVISION_CURRENT 0
/* Reserved revision API: only CURRENT is supported; other values fail. */
int mat_config_set_boot_revision(mat_config *config, int revision, mat_error *error);
/* Validate current version/SHA only; historical revisions are rejected.
 * Kept for caller ABI compatibility: upgraded is always zero, no migration. */
int mat_config_upgrade_known_boot_metadata(mat_config *config, int *upgraded, mat_error *error);
int mat_config_parse(const char *json, size_t length, mat_config *config, mat_error *error);
int mat_config_format(const mat_config *config, char *json, size_t capacity, mat_error *error);
int mat_validate_config(const mat_config *config, int for_programming, mat_error *error);
int mat_derive_fuses(const mat_config *config, uint8_t *lfuse, uint8_t *hfuse, mat_error *error);
int mat_derive_efuse(const mat_config *config, uint8_t *efuse, mat_error *error);
typedef struct {
    unsigned boot_bytes, code_bytes;
    unsigned de_offset, led_off_offset, led_on_offset, led_ddr_offset; /* de_offset: PORT SBI, not DDR SBI */
    unsigned id_offsets[4];
    unsigned gpio_port_io[4], gpio_ddr_io[4]; /* A/B/C/D; unavailable=0xff */
    int led_enabled, de_enabled;
} mat_boot_layout;
int mat_get_boot_layout(const char *mcu, int led_enabled, mat_boot_layout *layout, mat_error *error);
int mat_get_boot_layout_ex(const char *mcu, int led_enabled, int de_enabled, mat_boot_layout *layout, mat_error *error);
int mat_get_boot_layout_revision(const char *mcu, int led_enabled, int de_enabled, int revision, mat_boot_layout *layout, mat_error *error);
int mat_generate_image(const mat_config *config, uint32_t device_id, mat_image *image, mat_error *error);
int mat_read_image_id(const mat_config *config, const uint8_t *flash, size_t length, uint32_t *device_id, mat_error *error);
uint8_t mat_crc8(const uint8_t *bytes, size_t length);
void mat_sha256_hex(const void *bytes, size_t length, char output[65]);
int mat_ihex_encode(const uint8_t *bytes, size_t length, uint32_t address,
                    char *output, size_t capacity, mat_error *error);

typedef struct {
    uint64_t slot;
    uint64_t cycle;
    uint32_t device_id;
    uint64_t wait_until_unix_ms;
} mat_identity;

/* Return 1: current slot may be reserved; 0: wait and recompute using actual UTC;
 * -1: invalid date/arithmetic. Never manufacture a future ID. */
int mat_identity_next(uint64_t now_unix_ms, int has_previous, uint64_t last_reserved_slot,
                      mat_identity *identity, mat_error *error);

#ifdef _WIN32
#include <wchar.h>
typedef int (*mat_cancel_fn)(void *context);
typedef void (*mat_progress_fn)(void *context, const wchar_t *message);

/* Machine-wide journal; all identities reserved before any destructive ISP step.
 * Durable failures consume the reserved full slot, including across ID wrap.
 * Return 1 success, 0 cancellation, -1 error. */
int mat_win_reserve_identity(mat_identity *identity, mat_cancel_fn cancelled,
                            mat_progress_fn progress, void *context, mat_error *error);
#endif

#endif
