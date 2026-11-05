/* Native, hardware-free tests of the public generator/validator API. */
#include "mat_boottool.h"
#include "../src/templates.h"

#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned image_cases, validation_cases;

#define CHECK(condition) do { if (!(condition)) { \
    fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #condition); exit(1); \
} } while (0)

static uint16_t word_at(const uint8_t *data, unsigned offset)
{
    return (uint16_t)((unsigned)data[offset] + (unsigned)data[offset + 1u] * 256u);
}

static unsigned immediate(uint16_t word)
{
    return ((word & 0x0f00u) / 16u) + (word & 15u);
}

static unsigned port_io(char port)
{
    return port == 'B' ? 24u : port == 'C' ? 21u : 18u;
}

/* Bit-serial reference, intentionally not the implementation's byte-XOR loop. */
static uint8_t crc_reference(const uint8_t *input, size_t length)
{
    unsigned crc = 0, bit, mix;
    size_t index;
    for (index = 0; index < length; ++index) {
        for (bit = 0; bit < 8u; ++bit) {
            mix = ((crc >> 7) ^ (input[index] >> (7u - bit))) & 1u;
            crc = (crc * 2u) & 255u;
            if (mix) crc ^= 7u;
        }
    }
    return (uint8_t)crc;
}

static void bit_instruction(const uint8_t *boot, unsigned offset,
                             unsigned set, unsigned address, unsigned bit)
{
    uint16_t word = word_at(boot, offset);
    CHECK((word & 0xff00u) == (set ? 0x9a00u : 0x9800u));
    CHECK(((word >> 3) & 31u) == address);
    CHECK((word & 7u) == bit);
}

static void check_image(const mat_config *config, uint32_t id, const mat_image *image)
{
    const uint8_t *boot = image->flash + MAT_BOOT_START;
    const uint8_t *base = config->led_enabled ? mat_template_led_bytes : mat_template_none_bytes;
    const char *base_hash = config->led_enabled ? mat_template_led.sha256 : mat_template_none.sha256;
    unsigned id0 = config->led_enabled ? 0x54u : 0x52u;
    unsigned crc_offset = config->led_enabled ? 0x68u : 0x66u;
    unsigned baud_offset = config->led_enabled ? 0x38u : 0x36u;
    unsigned hold_offset = config->led_enabled ? 0x40u : 0x3eu;
    unsigned de_on = config->led_enabled ? 0xd4u : 0xceu;
    unsigned de_off = config->led_enabled ? 0xdeu : 0xd8u;
    unsigned index, divisor = 7372800u / 16u / config->rs485_baud - 1u;
    uint16_t allowed[128] = {0};
    uint8_t normalized[256], identity[3];
    char digest[65];
    identity[0] = (uint8_t)id;
    identity[1] = (uint8_t)(id >> 8);
    identity[2] = (uint8_t)(id >> 16);
    CHECK(image->device_id == id);
    CHECK(image->identity_crc == crc_reference(identity, sizeof(identity)));
    CHECK(image->code_bytes == (config->led_enabled ? 250u : 244u));
    CHECK(image->boot_enable_address == (config->led_enabled ? 0x1f36u : 0x1f34u));
    CHECK(image->factory_stub_word == (config->led_enabled ? 0xcf9au : 0xcf99u));
    CHECK(word_at(image->flash, 0) == image->factory_stub_word);
    CHECK((((unsigned)image->factory_stub_word + 1u) & 0xfffu) * 2u == image->boot_enable_address);
    CHECK(word_at(boot, image->boot_enable_address - MAT_BOOT_START) == 0xbf2du);
    /* r2's sole instruction exchange is independently checked as raw words:
     * unconditional reset-to-detector branch, new wait WDR, preserved PARK WDR.
     * Both EEWE=0 and RX HIGH are still required; RJMP returns to the WDR. */
    CHECK(word_at(boot, 0x20u) == (config->led_enabled ? 0xc004u : 0xc003u));
    CHECK(word_at(boot, hold_offset) == 0x95a8u);
    CHECK(word_at(boot, hold_offset + 2u) == 0x9be1u);
    CHECK(word_at(boot, hold_offset + 4u) == 0x9b80u);
    CHECK(word_at(boot, hold_offset + 6u) == 0xcffcu);
    CHECK(word_at(boot, image->boot_enable_address - MAT_BOOT_START - 6u) == 0x95a8u);
    CHECK(image->lfuse == config->lfuse && image->hfuse == config->hfuse && image->lock == 0xefu);
    for (index = 2; index < MAT_BOOT_START; ++index) CHECK(image->flash[index] == 0xffu);
    CHECK(image->eeprom[0] == config->bus_address);
    for (index = 1; index < MAT_EEPROM_BYTES; ++index) CHECK(image->eeprom[index] == 0xffu);
    for (index = 0; index < 3u; ++index) {
        CHECK(immediate(word_at(boot, id0 + 2u * index)) == identity[index]);
        CHECK((word_at(boot, id0 + 2u * index) & 0xf0f0u) ==
              (index == 0u ? 0x50e0u : index == 1u ? 0x40f0u : 0x4090u));
        allowed[(id0 + 2u * index) / 2u] = 0x0f0fu;
    }
    CHECK((word_at(boot, crc_offset) & 0xf0f0u) == 0x40f0u);
    CHECK(immediate(word_at(boot, crc_offset)) == image->identity_crc);
    allowed[crc_offset / 2u] = 0x0f0fu;
    CHECK((word_at(boot, baud_offset) & 0xf0f0u) == 0xe080u);
    CHECK(immediate(word_at(boot, baud_offset)) == divisor);
    allowed[baud_offset / 2u] = 0x0f0fu;
    bit_instruction(boot, 2u, 1u, port_io(config->de.port) - 1u, config->de.bit);
    bit_instruction(boot, de_on, 1u, port_io(config->de.port), config->de.bit);
    bit_instruction(boot, de_off, 0u, port_io(config->de.port), config->de.bit);
    allowed[1] = allowed[de_on / 2u] = allowed[de_off / 2u] = 255u;
    if (config->led_enabled) {
        bit_instruction(boot, 0x26u, !config->led_active_level, port_io(config->led.port), config->led.bit);
        bit_instruction(boot, 0x6eu, config->led_active_level, port_io(config->led.port), config->led.bit);
        bit_instruction(boot, 0x70u, 1u, port_io(config->led.port) - 1u, config->led.bit);
        allowed[0x26u / 2u] = allowed[0x6eu / 2u] = 0x02ffu;
        allowed[0x70u / 2u] = 255u;
    }
    memcpy(normalized, boot, sizeof(normalized));
    for (index = 0; index < 256u; index += 2u) {
        CHECK(((word_at(boot, index) ^ word_at(base, index)) & (uint16_t)~allowed[index / 2u]) == 0u);
        if (allowed[index / 2u]) {
            normalized[index] = base[index];
            normalized[index + 1u] = base[index + 1u];
        }
    }
    mat_sha256_hex(normalized, sizeof(normalized), digest);
    CHECK(strcmp(digest, base_hash) == 0);
    CHECK(memcmp(boot + 250u, "\x04\x00\x08\x95\x00\x40", 6u) == 0);
    for (index = image->code_bytes; index < 250u; ++index) CHECK(boot[index] == 0xffu);
    mat_sha256_hex(image->flash, sizeof(image->flash), digest);
    CHECK(strcmp(digest, image->flash_sha256) == 0);
    mat_sha256_hex(image->eeprom, sizeof(image->eeprom), digest);
    CHECK(strcmp(digest, image->eeprom_sha256) == 0);
    ++image_cases;
}

static void expect_bad(mat_config *config)
{
    mat_error error;
    CHECK(!mat_validate_config(config, 0, &error));
    CHECK(error.message[0] != '\0');
    ++validation_cases;
}

static void fuse_tests(void)
{
    mat_config c;
    mat_error error;
    uint8_t low, high;
    unsigned clock, swing, bod, save, bit;
    static const unsigned bods[] = {0u,2700u,4000u};
    static const unsigned crystal_low[] = {0xffu,0xbfu,0x3fu};
    static const unsigned external_low[] = {0xe0u,0xa0u,0x20u};
    for (clock = 0; clock < 2u; ++clock) for (swing = 0; swing < 2u; ++swing)
        for (bod = 0; bod < 3u; ++bod) for (save = 0; save < 2u; ++save) {
            mat_config_defaults(&c);
            c.supply_mv = 5000; /* Exercise all three BOD options independently of GUI defaults. */
            c.crystal_full_swing = (int)swing; c.eesave = (int)save; c.bod_mv = bods[bod];
            if (clock) {
                strcpy(c.clock_type, "external_clock"); strcpy(c.clock_startup, "6ck_65ms");
            }
            if (clock && swing) { CHECK(!mat_derive_fuses(&c, &low, &high, &error)); continue; }
            CHECK(mat_derive_fuses(&c, &low, &high, &error));
            CHECK(low == (clock ? external_low[bod] : crystal_low[bod]));
            CHECK(high == (0x86u | (swing ? 0u : 0x10u) | (save ? 0u : 8u)));
            CHECK((high & 0xe7u) == 0x86u);
            c.lfuse = low; c.hfuse = high;
            CHECK(mat_validate_config(&c, 0, &error));
            for (bit = 0; bit < 8u; ++bit) {
                c.lfuse = low ^ (1u << bit); expect_bad(&c); c.lfuse = low;
                c.hfuse = high ^ (1u << bit); expect_bad(&c); c.hfuse = high;
            }
        }
    mat_config_defaults(&c); c.bod_mv = 2700; c.supply_mv = 2999;
    CHECK(!mat_derive_fuses(&c, &low, &high, &error));
    c.supply_mv = 3000; CHECK(mat_derive_fuses(&c, &low, &high, &error));
    c.bod_mv = 4000; c.supply_mv = 4599; CHECK(!mat_derive_fuses(&c, &low, &high, &error));
    c.supply_mv = 4600; CHECK(mat_derive_fuses(&c, &low, &high, &error));
    c.bod_mv = 0; c.supply_mv = 2699; CHECK(!mat_derive_fuses(&c, &low, &high, &error));
    c.supply_mv = 2700; CHECK(mat_derive_fuses(&c, &low, &high, &error));
    c.supply_mv = 5500; CHECK(mat_derive_fuses(&c, &low, &high, &error));
    c.supply_mv = 5501; CHECK(!mat_derive_fuses(&c, &low, &high, &error));
}

static void validation_tests(void)
{
    mat_config c;
    mat_error error;
    mat_image image, original;
    unsigned index;
    static const mat_pin forbidden[] = {{'A',0},{'B',6},{'B',7},{'C',6},{'C',7},{'D',0},{'D',1},{'D',8},{'b',0},{'D',UINT_MAX}};
#define BAD(statement) do { mat_config_defaults(&c); statement; expect_bad(&c); } while (0)
    BAD(c.schema_version = 99);
    BAD(c.profile_name[0] = '\0');
    BAD(strcpy(c.mcu, "atmega328p"));
    BAD(strcpy(c.bootloader_version, "old"));
    BAD(strcpy(c.bootloader_version, "mat-guard24-discovery01-id24-256-r1"));
    BAD(strcpy(c.template_source_sha256,
               "3fe5dcf53d611cfcbe27b275fafc5587d778ed53812481d7177535f4e5a85910"));
    BAD(strcpy(c.bootloader_version, "mat-guard24-discovery01-id24-256-r1");
        strcpy(c.template_source_sha256,
               "3fe5dcf53d611cfcbe27b275fafc5587d778ed53812481d7177535f4e5a85910"));
    BAD(c.template_source_sha256[0] = '0');
    BAD(c.cpu_hz = 8000000);
    BAD(strcpy(c.clock_type, "internal_rc"));
    BAD(strcpy(c.clock_startup, "fast"));
    BAD(c.crystal_full_swing = 2);
    BAD(c.eesave = -1);
    BAD(c.bod_mv = 3300);
    BAD(c.rs485_baud = 57601);
    BAD(c.led_enabled = 2);
    BAD(c.led_active_level = 2);
    BAD(c.led = c.de);
    BAD(c.bus_address = 256);
    BAD(c.board_confirmed = 2);
    BAD(c.shared_isp_pins_confirmed = -1);
    BAD(c.arduino_autoreset_disabled = 2);
    BAD(c.lfuse = 256);
    BAD(c.hfuse = 256);
    BAD(c.lock = 0xff);
    BAD(c.lock = 0x2f);
    BAD(strcpy(c.programmer, "jtag"));
    BAD(strcpy(c.programmer_port, "usb:serial"));
    BAD(c.programmer_baud = 1199);
    BAD(c.programmer_baud = 1000001);
    BAD(c.isp_sck_hz = 999);
    BAD(c.isp_sck_hz = 1500001);
    BAD(strcpy(c.arduino_variant, "unknown"));
    BAD(memset(c.clock_type, 'x', sizeof(c.clock_type)));
    BAD(memset(c.programmer_port, 'x', sizeof(c.programmer_port)));
    BAD(memset(c.template_source_sha256, 'f', sizeof(c.template_source_sha256)));
    for (index = 0; index < sizeof(forbidden) / sizeof(forbidden[0]); ++index) {
        BAD(c.de = forbidden[index]);
        BAD(c.led = forbidden[index]);
    }
#undef BAD
    CHECK(!mat_validate_config(NULL, 0, &error));
    mat_config_defaults(&c);
    CHECK(mat_validate_config(&c, 0, &error));
    CHECK(mat_validate_config(&c, 1, &error));
    CHECK(!mat_validate_config(&c, 2, &error));
    c.board_confirmed = 1; CHECK(mat_validate_config(&c, 1, &error));
    c.de.port = 'B'; c.de.bit = 3;
    CHECK(mat_validate_config(&c, 0, &error)); CHECK(!mat_validate_config(&c, 1, &error));
    c.shared_isp_pins_confirmed = 1; CHECK(mat_validate_config(&c, 1, &error));
    c.de.port = 'D'; c.de.bit = 2; c.led.port = 'B'; c.led.bit = 5;
    c.shared_isp_pins_confirmed = 0; CHECK(!mat_validate_config(&c, 1, &error));
    c.led_enabled = 0; CHECK(mat_validate_config(&c, 1, &error));
    c.led = c.de; CHECK(mat_validate_config(&c, 1, &error));
    mat_config_defaults(&c); c.board_confirmed = 1;
    strcpy(c.programmer, "arduino_as_isp"); strcpy(c.programmer_port, "COM10");
    CHECK(mat_validate_config(&c, 0, &error)); CHECK(!mat_validate_config(&c, 1, &error));
    c.arduino_autoreset_disabled = 1; CHECK(mat_validate_config(&c, 1, &error));
    c.arduino_autoreset_disabled = 0; strcpy(c.arduino_variant, "native_usb");
    CHECK(mat_validate_config(&c, 1, &error));
    c.programmer_baud = 1200; expect_bad(&c);
    strcpy(c.arduino_variant, "classic");
    CHECK(mat_validate_config(&c, 0, &error));
    strcpy(c.arduino_variant, "native_usb");
    strcpy(c.programmer, "usbasp"); strcpy(c.programmer_port, "usb");
    CHECK(mat_validate_config(&c, 0, &error));
    strcpy(c.programmer, "arduino_as_isp"); strcpy(c.programmer_port, "COM10");
    c.programmer_baud = 19200;
    strcpy(c.programmer_port, "COM0"); expect_bad(&c);
    strcpy(c.programmer_port, "COM100000"); expect_bad(&c);
    strcpy(c.programmer_port, "COM1 "); expect_bad(&c);
    strcpy(c.programmer_port, "\\\\.\\COM1"); expect_bad(&c);
    strcpy(c.programmer_port, "COM99999"); CHECK(mat_validate_config(&c, 1, &error));
    mat_config_defaults(&c); memset(&image, 0xa5, sizeof(image)); original = image;
    CHECK(!mat_generate_image(&c, 0u, &image, &error)); CHECK(!memcmp(&image, &original, sizeof(image)));
    CHECK(!mat_generate_image(&c, 0xffffffu, &image, &error)); CHECK(!memcmp(&image, &original, sizeof(image)));
    CHECK(!mat_generate_image(&c, UINT32_MAX, &image, &error)); CHECK(!memcmp(&image, &original, sizeof(image)));
    CHECK(!mat_generate_image(&c, 1u, NULL, &error));
}

static void exhaustive_images(void)
{
    static const unsigned rates[] = {9600,19200,38400,57600,115200,230400,460800};
    static const uint32_t ids[] = {1u,2u,255u,256u,0x07ffffu,0x080000u,0x123456u,0x7fffffu,0x800000u,0xfffffeu};
    mat_pin pins[18];
    mat_config c;
    mat_error error;
    mat_image image;
    unsigned pin_count = 0, bit, de, led, active, rate, index;
    char port;
    for (port = 'B'; port <= 'D'; ++port)
        for (bit = port == 'D' ? 2u : 0u; bit < (port == 'D' ? 8u : 6u); ++bit) {
            pins[pin_count].port = port; pins[pin_count++].bit = bit;
        }
    CHECK(pin_count == 18u);
    for (rate = 0; rate < sizeof(rates) / sizeof(rates[0]); ++rate)
        for (de = 0; de < pin_count; ++de) {
            mat_config_defaults(&c); c.de = pins[de]; c.rs485_baud = rates[rate]; c.led_enabled = 0;
            CHECK(mat_generate_image(&c, 0x123456u, &image, &error)); check_image(&c, 0x123456u, &image);
            for (led = 0; led < pin_count; ++led) if (led != de)
                for (active = 0; active < 2u; ++active) {
                    c.led_enabled = 1; c.led = pins[led]; c.led_active_level = active;
                    CHECK(mat_generate_image(&c, 0x123456u, &image, &error)); check_image(&c, 0x123456u, &image);
                }
        }
    for (index = 0; index < sizeof(ids) / sizeof(ids[0]); ++index)
        for (rate = 0; rate < sizeof(rates) / sizeof(rates[0]); ++rate)
            for (active = 0; active < 3u; ++active) {
                mat_config_defaults(&c); c.rs485_baud = rates[rate];
                c.led_enabled = active != 2u; c.led_active_level = active & 1u;
                c.bus_address = index & 1u ? 255u : 0u;
                CHECK(mat_generate_image(&c, ids[index], &image, &error)); check_image(&c, ids[index], &image);
            }
    mat_config_defaults(&c); CHECK(mat_generate_image(&c, 0x123456u, &image, &error));
    CHECK(!memcmp(image.flash + MAT_BOOT_START, mat_template_led_bytes, 256u));
    c.led_enabled = 0; CHECK(mat_generate_image(&c, 0x123456u, &image, &error));
    CHECK(!memcmp(image.flash + MAT_BOOT_START, mat_template_none_bytes, 256u));
}

int main(void)
{
    static const uint8_t known[] = {0x56,0x34,0x12};
    unsigned value;
    CHECK(mat_crc8(known, sizeof(known)) == 0x8a);
    CHECK(mat_crc8(NULL, 0) == 0);
    for (value = 0; value < 65536u; ++value) {
        uint8_t bytes[3] = {(uint8_t)value, (uint8_t)(value >> 8), (uint8_t)(value * 73u)};
        CHECK(mat_crc8(bytes, sizeof(bytes)) == crc_reference(bytes, sizeof(bytes)));
    }
    fuse_tests(); validation_tests(); exhaustive_images();
    printf("PASS firmware: %u generated images (all 4410 baud/DE/LED/polarity combinations plus ID edges), %u rejected configurations, 65536 independent CRC vectors; no hardware access.\n", image_cases, validation_cases);
    return 0;
}
