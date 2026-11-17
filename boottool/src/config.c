#include "mat_boottool.h"
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

enum field_type { F_UINT, F_BOOL, F_STRING, F_CHAR };
struct field { const char *path; enum field_type type; size_t offset, capacity; };
#define UINT_FIELD(path, member) {path, F_UINT, offsetof(mat_config, member), sizeof(((mat_config *)0)->member)}
#define BOOL_FIELD(path, member) {path, F_BOOL, offsetof(mat_config, member), sizeof(((mat_config *)0)->member)}
#define STR_FIELD(path, member) {path, F_STRING, offsetof(mat_config, member), sizeof(((mat_config *)0)->member)}
#define CHAR_FIELD(path, member) {path, F_CHAR, offsetof(mat_config, member), 1}
static const struct field fields[] = {
    UINT_FIELD("schema_version", schema_version),
    STR_FIELD("profile_name", profile_name), STR_FIELD("mcu", mcu),
    STR_FIELD("bootloader.version", bootloader_version),
    STR_FIELD("bootloader.source_sha256", template_source_sha256),
    STR_FIELD("clock.type", clock_type), UINT_FIELD("clock.hz", cpu_hz),
    STR_FIELD("clock.startup", clock_startup), BOOL_FIELD("clock.full_swing", crystal_full_swing),
    UINT_FIELD("power.supply_mv", supply_mv), UINT_FIELD("power.bod_mv", bod_mv),
    UINT_FIELD("rs485.baud", rs485_baud), BOOL_FIELD("rs485.de.enabled", de_enabled), CHAR_FIELD("rs485.de.port", de.port),
    UINT_FIELD("rs485.de.bit", de.bit), UINT_FIELD("rs485.address", bus_address),
    BOOL_FIELD("led.enabled", led_enabled), CHAR_FIELD("led.port", led.port),
    UINT_FIELD("led.bit", led.bit), UINT_FIELD("led.active_level", led_active_level),
    BOOL_FIELD("fuses.eesave", eesave), UINT_FIELD("fuses.lfuse", lfuse),
    UINT_FIELD("fuses.hfuse", hfuse), UINT_FIELD("fuses.lock", lock),
    UINT_FIELD("fuses.efuse", efuse),
    BOOL_FIELD("safety.board_confirmed", board_confirmed),
    BOOL_FIELD("safety.shared_isp_pins_confirmed", shared_isp_pins_confirmed),
    STR_FIELD("programmer.type", programmer), STR_FIELD("programmer.port", programmer_port),
    UINT_FIELD("programmer.serial_baud", programmer_baud),
    UINT_FIELD("programmer.isp_sck_hz", isp_sck_hz),
    STR_FIELD("programmer.arduino_variant", arduino_variant),
    BOOL_FIELD("programmer.arduino_autoreset_disabled", arduino_autoreset_disabled),
    STR_FIELD("programmer.usbasp_sck_mode", usbasp_sck_mode),
    UINT_FIELD("clock.divider", clock_divider)
};
#define FIELD_COUNT (sizeof(fields) / sizeof(fields[0]))

static int fail(mat_error *e, const char *fmt, ...) {
    va_list ap;
    if (e) { va_start(ap, fmt); vsnprintf(e->message, sizeof(e->message), fmt, ap); va_end(ap); }
    return 0;
}

void mat_config_defaults(mat_config *c) {
    if (!c) return;
    memset(c, 0, sizeof(*c));
    c->schema_version = MAT_CONFIG_VERSION;
    strcpy(c->profile_name, "MAT.json");
    strcpy(c->mcu, "atmega8l");
    strcpy(c->bootloader_version, MAT_BOOT_VERSION);
    strcpy(c->template_source_sha256, MAT_SOURCE_SHA256);
    strcpy(c->clock_type, "external_crystal");
    c->cpu_hz = 7372800; c->clock_divider=1;
    strcpy(c->clock_startup, "16k_65ms");
    c->crystal_full_swing = 1;
    c->supply_mv = 3300; c->bod_mv = 2700;
    c->rs485_baud = 115200; c->de_enabled=1; c->de.port = 'D'; c->de.bit = 2;
    c->led_enabled = 1; c->led.port = 'D'; c->led.bit = 3; c->led_active_level = 1;
    c->bus_address = 1;
    c->eesave = 0; c->lfuse = 0xbf; c->hfuse = 0xce; c->lock = 0xef; c->efuse = 0xff;
    c->board_confirmed = 0; c->shared_isp_pins_confirmed = 0;
    strcpy(c->programmer, "usbasp"); strcpy(c->programmer_port, "usb");
    c->programmer_baud = 19200; c->isp_sck_hz = 125000;
    strcpy(c->arduino_variant, "classic"); c->arduino_autoreset_disabled = 0;
    strcpy(c->usbasp_sck_mode, "auto");
}

int mat_config_set_clock(mat_config *c, uint32_t hz, mat_error *error) {
    mat_config next;
    const mat_mcu_profile *profile;
    uint8_t low,high,extended;
    if (!c || !memchr(c->mcu,0,sizeof(c->mcu)) ||
        !(profile=mat_find_mcu_profile(c->mcu)) || !mat_clock_allowed(c->mcu,hz))
        return fail(error,"Unsupported CPU clock for this MCU grade.");
    next=*c;next.cpu_hz=hz;
    if(!strcmp(next.clock_type,"internal_rc"))next.clock_divider=profile->has_efuse&&hz==1000000u?8u:1u;
    if (!mat_baud_allowed(hz,next.rs485_baud)) next.rs485_baud=mat_baud_allowed(hz,115200u)?115200u:mat_baud_allowed(hz,250000u)?250000u:4800u;
    if (!strcmp(next.clock_type,"external_crystal") && strcmp(next.mcu,"atmega328pb") &&
        hz>(profile->has_efuse?16000000u:8000000u)) next.crystal_full_swing=1;
    if (!mat_derive_fuses(&next,&low,&high,error) || !mat_derive_efuse(&next,&extended,error)) return 0;
    next.lfuse=low;next.hfuse=high;next.efuse=extended;*c=next;
    if(error)error->message[0]=0;
    return 1;
}

int mat_config_set_mcu(mat_config *c, const char *name, mat_error *error) {
    const mat_mcu_profile *profile = mat_find_mcu_profile(name);
    mat_config next;
    uint8_t low, high, extended;
    if (!c || !profile) return fail(error, "Unsupported MCU profile.");
    next = *c;
    if (!mat_clock_allowed(name,next.cpu_hz) ||
        (!strcmp(name,"atmega328pb") && next.cpu_hz>16000000u && !strcmp(next.clock_type,"external_crystal"))) {
        next.cpu_hz = 7372800u;
        next.rs485_baud = 115200u;
    }
    if (strncmp(next.mcu, profile->name, sizeof(next.mcu))) next.shared_isp_pins_confirmed = 0;
    strcpy(next.mcu, profile->name);
    if(!profile->has_efuse&&next.clock_divider==8u){
        if(strcmp(next.clock_type,"internal_rc"))next.cpu_hz=8000000u;
        next.clock_divider=1u;
    }
    if(profile->has_efuse&&!strcmp(next.clock_type,"internal_rc")&&next.cpu_hz==1000000u)next.clock_divider=8u;
    if (!strcmp(profile->name,"atmega328pb")) next.crystal_full_swing = 0;
    if (!strcmp(next.clock_type,"external_crystal") && strcmp(profile->name,"atmega328pb") &&
        next.cpu_hz>(profile->has_efuse?16000000u:8000000u)) next.crystal_full_swing=1;
    strcpy(next.bootloader_version, profile->boot_version);
    strcpy(next.template_source_sha256, profile->source_sha256);
    if (!mat_config_set_de_enabled(&next,next.de_enabled,error)) return 0;
    if (next.supply_mv < profile->minimum_supply_mv) next.supply_mv = profile->minimum_supply_mv<=3300u?3300u:5000u;
    if (next.de_enabled && !mat_pin_allowed(name, next.de)) { next.de.port = 'D'; next.de.bit = 2u; }
    if (!mat_pin_allowed(name, next.led) ||
        (next.de_enabled && next.led.port == next.de.port && next.led.bit == next.de.bit)) {
        next.led.port = 'D'; next.led.bit = next.de.port == 'D' && next.de.bit == 3u ? 5u : 3u;
    }
    if (profile->has_efuse && next.bod_mv == 4000u) next.bod_mv=4300u;
    if (!profile->has_efuse && next.bod_mv == 4300u) next.bod_mv=4000u;
    if (!mat_derive_efuse(&next, &extended, error)) return 0;
    if (!mat_derive_fuses(&next, &low, &high, error)) return 0;
    next.lfuse = low; next.hfuse = high; next.efuse=extended; next.lock = 0xefu;
    *c = next;
    if (error) error->message[0] = 0;
    return 1;
}

struct parser {
    const unsigned char *start, *p, *end;
    mat_config value;
    unsigned char seen[FIELD_COUNT];
    char paths[96][160];
    size_t path_count;
    mat_error *error;
};

static void space(struct parser *p) {
    while (p->p < p->end && (*p->p == ' ' || *p->p == '\t' || *p->p == '\n' || *p->p == '\r')) ++p->p;
}
static int error_at(struct parser *p, const char *why) {
    return fail(p->error, "JSON byte %lu: %s", (unsigned long)(p->p - p->start), why);
}
static int append_utf8(unsigned cp, char *out, size_t capacity, size_t *n) {
    unsigned char bytes[4]; size_t k;
    if (cp < 0x20 || cp == 0x7f || cp > 0x10ffff || (cp >= 0xd800 && cp <= 0xdfff)) return 0;
    if (cp < 0x80) { bytes[0] = (unsigned char)cp; k = 1; }
    else if (cp < 0x800) { bytes[0] = (unsigned char)(0xc0 | (cp >> 6)); bytes[1] = (unsigned char)(0x80 | (cp & 63)); k = 2; }
    else if (cp < 0x10000) { bytes[0] = (unsigned char)(0xe0 | (cp >> 12)); bytes[1] = (unsigned char)(0x80 | ((cp >> 6) & 63)); bytes[2] = (unsigned char)(0x80 | (cp & 63)); k = 3; }
    else { bytes[0] = (unsigned char)(0xf0 | (cp >> 18)); bytes[1] = (unsigned char)(0x80 | ((cp >> 12) & 63)); bytes[2] = (unsigned char)(0x80 | ((cp >> 6) & 63)); bytes[3] = (unsigned char)(0x80 | (cp & 63)); k = 4; }
    if (*n + k >= capacity) return 0;
    memcpy(out + *n, bytes, k); *n += k; return 1;
}
static int hex_digit(unsigned char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}
static int hex4(struct parser *p, unsigned *value) {
    unsigned v = 0; int d; unsigned i;
    for (i = 0; i < 4; ++i) {
        if (p->p == p->end || (d = hex_digit(*p->p++)) < 0) return error_at(p, "invalid Unicode escape");
        v = (v << 4) | (unsigned)d;
    }
    *value = v; return 1;
}
static int string(struct parser *p, char *out, size_t capacity) {
    size_t n = 0;
    if (!capacity || p->p == p->end || *p->p++ != '"') return error_at(p, "expected string");
    while (p->p < p->end) {
        unsigned c = *p->p++, cp, extra, i, minimum;
        if (c == '"') { out[n] = 0; return 1; }
        if (c == '\\') {
            if (p->p == p->end) return error_at(p, "unfinished escape");
            c = *p->p++;
            if (c == 'u') {
                if (!hex4(p, &cp)) return 0;
                if (cp >= 0xd800 && cp <= 0xdbff) {
                    unsigned low;
                    if (p->end - p->p < 2 || p->p[0] != '\\' || p->p[1] != 'u') return error_at(p, "unpaired high surrogate");
                    p->p += 2;
                    if (!hex4(p, &low)) return 0;
                    if (low < 0xdc00 || low > 0xdfff) return error_at(p, "invalid low surrogate");
                    cp = 0x10000 + ((cp - 0xd800) << 10) + (low - 0xdc00);
                }
                if (!append_utf8(cp, out, capacity, &n)) return error_at(p, "invalid/control Unicode character or string too long");
                continue;
            }
            if (c != '"' && c != '\\' && c != '/') return error_at(p, "control/unknown escape is not allowed in configuration strings");
        } else if (c >= 0x80) {
            if (c >= 0xc2 && c <= 0xdf) { extra = 1; cp = c & 31; minimum = 0x80; }
            else if (c >= 0xe0 && c <= 0xef) { extra = 2; cp = c & 15; minimum = 0x800; }
            else if (c >= 0xf0 && c <= 0xf4) { extra = 3; cp = c & 7; minimum = 0x10000; }
            else return error_at(p, "invalid UTF-8");
            for (i = 0; i < extra; ++i) {
                if (p->p == p->end || (*p->p & 0xc0) != 0x80) return error_at(p, "invalid UTF-8 continuation");
                cp = (cp << 6) | (*p->p++ & 63);
            }
            if (cp < minimum || !append_utf8(cp, out, capacity, &n)) return error_at(p, "invalid UTF-8 or string too long");
            continue;
        }
        if (c < 0x20 || c == 0x7f || n + 1 >= capacity) return error_at(p, "control character or string too long");
        out[n++] = (char)c;
    }
    return error_at(p, "unterminated string");
}
static int path_seen(struct parser *p, const char *path) {
    size_t i;
    for (i = 0; i < p->path_count; ++i)
        if (strcmp(p->paths[i], path) == 0) return fail(p->error, "Duplicate JSON key: %s", path);
    if (p->path_count == sizeof(p->paths) / sizeof(p->paths[0])) return error_at(p, "too many keys");
    strcpy(p->paths[p->path_count++], path); return 1;
}
static int object(struct parser *p, const char *prefix, unsigned depth) {
    if (depth > 5 || p->p == p->end || *p->p++ != '{') return error_at(p, "expected object or nesting too deep");
    space(p);
    if (p->p < p->end && *p->p == '}') { ++p->p; return 1; }
    for (;;) {
        char key[96], path[160], text[256]; size_t i; const struct field *f = NULL;
        if (!string(p, key, sizeof(key))) return 0;
        if (!key[0] || strchr(key, '.')) return error_at(p, "empty/dotted property names are not allowed");
        if (snprintf(path, sizeof(path), "%s%s%s", prefix, *prefix ? "." : "", key) >= (int)sizeof(path)) return error_at(p, "property path too long");
        if (!path_seen(p, path)) return 0;
        space(p);
        if (p->p == p->end || *p->p++ != ':') return error_at(p, "expected colon");
        space(p);
        for (i = 0; i < FIELD_COUNT; ++i) if (!strcmp(fields[i].path, path)) { f = &fields[i]; break; }
        if (!f) {
            size_t length = strlen(path); int group = 0;
            for (i = 0; i < FIELD_COUNT; ++i)
                if (!strncmp(fields[i].path, path, length) && fields[i].path[length] == '.') group = 1;
            if (!group) return fail(p->error, "Unknown configuration key: %s", path);
            if (!object(p, path, depth + 1)) return 0;
        } else {
            unsigned char *target = (unsigned char *)&p->value + f->offset;
            if (f->type == F_STRING || f->type == F_CHAR) {
                if (!string(p, text, sizeof(text))) return 0;
                if (f->type == F_CHAR) {
                    if (strlen(text) != 1) return fail(p->error, "%s must be one ASCII character", path);
                    *target = (unsigned char)text[0];
                } else {
                    if (strlen(text) >= f->capacity) return fail(p->error, "%s is too long", path);
                    memcpy(target, text, strlen(text) + 1);
                }
            } else if (f->type == F_BOOL) {
                int v;
                if (p->end - p->p >= 4 && !memcmp(p->p, "true", 4)) { v = 1; p->p += 4; }
                else if (p->end - p->p >= 5 && !memcmp(p->p, "false", 5)) { v = 0; p->p += 5; }
                else return fail(p->error, "%s must be true or false", path);
                memcpy(target, &v, sizeof(v));
            } else {
                uint64_t v = 0; const unsigned char *begin = p->p;
                if (p->p == p->end || *p->p < '0' || *p->p > '9') return fail(p->error, "%s must be an unsigned integer", path);
                while (p->p < p->end && *p->p >= '0' && *p->p <= '9') {
                    v = v * 10 + (*p->p++ - '0');
                    if (v > UINT32_MAX || v > UINT_MAX) return fail(p->error, "%s is out of range", path);
                }
                if (p->p - begin > 1 && *begin == '0') return error_at(p, "leading zero in integer");
                if (f->capacity != sizeof(unsigned)) return error_at(p, "unsupported integer ABI");
                { unsigned n = (unsigned)v; memcpy(target, &n, sizeof(n)); }
            }
            p->seen[f - fields] = 1;
        }
        space(p);
        if (p->p == p->end) return error_at(p, "unfinished object");
        if (*p->p == '}') { ++p->p; return 1; }
        if (*p->p++ != ',') return error_at(p, "expected comma");
        space(p);
    }
}

int mat_config_parse(const char *json, size_t length, mat_config *config, mat_error *error) {
    struct parser p; size_t i;
    if (!json || !config || !length || length > MAT_MAX_JSON_BYTES) return fail(error, "Invalid JSON buffer/size (maximum 32768 bytes)");
    memset(&p, 0, sizeof(p)); p.start = p.p = (const unsigned char *)json; p.end = p.p + length; p.error = error;
    strcpy(p.value.usbasp_sck_mode, "auto");
    p.value.de_enabled=1; p.value.clock_divider=1;
    p.value.efuse=0xffu; /* Optional in pre-modern JSON profiles. */
    if (length >= 3 && p.p[0] == 0xef && p.p[1] == 0xbb && p.p[2] == 0xbf) p.p += 3;
    space(&p);
    if (!object(&p, "", 0)) return 0;
    space(&p);
    if (p.p != p.end) return error_at(&p, "trailing content");
    for (i = 0; i < FIELD_COUNT; ++i) if (!p.seen[i] && strcmp(fields[i].path,"clock.divider") && strcmp(fields[i].path,"rs485.de.enabled") && strcmp(fields[i].path,"fuses.efuse") && strcmp(fields[i].path, "programmer.usbasp_sck_mode"))
        return fail(error, "Missing configuration key: %s", fields[i].path);
    *config = p.value;
    if (error) error->message[0] = 0;
    return 1;
}

struct writer { char *data; size_t capacity, used; int good; };
static void put(struct writer *w, const char *fmt, ...) {
    va_list ap; int n;
    if (!w->good) return;
    va_start(ap, fmt); n = vsnprintf(w->data + w->used, w->capacity - w->used, fmt, ap); va_end(ap);
    if (n < 0 || (size_t)n >= w->capacity - w->used) { w->good = 0; return; }
    w->used += (size_t)n;
}
static void quote(struct writer *w, const char *text, size_t bound) {
    size_t i; put(w, "\"");
    for (i = 0; i < bound && text[i]; ++i) {
        unsigned char c = (unsigned char)text[i];
        if (c == '"' || c == '\\') put(w, "\\%c", c);
        else if (c < 0x20 || c == 0x7f) { w->good = 0; return; }
        else put(w, "%c", c);
    }
    if (i == bound) { w->good = 0; return; }
    put(w, "\"");
}
#define QS(w, c, member) quote((w), (c)->member, sizeof((c)->member))
static const char *boolean(int v) { return v ? "true" : "false"; }

int mat_config_format(const mat_config *c, char *json, size_t capacity, mat_error *error) {
    struct writer w; mat_config roundtrip; mat_error local; size_t i;
    if (!c || !json || !capacity) return fail(error, "Invalid JSON output buffer");
    for (i = 0; i < FIELD_COUNT; ++i) {
        if (fields[i].type == F_BOOL) {
            int value;
            memcpy(&value, (const unsigned char *)c + fields[i].offset, sizeof(value));
            if (value != 0 && value != 1) return fail(error, "Invalid Boolean: %s", fields[i].path);
        }
    }
    w.data = json; w.capacity = capacity; w.used = 0; w.good = 1; json[0] = 0;
    put(&w, "{\n  \"schema_version\": %u,\n  \"profile_name\": ", c->schema_version); QS(&w,c,profile_name);
    put(&w, ",\n  \"mcu\": "); QS(&w,c,mcu);
    put(&w, ",\n  \"bootloader\": {\n    \"version\": "); QS(&w,c,bootloader_version);
    put(&w, ",\n    \"source_sha256\": "); QS(&w,c,template_source_sha256);
    put(&w, "\n  },\n  \"clock\": {\n    \"type\": "); QS(&w,c,clock_type);
    put(&w, ",\n    \"hz\": %u,\n    \"startup\": ", (unsigned)c->cpu_hz); QS(&w,c,clock_startup);
    put(&w, ",\n    \"full_swing\": %s,\n    \"divider\": %u\n  },\n", boolean(c->crystal_full_swing),c->clock_divider);
    put(&w, "  \"power\": {\"supply_mv\": %u, \"bod_mv\": %u},\n", c->supply_mv,c->bod_mv);
    put(&w, "  \"rs485\": {\"baud\": %u, \"de\": {\"enabled\": %s, \"port\": \"%c\", \"bit\": %u}, \"address\": %u},\n", c->rs485_baud,boolean(c->de_enabled),c->de.port,c->de.bit,c->bus_address);
    put(&w, "  \"led\": {\"enabled\": %s, \"port\": \"%c\", \"bit\": %u, \"active_level\": %u},\n",boolean(c->led_enabled),c->led.port,c->led.bit,c->led_active_level);
    put(&w, "  \"fuses\": {\"eesave\": %s, \"lfuse\": %u, \"hfuse\": %u, \"efuse\": %u, \"lock\": %u},\n",boolean(c->eesave),c->lfuse,c->hfuse,c->efuse,c->lock);
    put(&w, "  \"safety\": {\"board_confirmed\": %s, \"shared_isp_pins_confirmed\": %s},\n",boolean(c->board_confirmed),boolean(c->shared_isp_pins_confirmed));
    put(&w, "  \"programmer\": {\n    \"type\": "); QS(&w,c,programmer);
    put(&w, ",\n    \"port\": "); QS(&w,c,programmer_port);
    put(&w, ",\n    \"serial_baud\": %u,\n    \"isp_sck_hz\": %u,\n    \"arduino_variant\": ",c->programmer_baud,c->isp_sck_hz); QS(&w,c,arduino_variant);
    put(&w, ",\n    \"arduino_autoreset_disabled\": %s,\n    \"usbasp_sck_mode\": ", boolean(c->arduino_autoreset_disabled));
    QS(&w,c,usbasp_sck_mode); put(&w, "\n  }\n}\n");
    if (!w.good) return fail(error, "JSON output too small or invalid string");
    if (!mat_config_parse(json,w.used,&roundtrip,&local)) return fail(error,"Cannot serialize invalid configuration strings: %s",local.message);
    if (error) error->message[0] = 0;
    return 1;
}
