/* GPL-3.0. Offline Guard24 WDT-off operand customizer and MCU validation.
 * No device, process, file, environment, or clock access occurs in this file.
 * Fuse basis: Atmel-2486AA-ATmega8_L, tables 4/5/12/15/82/85..88.
 */
#include "mat_boottool.h"
#include "templates.h"
#include "templates_m16.h"
#include "templates_modern.h"
#include "templates_no_de.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

static int fail(mat_error *error, const char *format, ...)
{
    va_list args;
    if (error) {
        va_start(args, format);
        (void)vsnprintf(error->message, sizeof(error->message), format, args);
        va_end(args);
    }
    return 0;
}

static void clear_error(mat_error *error)
{
    if (error) error->message[0] = '\0';
}

static int terminated(const char *value, size_t capacity)
{
    return memchr(value, '\0', capacity) != NULL;
}

static int boolean(int value) { return value == 0 || value == 1; }

const mat_mcu_profile *mat_find_mcu_profile(const char *name)
{
    static const mat_mcu_profile profiles[] = {
        {"atmega8", "m8", {0x1e,0x93,0x07}, 8192u,0x1f00u,64u,512u,0x4000u,
         MAT_BOOT_VERSION,MAT_SOURCE_SHA256,4500u,1,256u,0,0},
        {"atmega8l", "m8", {0x1e,0x93,0x07}, 8192u,0x1f00u,64u,512u,0x4000u,
         MAT_BOOT_VERSION,MAT_SOURCE_SHA256,2700u,1,256u,0,0},
        {"atmega16", "m16", {0x1e,0x94,0x03}, 16384u,0x3f00u,128u,512u,0x8000u,
         MAT_BOOT_VERSION_M16,MAT_SOURCE_SHA256_M16,4500u,0,256u,0,0},
        {"atmega16l", "m16", {0x1e,0x94,0x03}, 16384u,0x3f00u,128u,512u,0x8000u,
         MAT_BOOT_VERSION_M16,MAT_SOURCE_SHA256_M16,2700u,0,256u,0,0},
        {"atmega16a", "m16", {0x1e,0x94,0x03}, 16384u,0x3f00u,128u,512u,0x8000u,
         MAT_BOOT_VERSION_M16,MAT_SOURCE_SHA256_M16,2700u,0,256u,0,0},
        {"atmega88", "m88", {0x1e,0x93,0x0a}, 8192u,0x1f00u,64u,512u,0x8000u,
         MAT_BOOT_VERSION_MODERN,MAT_SOURCE_SHA256_MODERN,1800u,1,256u,1,7u},
        {"atmega88p", "m88p", {0x1e,0x93,0x0f}, 8192u,0x1f00u,64u,512u,0x8000u,
         MAT_BOOT_VERSION_MODERN,MAT_SOURCE_SHA256_MODERN,1800u,1,256u,1,7u},
        {"atmega168", "m168", {0x1e,0x94,0x06}, 16384u,0x3f00u,128u,512u,0x8000u,
         MAT_BOOT_VERSION_MODERN,MAT_SOURCE_SHA256_MODERN,1800u,1,256u,1,7u},
        {"atmega168p", "m168p", {0x1e,0x94,0x0b}, 16384u,0x3f00u,128u,512u,0x8000u,
         MAT_BOOT_VERSION_MODERN,MAT_SOURCE_SHA256_MODERN,1800u,1,256u,1,7u},
        {"atmega328", "m328", {0x1e,0x95,0x14}, 32768u,0x7e00u,128u,1024u,0x8000u,
         MAT_BOOT_VERSION_MODERN,MAT_SOURCE_SHA256_MODERN,1800u,1,512u,1,7u},
        {"atmega328p", "m328p", {0x1e,0x95,0x0f}, 32768u,0x7e00u,128u,1024u,0x8000u,
         MAT_BOOT_VERSION_MODERN,MAT_SOURCE_SHA256_MODERN,1800u,1,512u,1,7u},
        {"atmega328pb", "m328pb", {0x1e,0x95,0x16}, 32768u,0x7e00u,128u,1024u,0x8000u,
         MAT_BOOT_VERSION_MODERN,MAT_SOURCE_SHA256_MODERN,1800u,1,512u,1,15u}
    };
    size_t i;
    if (!name) return NULL;
    for (i=0;i<sizeof(profiles)/sizeof(profiles[0]);++i)
        if (!strcmp(name,profiles[i].name)) return &profiles[i];
    return NULL;
}

static void mode_metadata(const mat_mcu_profile *profile, int de_enabled, const char **version, const char **sha)
{
    if (de_enabled) {*version=profile->boot_version;*sha=profile->source_sha256;}
    else if (profile->has_efuse) {*version=MAT_BOOT_VERSION_NO_DE_MODERN;*sha=MAT_SOURCE_SHA256_NO_DE_MODERN;}
    else if (profile->flash_bytes==16384u) {*version=MAT_BOOT_VERSION_NO_DE_M16;*sha=MAT_SOURCE_SHA256_NO_DE_M16;}
    else {*version=MAT_BOOT_VERSION_NO_DE_M8;*sha=MAT_SOURCE_SHA256_NO_DE_M8;}
}

static int metadata_revision(const mat_config *config, const mat_mcu_profile *profile)
{
    const char *version,*sha;
    mode_metadata(profile,config->de_enabled,&version,&sha);
    if (!strcmp(config->bootloader_version,version) && !strcmp(config->template_source_sha256,sha))
        return MAT_BOOT_REVISION_CURRENT;
    return -1;
}

int mat_config_set_boot_revision(mat_config *config, int revision, mat_error *error)
{
    const mat_mcu_profile *profile;
    const char *version,*sha;
    if (!config || !terminated(config->mcu,sizeof(config->mcu)) ||
        !(profile=mat_find_mcu_profile(config->mcu)) || !boolean(config->de_enabled))
        return fail(error,"Invalid boot revision configuration.");
    if (revision!=MAT_BOOT_REVISION_CURRENT)
        return fail(error,"Only the current boot revision is supported.");
    mode_metadata(profile,config->de_enabled,&version,&sha);
    memset(config->bootloader_version,0,sizeof(config->bootloader_version));
    memset(config->template_source_sha256,0,sizeof(config->template_source_sha256));
    strcpy(config->bootloader_version,version);strcpy(config->template_source_sha256,sha);
    clear_error(error);return 1;
}

int mat_config_upgrade_known_boot_metadata(mat_config *config, int *upgraded, mat_error *error)
{
    const mat_mcu_profile *profile;
    int revision;
    if (upgraded) *upgraded=0;
    if (!config || !terminated(config->mcu,sizeof(config->mcu)) ||
        !terminated(config->bootloader_version,sizeof(config->bootloader_version)) ||
        !terminated(config->template_source_sha256,sizeof(config->template_source_sha256)) ||
        !boolean(config->de_enabled) || !(profile=mat_find_mcu_profile(config->mcu)))
        return fail(error,"Invalid boot metadata configuration.");
    revision=metadata_revision(config,profile);
    if(revision<0) {
        /* 0.8.1/0.8.2 r7 sources predate the additional 1 MHz operands.
         * Their existing clock/baud machine code is unchanged. Refresh only
         * these exact source identities; arbitrary/older boot code is refused. */
        static const char *const prior[]={
            "111728d119803084b4a8390d15d9d57266d2441f71361fa2c65e41ef07bf3c57",
            "10a05aab8ed9f9572d738b0236e4912f3065f7c26b125c84ab76d098c3c405fb",
            "87e0da108d22615b761e05d6d6d71587859665a85abc19f5d9a65816255361c8",
            "25e18bf9b2d3f9aa568c7f1e4772a026dbe6a89ecae89ba841eb7b2796ed8b96",
            "3cdad4e121506818f21c15bc471bf83ec500194879ee8ce8d50e897296a9ad34",
            "325814cd8314cba3b5c729f0b17c5b991f81a20b408bc8ccaf0132419f99b4e6"};
        const char *version,*sha;
        unsigned index=(profile->has_efuse?4u:profile->flash_bytes==16384u?2u:0u)+(config->de_enabled?0u:1u);
        mode_metadata(profile,config->de_enabled,&version,&sha);
        if(!strcmp(config->bootloader_version,version)&&!strcmp(config->template_source_sha256,prior[index])) {
            strcpy(config->template_source_sha256,sha);if(upgraded)*upgraded=1;
            clear_error(error);return 1;
        }
    }
    if (revision<0) return fail(error,"Only the current bootloader version/source SHA-256 is supported.");
    clear_error(error);return 1;
}

int mat_config_set_de_enabled(mat_config *config, int enabled, mat_error *error)
{
    const mat_mcu_profile *profile;
    const char *version,*sha;
    if (!config || !boolean(enabled) || !terminated(config->mcu,sizeof(config->mcu)) ||
        !(profile=mat_find_mcu_profile(config->mcu))) return fail(error,"Invalid DE mode or MCU.");
    mode_metadata(profile,enabled,&version,&sha);
    config->de_enabled=enabled;
    memset(config->bootloader_version,0,sizeof(config->bootloader_version));
    memset(config->template_source_sha256,0,sizeof(config->template_source_sha256));
    strcpy(config->bootloader_version,version);strcpy(config->template_source_sha256,sha);
    clear_error(error);return 1;
}

int mat_pin_allowed(const char *mcu, mat_pin pin)
{
    const mat_mcu_profile *profile = mat_find_mcu_profile(mcu);
    if (!profile) return 0;
    if (!profile->has_efuse && profile->flash_bytes == 16384u && (pin.port == 'A' || pin.port == 'B' || pin.port == 'C'))
        return pin.bit < 8u;
    if (pin.port == 'B' || pin.port == 'C') return pin.bit < 6u;
    if (pin.port == 'D') return pin.bit >= 2u && pin.bit < 8u;
    return 0;
}

static int same_pin(mat_pin left, mat_pin right)
{
    return left.port == right.port && left.bit == right.bit;
}

const char *mat_isp_pin_role(const char *mcu, mat_pin pin)
{
    /* Keep MCU-specific ISP mapping here, shared by the validator and GUI. */
    if (mat_find_mcu_profile(mcu) && (mat_find_mcu_profile(mcu)->flash_bytes == 8192u || mat_find_mcu_profile(mcu)->has_efuse) && pin.port == 'B') {
        if (pin.bit == 3u) return "MOSI";
        if (pin.bit == 4u) return "MISO";
        if (pin.bit == 5u) return "SCK";
    }
    if (mat_find_mcu_profile(mcu) && !mat_find_mcu_profile(mcu)->has_efuse && mat_find_mcu_profile(mcu)->flash_bytes == 16384u && pin.port == 'B') {
        if (pin.bit == 5u) return "MOSI";
        if (pin.bit == 6u) return "MISO";
        if (pin.bit == 7u) return "SCK";
    }
    return NULL;
}

int mat_shared_isp_required(const mat_config *config)
{
    return config && ((config->de_enabled && mat_isp_pin_role(config->mcu, config->de)) ||
        (config->led_enabled && mat_isp_pin_role(config->mcu, config->led)));
}

int mat_usbasp_port_valid(const char *port)
{
    unsigned bus = 0, address = 0;
    size_t i;
    if (!port) return 0;
    if (!strcmp(port, "usb")) return 1;
    if (strlen(port) != 11u || strncmp(port, "usb:", 4u) || port[7] != ':') return 0;
    for (i = 4u; i < 11u; ++i) {
        if (i == 7u) continue;
        if (port[i] < '0' || port[i] > '9') return 0;
        if (i < 7u) bus = bus * 10u + (unsigned)(port[i] - '0');
        else address = address * 10u + (unsigned)(port[i] - '0');
    }
    return bus <= 255u && address > 0u && address <= 255u;
}

static unsigned port_address(const mat_mcu_profile *profile, mat_pin pin)
{
    if (profile->has_efuse) {
        if (pin.port == 'B') return 5u;
        if (pin.port == 'C') return 8u;
        if (pin.port == 'D') return 11u;
        return 0xffu;
    }
    switch (pin.port) {
    case 'A': return 0x1bu;
    case 'B': return 0x18u;
    case 'C': return 0x15u;
    case 'D': return 0x12u;
    default: return 0xffu;
    }
}

int mat_clock_allowed(const char *mcu, uint32_t hz)
{
    static const uint32_t clocks[] = {1000000u,3686400u,4000000u,7372800u,8000000u,12000000u,16000000u,20000000u};
    const mat_mcu_profile *profile=mat_find_mcu_profile(mcu);
    uint32_t maximum;
    size_t index;
    if (!profile) return 0;
    maximum=(!strcmp(mcu,"atmega8l") || !strcmp(mcu,"atmega16l")) ? 8000000u :
        profile->has_efuse ? 20000000u : 16000000u;
    for (index=0;index<sizeof(clocks)/sizeof(clocks[0]);++index)
        if (hz==clocks[index]) return hz<=maximum;
    return 0;
}

int mat_baud_allowed(uint32_t hz, unsigned baud)
{
    static const unsigned rates[] = {4800u,9600u,19200u,38400u,57600u,115200u,230400u,250000u,460800u};
    size_t index;
    if (!mat_clock_allowed("atmega328p",hz)) return 0;
    for (index = 0; index < sizeof(rates) / sizeof(rates[0]); ++index)
        if (rates[index] == baud) {
            uint32_t divider=(hz+8u*baud)/(16u*baud);
            uint64_t expected=(uint64_t)16u*baud*divider;
            uint64_t delta=hz>expected?hz-expected:expected-hz;
            return divider>=1u && divider<=256u && delta*100u<=expected*2u;
        }
    return 0;
}

static int com_port(const char *port)
{
    size_t index, length = strlen(port);
    if (length < 4u || length > 8u || memcmp(port, "COM", 3u) != 0 ||
        port[3] < '1' || port[3] > '9') return 0;
    for (index = 4u; index < length; ++index)
        if (port[index] < '0' || port[index] > '9') return 0;
    return 1;
}

int mat_derive_fuses(const mat_config *config, uint8_t *lfuse,
                     uint8_t *hfuse, mat_error *error)
{
    unsigned low, high, oscillator_hz;
    const mat_mcu_profile *profile;
    clear_error(error);
    if (!config || !lfuse || !hfuse) return fail(error, "Null fuse derivation argument.");
    if (!terminated(config->mcu, sizeof(config->mcu)) || !(profile = mat_find_mcu_profile(config->mcu)))
        return fail(error, "Unsupported MCU profile.");
    if (!terminated(config->clock_type, sizeof(config->clock_type)) ||
        !terminated(config->clock_startup, sizeof(config->clock_startup)))
        return fail(error, "Clock strings must be NUL-terminated.");
    if (!mat_clock_allowed(config->mcu,config->cpu_hz))
        return fail(error, "Unsupported CPU clock for this MCU grade; choose a listed frequency within its speed limit.");
    if(config->clock_divider!=1u && !(config->clock_divider==8u&&profile->has_efuse&&config->cpu_hz==1000000u))
        return fail(error,"Clock divider must be 1, or 8 for a modern 8 MHz source / 1 MHz CPU.");
    oscillator_hz=config->cpu_hz*config->clock_divider;
    if (profile->has_efuse && config->supply_mv < 2700u && config->cpu_hz > 4000000u)
        return fail(error,"Below 2.7 V, the CPU clock must be at most 4 MHz.");
    if (!strcmp(config->clock_type,"internal_rc") && (profile->has_efuse ? oscillator_hz!=8000000u : (config->cpu_hz!=1000000u&&config->cpu_hz!=8000000u)))
        return fail(error,"Internal RC supports 1 or 8 MHz CPU; modern 1 MHz requires divider 8.");
    if (profile->has_efuse && config->supply_mv<2700u && config->crystal_full_swing)
        return fail(error,"Full-swing crystal mode requires at least 2.7 V.");
    if (config->cpu_hz > 8000000u && config->supply_mv < 4500u)
        return fail(error, "Clocks above 8 MHz require a declared nominal supply of at least 4500 mV; voltage is not measured.");
    if (!boolean(config->crystal_full_swing) || !boolean(config->eesave))
        return fail(error, "Clock full_swing and EESAVE must be booleans.");
    if (!strcmp(profile->name,"atmega328pb") && config->crystal_full_swing)
        return fail(error, "ATmega328PB has no full-swing crystal oscillator; select low-power crystal mode.");
    if (config->supply_mv < profile->minimum_supply_mv || config->supply_mv > 5500u)
        return fail(error, "%s nominal supply must be in %u..5500 mV; signature cannot identify voltage grade.", profile->name, profile->minimum_supply_mv);
    if (profile->has_efuse) {
        unsigned bod;
        if (config->bod_mv != 0u && config->bod_mv != 2700u && config->bod_mv != 4300u)
            return fail(error, "Modern BOD must be disabled (0), 2700, or 4300 mV.");
        if ((config->bod_mv == 2700u && config->supply_mv < 3000u) ||
            (config->bod_mv == 4300u && config->supply_mv < 4600u))
            return fail(error, "Nominal supply needs BOD margin: >=3000 mV for BOD2700, >=4600 mV for BOD4300.");
        if (!strcmp(config->clock_type, "external_crystal")) {
            if (strcmp(config->clock_startup,"16k_65ms")) return fail(error,"external_crystal requires startup preset 16k_65ms.");
            if (oscillator_hz>16000000u && !config->crystal_full_swing)
                return fail(error,"Low-power crystal oscillator supports at most 16 MHz; ATmega328PB at 20 MHz requires external_clock.");
            /* DS40002061 / DS40001906: CKSEL[3:1] 110 for 3..8 MHz,
             * 111 for 8..16 MHz; full-swing 011 supports up to 20 MHz. */
            low = config->crystal_full_swing ? 0xf7u : oscillator_hz<3000000u ? 0xfbu : oscillator_hz<8000000u ? 0xfdu : 0xffu;
        } else if (!strcmp(config->clock_type,"external_clock")) {
            if (strcmp(config->clock_startup,"6ck_65ms") || config->crystal_full_swing)
                return fail(error,"external_clock requires 6ck_65ms and full_swing=false.");
            low = 0xe0u;
        } else if (!strcmp(config->clock_type,"internal_rc")) {
            if (strcmp(config->clock_startup,"6ck_65ms") || config->crystal_full_swing)
                return fail(error,"internal_rc requires 6ck_65ms and full_swing=false.");
            /* CKSEL=0010, SUT=10; CKDIV8 and CKOUT unprogrammed. */
            low=0xe2u;
        } else return fail(error,"Clock type must be internal_rc, external_crystal or external_clock.");
        if(config->clock_divider==8u)low&=0x7fu; /* CKDIV8 programmed */
        bod = config->bod_mv == 0u ? 7u : config->bod_mv == 2700u ? 5u : 4u;
        /* RSTDISBL/DWEN off, SPI enabled, WDTON unprogrammed. 88/168 keep
         * BOD in HF and BOOTSZ/BOOTRST in EF; 328 reverses those groups. */
        high = 0xd0u | (config->eesave ? 0u : 8u) | (profile->flash_bytes == 32768u ? 6u : bod);
        *lfuse = (uint8_t)low; *hfuse = (uint8_t)high;
        return 1;
    }
    if (config->bod_mv != 0u && config->bod_mv != 2700u && config->bod_mv != 4000u)
        return fail(error, "BOD must be disabled (0), 2700, or 4000 mV.");
    /* Explicit conservative tool policy, NOT an electrical guarantee:
     * max BOD thresholds 2.9/4.5 V (table 15) plus 100 mV nominal margin.
     * Supply tolerance, ripple, hysteresis, programmer levels still need
     * independent hardware confirmation; no voltage is measured here.
     */
    if ((config->bod_mv == 2700u && config->supply_mv < 3000u) ||
        (config->bod_mv == 4000u && config->supply_mv < 4600u))
        return fail(error, "Nominal supply needs BOD margin: >=3000 mV for BOD2700, >=4600 mV for BOD4000.");
    if (strcmp(config->clock_type, "external_crystal") == 0) {
        if (strcmp(config->clock_startup, "16k_65ms") != 0)
            return fail(error, "external_crystal requires startup preset 16k_65ms.");
        if (config->cpu_hz>8000000u && !config->crystal_full_swing)
            return fail(error,"Classic ATmega crystals above 8 MHz require full_swing=true (CKOPT=0).");
        /* CKSEL3:1=111 (3..8 MHz), CKSEL0=1, SUT=11. */
        low = !config->crystal_full_swing&&oscillator_hz<3000000u ? 0x3du : 0x3fu;
    } else if (strcmp(config->clock_type, "external_clock") == 0) {
        if (strcmp(config->clock_startup, "6ck_65ms") != 0)
            return fail(error, "external_clock requires startup preset 6ck_65ms.");
        if (config->crystal_full_swing)
            return fail(error, "external_clock requires full_swing=false; CKOPT has different capacitor semantics.");
        /* CKSEL=0000, SUT=10. CKOPT remains unprogrammed. */
        low = 0x20u;
    } else if (!strcmp(config->clock_type,"internal_rc")) {
        if (strcmp(config->clock_startup,"6ck_65ms") || config->crystal_full_swing)
            return fail(error,"internal_rc requires 6ck_65ms and full_swing=false.");
        /* ATmega8/16: CKSEL=0100 selects 8 MHz, SUT=10. */
        low=config->cpu_hz==1000000u?0x21u:0x24u;
    } else {
        return fail(error, "Clock type must be internal_rc, external_crystal or external_clock.");
    }
    /* BODLEVEL=1 selects nominal 2.7 V; BODEN=0 enables BOD. */
    if (config->bod_mv == 0u) low |= 0xc0u;
    else if (config->bod_mv == 2700u) low |= 0x80u;
    /* ATmega8: RSTDISBL=1, WDTON=1, SPIEN=0, BOOTSZ=11, BOOTRST=0.
     * CKOPT=0 only for the explicitly requested full-swing crystal mode.
     */
    /* ATmega16/L/A has OCDEN/JTAGEN in bits7/6, not RSTDISBL/WDTON.
     * Both debug interfaces are disabled; software enables WDE at boot entry. */
    high = 0xc6u;
    if (!config->crystal_full_swing) high |= 0x10u;
    if (!config->eesave) high |= 0x08u;
    *lfuse = (uint8_t)low;
    *hfuse = (uint8_t)high;
    return 1;
}

int mat_derive_efuse(const mat_config *config, uint8_t *efuse, mat_error *error)
{
    const mat_mcu_profile *profile;
    uint8_t low, high;
    if (!efuse || !mat_derive_fuses(config,&low,&high,error)) return 0;
    profile=mat_find_mcu_profile(config->mcu);
    *efuse = !profile->has_efuse ? 0xffu : profile->flash_bytes != 32768u ? 0xfeu :
        (uint8_t)((!strcmp(profile->name,"atmega328pb") ? 0xf0u : 0xf8u) |
                  (config->bod_mv == 0u ? 7u : config->bod_mv == 2700u ? 5u : 4u));
    /* PB CFD bit3 is active high: program it to 0 to disable clock-failure
     * fallback, keeping the configured UART clock deterministic (DS40001906). */
    return 1;
}

int mat_validate_config(const mat_config *config, int for_programming, mat_error *error)
{
    uint8_t low, high, extended;
    const mat_mcu_profile *profile;
    clear_error(error);
    if (!config) return fail(error, "Null configuration.");
    if (!boolean(for_programming)) return fail(error, "for_programming must be 0 or 1.");
#define CHECK_STRING(member) \
    do { if (!terminated(config->member, sizeof(config->member))) \
        return fail(error, "Configuration string %s is not terminated.", #member); } while (0)
    CHECK_STRING(profile_name);
    CHECK_STRING(mcu);
    CHECK_STRING(bootloader_version);
    CHECK_STRING(template_source_sha256);
    CHECK_STRING(clock_type);
    CHECK_STRING(clock_startup);
    CHECK_STRING(programmer);
    CHECK_STRING(programmer_port);
    CHECK_STRING(arduino_variant);
    CHECK_STRING(usbasp_sck_mode);
#undef CHECK_STRING
    if (config->schema_version != MAT_CONFIG_VERSION)
        return fail(error, "Unsupported configuration schema version.");
    if (!config->profile_name[0]) return fail(error, "Profile name must not be empty.");
    profile = mat_find_mcu_profile(config->mcu);
    if (!profile)
        return fail(error, "Unsupported MCU; choose a bundled ATmega8/8L/16/88/168/328 profile.");
    if (!boolean(config->de_enabled)) return fail(error,"DE enabled must be 0 or 1.");
    if (metadata_revision(config,profile)<0)
        return fail(error, "Exact bootloader version and source SHA-256 must match the bundled guard24 profile.");
    if (!boolean(config->led_enabled) || !boolean(config->board_confirmed) ||
        !boolean(config->shared_isp_pins_confirmed) ||
        !boolean(config->arduino_autoreset_disabled))
        return fail(error, "Configuration boolean is not 0 or 1.");
    if (!mat_derive_fuses(config, &low, &high, error)) return 0;
    if (config->lfuse > 255u || config->hfuse > 255u || config->efuse > 255u || config->lock > 255u)
        return fail(error, "Fuse and lock values must be bytes.");
    if (config->lfuse != low || config->hfuse != high)
        return fail(error, "Raw fuse values disagree with clock/BOD/EESAVE: expected LF=%02X HF=%02X.", low, high);
    if (!mat_derive_efuse(config, &extended, error)) return 0;
    if (config->efuse != extended) return fail(error,"Raw extended fuse disagrees with boot/BOD policy: expected EF=%02X.",extended);
    if (config->lock != 0xefu)
        return fail(error, "Lock must be EF: boot SPM protected, reads and ISP open.");
    if (!mat_baud_allowed(config->cpu_hz,config->rs485_baud))
        return fail(error, "UART baud needs a normal-speed divisor with at most 2 percent error (UBRR 0..255); U2X is not supported.");
    if (!config->de_enabled && (config->de.port < 'A' || config->de.port > 'D' || config->de.bit > 7u))
        return fail(error,"Stored unused DE pin must still have port A..D and bit 0..7.");
    if ((config->de_enabled && !mat_pin_allowed(config->mcu, config->de)) || !mat_pin_allowed(config->mcu, config->led))
        return fail(error, "GPIO is not available on this MCU profile; UART/reset/oscillator pins are reserved.");
    if (config->led_active_level > 1u)
        return fail(error, "LED active level must be 0 or 1.");
    if (config->de_enabled && config->led_enabled && same_pin(config->de, config->led))
        return fail(error, "Independent LED and DE/RE cannot use the same GPIO.");
    if (config->bus_address > 255u)
        return fail(error, "EEPROM[0] bus address must be a byte.");
    if (strcmp(config->programmer, "usbasp") != 0 &&
        strcmp(config->programmer, "arduino_as_isp") != 0 &&
        strcmp(config->programmer, "stk500v2") != 0 && strcmp(config->programmer, "stk500v1") != 0)
        return fail(error, "Programmer must be usbasp, stk500v2, stk500v1 or arduino_as_isp.");
    if (config->isp_sck_hz < 1000u || config->isp_sck_hz > 1500000u)
        return fail(error, "Requested ISP SCK must be 1000..1500000 Hz.");
    if (strcmp(config->usbasp_sck_mode, "auto") &&
        strcmp(config->usbasp_sck_mode, "software") &&
        strcmp(config->usbasp_sck_mode, "legacy"))
        return fail(error, "USBasp SCK mode must be auto, software, or legacy.");
    if (config->programmer_baud < 1200u || config->programmer_baud > 1000000u)
        return fail(error, "Programmer serial baud must be 1200..1000000.");
    if (strcmp(config->arduino_variant, "classic") != 0 &&
        strcmp(config->arduino_variant, "native_usb") != 0)
        return fail(error, "Arduino variant must be classic or native_usb.");
    if (strcmp(config->programmer, "arduino_as_isp") == 0 &&
        strcmp(config->arduino_variant, "native_usb") == 0 &&
        config->programmer_baud == 1200u)
        return fail(error, "Native-USB Arduino as ISP cannot use 1200 baud: it may trigger programmer reset (1200-baud touch).");
    if (strcmp(config->programmer, "usbasp") == 0) {
        if (!mat_usbasp_port_valid(config->programmer_port))
            return fail(error, "USBasp port must be usb or an exact usb:BBB:DDD bus/device selector.");
    } else if (!com_port(config->programmer_port)) {
        return fail(error, "Arduino ISP port must be COM followed by 1..5 digits, without a leading zero.");
    }
    if (for_programming) {
        if (mat_shared_isp_required(config) &&
            !config->shared_isp_pins_confirmed)
            return fail(error, "Selected GPIO shares ISP: explicitly confirm safe LED/DE electrical loading and bus isolation.");
        if (strcmp(config->programmer, "arduino_as_isp") == 0 &&
            strcmp(config->arduino_variant, "classic") == 0 &&
            !config->arduino_autoreset_disabled)
            return fail(error, "Classic Arduino as ISP requires confirmed programmer auto-reset suppression.");
    }
    return 1;
}

uint8_t mat_crc8(const uint8_t *bytes, size_t length)
{
    uint8_t crc = 0;
    size_t index;
    unsigned bit;
    if (!bytes && length) return 0;
    for (index = 0; index < length; ++index) {
        crc ^= bytes[index];
        for (bit = 0; bit < 8u; ++bit)
            crc = (uint8_t)((crc & 0x80u) ? ((unsigned)crc << 1) ^ 0x07u : (unsigned)crc << 1);
    }
    return crc;
}

static uint16_t read_word(const uint8_t *bytes, unsigned offset)
{
    return (uint16_t)((unsigned)bytes[offset] | ((unsigned)bytes[offset + 1u] << 8));
}

static void write_word(uint8_t *bytes, unsigned offset, uint16_t word)
{
    bytes[offset] = (uint8_t)word;
    bytes[offset + 1u] = (uint8_t)(word >> 8);
}

static uint16_t immediate_word(uint16_t opcode_register, unsigned immediate)
{
    return (uint16_t)(opcode_register | ((immediate & 0xf0u) << 4) | (immediate & 0x0fu));
}

static unsigned immediate_value(uint16_t word)
{
    return (word & 0x0fu) | ((word >> 4) & 0xf0u);
}

static uint16_t bit_word(unsigned set, unsigned address, unsigned bit)
{
    return (uint16_t)((set ? 0x9a00u : 0x9800u) | (address << 3) | bit);
}

/* Return opcode/register-immediate patches only. Each word is checked
 * against the exact pinned word AND the AVR opcode mask before replacement.
 * allowed_bits is independently audited after all changes are complete.
 */
static int patch_word(uint8_t *output, uint16_t allowed_bits[MAT_MAX_BOOT_BYTES / 2u],
                      const mat_firmware_template *source, unsigned boot_bytes, unsigned offset,
                      uint16_t expected, uint16_t mask, uint16_t opcode,
                      uint16_t replacement, uint16_t change_mask, mat_error *error)
{
    uint16_t old;
    if ((offset & 1u) || offset + 1u >= boot_bytes || allowed_bits[offset / 2u])
        return fail(error, "Invalid or overlapping firmware operand patch site.");
    old = read_word(output, offset);
    if (old != expected || read_word(source->bytes, offset) != expected ||
        (old & mask) != opcode || ((old ^ replacement) & (uint16_t)~change_mask))
        return fail(error, "Pinned firmware opcode mismatch at boot+%02X.", offset);
    allowed_bits[offset / 2u] = change_mask;
    write_word(output, offset, replacement);
    return 1;
}

static const mat_firmware_template *template_for(const mat_config *config,
                                                const mat_mcu_profile *profile)
{
    if (!config->de_enabled) {
        if (profile->has_efuse) {
            if(profile->flash_bytes==8192u) return config->led_enabled ? &mat_template_no_de_m88_led : &mat_template_no_de_m88_none;
            if(profile->flash_bytes==16384u) return config->led_enabled ? &mat_template_no_de_m168_led : &mat_template_no_de_m168_none;
            return config->led_enabled ? &mat_template_no_de_m328_led : &mat_template_no_de_m328_none;
        }
        if(profile->flash_bytes==16384u) return config->led_enabled ? &mat_template_no_de_m16_led : &mat_template_no_de_m16_none;
        return config->led_enabled ? &mat_template_no_de_m8_led : &mat_template_no_de_m8_none;
    }
    if (profile->has_efuse) {
        if (profile->flash_bytes == 8192u) return config->led_enabled ? &mat_template_m88_led : &mat_template_m88_none;
        if (profile->flash_bytes == 16384u) return config->led_enabled ? &mat_template_m168_led : &mat_template_m168_none;
        return config->led_enabled ? &mat_template_m328_led : &mat_template_m328_none;
    }
    if (profile->flash_bytes == 16384u)
        return config->led_enabled ? &mat_template_m16_led : &mat_template_m16_none;
    return config->led_enabled ? &mat_template_led : &mat_template_none;
}

int mat_get_boot_layout_revision(const char *mcu, int led_enabled, int de_enabled, int revision, mat_boot_layout *layout, mat_error *error)
{
    mat_config config;
    const mat_mcu_profile *profile=mat_find_mcu_profile(mcu);
    const mat_firmware_template *source;
    unsigned i;
    if (!profile || !layout || !boolean(led_enabled) || !boolean(de_enabled)) return fail(error,"Invalid boot layout request.");
    memset(&config,0,sizeof(config));config.led_enabled=led_enabled;config.de_enabled=de_enabled;
    strcpy(config.mcu,mcu);
    if (!mat_config_set_boot_revision(&config,revision,error)) return 0;
    source=template_for(&config,profile);
    memset(layout,0,sizeof(*layout));
    layout->boot_bytes=profile->boot_bytes;layout->code_bytes=source->code_bytes;
    layout->de_offset=source->de_offsets[1];
    layout->led_off_offset=source->led_offsets[0];layout->led_on_offset=source->led_offsets[1];layout->led_ddr_offset=source->led_offsets[2];
    for(i=0;i<4u;++i) layout->id_offsets[i]=source->id_offsets[i];
    for(i=0;i<4u;++i) {
        mat_pin pin={(char)('A'+i),0};
        layout->gpio_port_io[i]=(profile->has_efuse && i==0) ? 0xffu : port_address(profile,pin);
        layout->gpio_ddr_io[i]=layout->gpio_port_io[i]==0xffu ? 0xffu : layout->gpio_port_io[i]-1u;
    }
    layout->led_enabled=led_enabled;layout->de_enabled=de_enabled;clear_error(error);return 1;
}

int mat_get_boot_layout_ex(const char *mcu, int led_enabled, int de_enabled, mat_boot_layout *layout, mat_error *error)
{
    return mat_get_boot_layout_revision(mcu,led_enabled,de_enabled,MAT_BOOT_REVISION_CURRENT,layout,error);
}

int mat_get_boot_layout(const char *mcu, int led_enabled, mat_boot_layout *layout, mat_error *error)
{
    return mat_get_boot_layout_ex(mcu,led_enabled,1,layout,error);
}

int mat_read_image_id(const mat_config *config, const uint8_t *flash, size_t length,
                      uint32_t *device_id, mat_error *error)
{
    const mat_firmware_template *source;
    const mat_mcu_profile *profile;
    const uint8_t *boot;
    uint8_t bytes[4];
    uint32_t id;
    unsigned i;
    if (!mat_validate_config(config, 0, error)) return 0;
    profile = mat_find_mcu_profile(config->mcu);
    if (!flash || !device_id || length != profile->flash_bytes)
        return fail(error, "A complete Flash readback is required to read the device ID.");
    source = template_for(config, profile);
    boot = flash + profile->boot_start;
    for (i = source->code_bytes; i < profile->boot_bytes; ++i)
        if (boot[i] != 0xffu)
            return fail(error, "Bootloader padding does not match the selected MCU profile; cannot read its ID.");
    for (i = 0; i < 4u; ++i) {
        uint16_t word = read_word(boot, source->id_offsets[i]);
        if ((word & 0xf0f0u) != (source->id_words[i] & 0xf0f0u))
            return fail(error, "Bootloader ID instruction/layout does not match this profile.");
        bytes[i] = (uint8_t)immediate_value(word);
    }
    id = (uint32_t)bytes[0] | ((uint32_t)bytes[1] << 8) | ((uint32_t)bytes[2] << 16);
    if (!id || id >= 0xffffffu || mat_crc8(bytes, 3u) != bytes[3])
        return fail(error, "Bootloader ID is reserved or its CRC is invalid.");
    *device_id = id;
    /* This decodes identity only. The caller must still compare every Flash,
     * EEPROM and fuse/lock byte with the regenerated exact factory image. */
    return 1;
}

int mat_generate_image(const mat_config *config, uint32_t device_id,
                        mat_image *image, mat_error *error)
{
    uint16_t de_old[3];
    unsigned default_port;
    const mat_firmware_template *source;
    const mat_mcu_profile *profile;
    mat_image result;
    uint8_t *boot;
    uint8_t identity[4], normalized[MAT_MAX_BOOT_BYTES];
    uint16_t changed[MAT_MAX_BOOT_BYTES / 2u] = {0};
    char digest[65];
    unsigned index, port, divisor;
    int displacement;
    clear_error(error);
    if (!image) return fail(error, "Null generated-image destination.");
    if (!mat_validate_config(config, 0, error)) return 0;
    profile = mat_find_mcu_profile(config->mcu);
    if (device_id == 0u || device_id >= 0xffffffu)
        return fail(error, "Device ID must be 000001..FFFFFE; 000000 and FFFFFF are reserved.");
    source = template_for(config, profile);
    mat_sha256_hex(source->bytes, profile->boot_bytes, digest);
    if (strcmp(digest, source->sha256) != 0)
        return fail(error, "Embedded boot template SHA-256 mismatch.");
    if (!source->code_bytes || source->code_bytes > 256u || (source->code_bytes & 1u) ||
        source->boot_enable < profile->boot_start ||
        source->boot_enable >= profile->boot_start + source->code_bytes)
        return fail(error, "Embedded WDT-off layout is outside the 256-byte code budget.");
    if ((source->wait_offset & 1u) || (source->break_offset & 1u) ||
        source->wait_offset + (profile->has_efuse ? 4u : 2u) > source->code_bytes ||
        source->break_offset + 2u > source->code_bytes)
        return fail(error, "Embedded timing operands are outside the boot code.");
    if (!profile->has_efuse &&
        (read_word(source->bytes, source->boot_enable - profile->boot_start) != 0xbf2du ||
         read_word(source->bytes, source->boot_enable - profile->boot_start + 8u) != 0x95a8u))
        return fail(error, "Embedded initial-window/hold-BREAK contract mismatch.");
    memset(&result, 0, sizeof(result));
    memset(result.flash, 0xff, sizeof(result.flash));
    memset(result.eeprom, 0xff, sizeof(result.eeprom));
    result.flash_bytes = profile->flash_bytes;
    result.eeprom_bytes = profile->eeprom_bytes;
    result.boot_start = profile->boot_start;
    result.page_bytes = profile->page_bytes;
    result.info_address = profile->info_address;
    result.boot_bytes = profile->boot_bytes;
    boot = result.flash + profile->boot_start;
    memcpy(boot, source->bytes, profile->boot_bytes);
    default_port=profile->has_efuse ? 11u : 18u;
    de_old[0]=bit_word(1u,default_port-1u,2u);de_old[1]=bit_word(1u,default_port,2u);de_old[2]=bit_word(0u,default_port,2u);
    identity[0] = (uint8_t)device_id;
    identity[1] = (uint8_t)(device_id >> 8);
    identity[2] = (uint8_t)(device_id >> 16);
    identity[3] = mat_crc8(identity, 3u);
    for (index = 0; index < 4u; ++index) {
        unsigned opcode = source->id_words[index] & 0xf0f0u;
        if (!patch_word(boot, changed, source, profile->boot_bytes, source->id_offsets[index], source->id_words[index],
                        0xf0f0u, opcode, immediate_word(opcode, identity[index]),
                        0x0f0fu, error)) return 0;
    }
    divisor = (config->cpu_hz + 8u * config->rs485_baud) / (16u * config->rs485_baud) - 1u;
    if (divisor > 255u || !mat_baud_allowed(config->cpu_hz,config->rs485_baud))
        return fail(error, "Normal-UART divider exceeds the 2 percent baud error limit.");
    if (!patch_word(boot, changed, source, profile->boot_bytes, source->baud_offset, 0xe083u, 0xf0f0u, 0xe080u,
                    immediate_word(0xe080u, divisor), 0x0f0fu, error)) return 0;
    if (!profile->has_efuse) {
        unsigned ticks = (config->cpu_hz * 25u + 1791999u) / 1792000u;
        if (ticks > 255u) ticks = 255u;
        if (!patch_word(boot, changed, source, profile->boot_bytes, source->wait_offset,
                        0xe6b7u, 0xf0f0u, 0xe0b0u, immediate_word(0xe0b0u,ticks),
                        0x0f0fu,error)) return 0;
    }
    if(profile->has_efuse&&config->cpu_hz==1000000u) {
        unsigned branch=read_word(source->bytes,source->wait_offset+2u);
        if(!patch_word(boot,changed,source,profile->boot_bytes,source->wait_offset,
                       0x9711u,0xff30u,0x9710u,0x9718u,0x00cfu,error) ||
           !patch_word(boot,changed,source,profile->boot_bytes,source->wait_offset+2u,
                       branch,0xfc07u,0xf001u,branch&~1u,1u,error))return 0;
    }
    {
        unsigned decrement=config->cpu_hz==1000000u?8u:profile->has_efuse&&config->cpu_hz>16000000u?3u:4u;
        if (!patch_word(boot, changed, source, profile->boot_bytes, source->break_offset,
                        0x9734u, 0xff30u, 0x9730u, 0x9730u | decrement,
                        0x00cfu,error)) return 0;
    }
    port = port_address(profile, config->de);
    for (index = 0; config->de_enabled && index < 3u; ++index) {
        unsigned address = index == 0u ? port - 1u : port;
        unsigned set = index != 2u;
        if (!patch_word(boot, changed, source, profile->boot_bytes, source->de_offsets[index], de_old[index],
                        0xff00u, set ? 0x9a00u : 0x9800u,
                        bit_word(set, address, config->de.bit), 0x00ffu, error)) return 0;
    }
    if (config->led_enabled) {
        port = port_address(profile, config->led);
        if (!patch_word(boot, changed, source, profile->boot_bytes, source->led_offsets[0], bit_word(0u,default_port,3u), 0xfd00u, 0x9800u,
                        bit_word(!config->led_active_level, port, config->led.bit), 0x02ffu, error) ||
            !patch_word(boot, changed, source, profile->boot_bytes, source->led_offsets[1], bit_word(1u,default_port,3u), 0xfd00u, 0x9800u,
                        bit_word(config->led_active_level, port, config->led.bit), 0x02ffu, error) ||
            !patch_word(boot, changed, source, profile->boot_bytes, source->led_offsets[2], bit_word(1u,default_port-1u,3u), 0xff00u, 0x9a00u,
                        bit_word(1u, port - 1u, config->led.bit), 0x00ffu, error)) return 0;
    }
    /* Independently restrict every changed bit, restore only authorized words,
     * then hash the whole image back to the pinned current provenance checksum.
     */
    memcpy(normalized, boot, profile->boot_bytes);
    for (index = 0; index < profile->boot_bytes; index += 2u) {
        uint16_t before = read_word(source->bytes, index), after = read_word(boot, index);
        if (((before ^ after) & (uint16_t)~changed[index / 2u]) != 0u)
            return fail(error, "Unexpected firmware bit modification at boot+%02X.", index);
        if (changed[index / 2u]) write_word(normalized, index, before);
    }
    mat_sha256_hex(normalized, profile->boot_bytes, digest);
    if (strcmp(digest, source->sha256) != 0)
        return fail(error, "Post-patch normalized template integrity check failed.");
    for (index = 0; index < 4u; ++index)
        if (immediate_value(read_word(boot, source->id_offsets[index])) != identity[index])
            return fail(error, "Post-patch identity decode failed.");
    if (immediate_value(read_word(boot, source->baud_offset)) != divisor)
        return fail(error, "Post-patch baud decode failed.");
    for (index = 0; config->de_enabled && index < 3u; ++index) {
        uint16_t word = read_word(boot, source->de_offsets[index]);
        unsigned wanted_port = port_address(profile, config->de) - (index == 0u ? 1u : 0u);
        if ((word & 0xff00u) != (index == 2u ? 0x9800u : 0x9a00u) ||
            ((word >> 3) & 31u) != wanted_port || (word & 7u) != config->de.bit)
            return fail(error, "Post-patch DE instruction decode failed.");
    }
    if (config->led_enabled) {
        for (index = 0; index < 3u; ++index) {
            uint16_t word = read_word(boot, source->led_offsets[index]);
            unsigned wanted_set = index == 2u ? 1u : (index == 0u ? !config->led_active_level : config->led_active_level);
            unsigned wanted_port = port_address(profile, config->led) - (index == 2u ? 1u : 0u);
            if ((word & 0xff00u) != (wanted_set ? 0x9a00u : 0x9800u) ||
                ((word >> 3) & 31u) != wanted_port || (word & 7u) != config->led.bit)
                return fail(error, "Post-patch LED instruction decode failed.");
        }
    }
    for (index = source->code_bytes; index < profile->boot_bytes; ++index)
        if (boot[index] != 0xffu) return fail(error, "Unused boot padding was modified.");
    /* ATmega8 has a 12-bit WORD PC. A one-word factory trampoline at word 0
     * wraps to this exact private entry point. It is not a general app API.
     * The target is taken from the current GNU-generated template symbols.
     */
    if (profile->flash_bytes == 8192u) {
        displacement = (int)(source->boot_enable / 2u) - 1 - 4096;
        if (displacement < -2048 || displacement > 2047 || (source->boot_enable & 1u))
            return fail(error, "Factory trampoline target is not an ATmega8 RJMP.");
        result.factory_stub_word = (uint16_t)(0xc000u | ((unsigned)displacement & 0x0fffu));
        if (((1u + ((unsigned)displacement & 0x0fffu)) & 0x0fffu) * 2u != source->boot_enable)
            return fail(error, "Factory trampoline wrap check failed.");
        result.factory_stub_bytes = 2u;
        write_word(result.flash, 0u, result.factory_stub_word);
    } else {
        /* ATmega16 implements the absolute two-word JMP instruction. Keep the
         * factory application trampoline independent of PC-wrap assumptions. */
        result.factory_stub_word = 0x940cu;
        result.factory_stub_bytes = 4u;
        write_word(result.flash, 0u, 0x940cu);
        write_word(result.flash, 2u, (uint16_t)(source->boot_enable / 2u));
    }
    result.eeprom[0] = (uint8_t)config->bus_address;
    result.lfuse = (uint8_t)config->lfuse;
    result.hfuse = (uint8_t)config->hfuse;
    result.efuse = (uint8_t)config->efuse;
    result.lock = (uint8_t)config->lock;
    result.device_id = device_id;
    result.identity_crc = identity[3];
    result.boot_enable_address = source->boot_enable;
    result.code_bytes = source->code_bytes;
    mat_sha256_hex(result.flash, result.flash_bytes, result.flash_sha256);
    mat_sha256_hex(result.eeprom, result.eeprom_bytes, result.eeprom_sha256);
    *image = result;
    return 1;
}
