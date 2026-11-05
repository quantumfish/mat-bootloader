#include "mat_boottool.h"
#include "identity_internal.h"

#include <stdio.h>
#include <string.h>

static int identity_error(mat_error *error, const char *message)
{
    if (error != NULL) {
        (void)snprintf(error->message, sizeof error->message, "%s", message);
    }
    return -1;
}

static void identity_clear_error(mat_error *error)
{
    if (error != NULL) error->message[0] = '\0';
}

int mat_identity_next(uint64_t now_unix_ms, int has_previous,
                      uint64_t last_reserved_slot, mat_identity *identity,
                      mat_error *error)
{
    uint64_t current, candidate, low;

    identity_clear_error(error);
    if (identity == NULL) return identity_error(error, "Missing identity output.");
    memset(identity, 0, sizeof *identity);
    if (now_unix_ms < MAT_EPOCH_UNIX_MS) {
        return identity_error(error, "Computer UTC precedes 2026-11-01 00:00:00 UTC.");
    }

    current = (now_unix_ms - MAT_EPOCH_UNIX_MS) / MAT_ID_INTERVAL_MS;
    candidate = current;
    if (has_previous && last_reserved_slot >= current) {
        if (last_reserved_slot == UINT64_MAX) {
            return identity_error(error, "Identity slot arithmetic overflow.");
        }
        candidate = last_reserved_slot + UINT64_C(1);
    }

    low = candidate % MAT_ID_MODULUS;
    if (low == 0) {
        if (candidate == UINT64_MAX) {
            return identity_error(error, "Identity slot arithmetic overflow.");
        }
        ++candidate;
    } else if (low == MAT_ID_MODULUS - UINT64_C(1)) {
        /* FFFFFF and the following 000000 both occupy real UTC intervals. */
        if (candidate > UINT64_MAX - UINT64_C(2)) {
            return identity_error(error, "Identity slot arithmetic overflow.");
        }
        candidate += UINT64_C(2);
    }

    if (candidate == current) {
        identity->slot = current;
        identity->cycle = current / MAT_ID_MODULUS;
        identity->device_id = (uint32_t)(current % MAT_ID_MODULUS);
        return 1;
    }

    if (candidate > (UINT64_MAX - MAT_EPOCH_UNIX_MS) / MAT_ID_INTERVAL_MS) {
        return identity_error(error, "Next identity interval is outside the UTC arithmetic range.");
    }
    identity->wait_until_unix_ms = MAT_EPOCH_UNIX_MS + candidate * MAT_ID_INTERVAL_MS;
    /* Do not return a future slot/ID: callers must reread actual UTC after waiting. */
    return 0;
}

static uint32_t journal_crc32(const uint8_t *bytes, size_t length)
{
    uint32_t crc = UINT32_C(0xffffffff);
    size_t i;
    unsigned bit;
    for (i = 0; i < length; ++i) {
        crc ^= bytes[i];
        for (bit = 0; bit < 8; ++bit) {
            crc = (crc >> 1) ^ ((crc & 1u) ? UINT32_C(0xedb88320) : 0u);
        }
    }
    return ~crc;
}

static void write_u32(uint8_t *bytes, uint32_t value)
{
    unsigned i;
    for (i = 0; i < 4; ++i) bytes[i] = (uint8_t)(value >> (8u * i));
}

static void write_u64(uint8_t *bytes, uint64_t value)
{
    unsigned i;
    for (i = 0; i < 8; ++i) bytes[i] = (uint8_t)(value >> (8u * i));
}

static uint32_t read_u32(const uint8_t *bytes)
{
    uint32_t value = 0;
    unsigned i;
    for (i = 0; i < 4; ++i) value |= (uint32_t)bytes[i] << (8u * i);
    return value;
}

static uint64_t read_u64(const uint8_t *bytes)
{
    uint64_t value = 0;
    unsigned i;
    for (i = 0; i < 8; ++i) value |= (uint64_t)bytes[i] << (8u * i);
    return value;
}

void mat_id_journal_header(uint8_t output[MAT_ID_JOURNAL_HEADER_BYTES])
{
    if (output == NULL) return;
    memcpy(output, "MATIDJ1\n", 8);
    write_u64(output + 8, MAT_EPOCH_UNIX_MS);
    write_u64(output + 16, MAT_ID_INTERVAL_MS);
    write_u32(output + 24, (uint32_t)MAT_ID_MODULUS);
    write_u32(output + 28, journal_crc32(output, 28));
}

int mat_id_journal_begin(const uint8_t *bytes, size_t length,
                         mat_id_journal_state *state, mat_error *error)
{
    uint8_t expected[MAT_ID_JOURNAL_HEADER_BYTES];
    mat_id_journal_state initial;
    identity_clear_error(error);
    if (bytes == NULL || state == NULL || length != sizeof expected) {
        return identity_error(error, "Identity journal header is missing or truncated; refusing to reset it.");
    }
    mat_id_journal_header(expected);
    if (memcmp(bytes, expected, sizeof expected) != 0) {
        return identity_error(error, "Identity journal header is corrupt or uses a different identity policy.");
    }
    memset(&initial, 0, sizeof initial);
    initial.chain_crc = read_u32(bytes + 28);
    initial.initialized = 1;
    *state = initial;
    return 1;
}

int mat_id_journal_read(const uint8_t *bytes, size_t length,
                        mat_id_journal_state *state, mat_error *error)
{
    uint64_t sequence, slot, utc;
    uint32_t crc;
    mat_identity actual;
    mat_id_journal_state next;
    identity_clear_error(error);
    if (bytes == NULL || state == NULL || state->initialized != 1 ||
        length != MAT_ID_JOURNAL_RECORD_BYTES) {
        return identity_error(error, "Identity journal record is missing or truncated; refusing automatic repair.");
    }
    if (memcmp(bytes, "RSV1", 4) != 0) {
        return identity_error(error, "Identity journal record has an invalid format.");
    }
    crc = read_u32(bytes + 32);
    if (crc != journal_crc32(bytes, 32) || read_u32(bytes + 36) != ~crc ||
        read_u32(bytes + 28) != state->chain_crc) {
        return identity_error(error, "Identity journal checksum/chain failure; no identity was issued.");
    }
    sequence = read_u64(bytes + 4);
    slot = read_u64(bytes + 12);
    utc = read_u64(bytes + 20);
    if (state->record_count == UINT64_MAX || sequence != state->record_count + UINT64_C(1)) {
        return identity_error(error, "Identity journal sequence is corrupt or reordered.");
    }
    if (mat_identity_next(utc, state->record_count != 0, state->last_slot,
                          &actual, NULL) != 1 || actual.slot != slot) {
        return identity_error(error, "Identity journal contains an invalid, duplicate, or non-UTC reservation.");
    }
    next = *state;
    next.record_count = sequence;
    next.last_slot = slot;
    next.last_utc_ms = utc;
    next.chain_crc = crc;
    *state = next;
    return 1;
}

int mat_id_journal_encode(const mat_id_journal_state *state,
                          const mat_identity *identity, uint64_t utc_ms,
                          uint8_t output[MAT_ID_JOURNAL_RECORD_BYTES],
                          mat_error *error)
{
    mat_identity actual;
    uint32_t crc;
    identity_clear_error(error);
    if (state == NULL || state->initialized != 1 || identity == NULL || output == NULL ||
        state->record_count == UINT64_MAX) {
        return identity_error(error, "Invalid identity journal encoder state.");
    }
    if (mat_identity_next(utc_ms, state->record_count != 0, state->last_slot,
                          &actual, NULL) != 1 || actual.slot != identity->slot ||
        actual.cycle != identity->cycle || actual.device_id != identity->device_id ||
        identity->wait_until_unix_ms != 0) {
        return identity_error(error, "Cannot record a future, duplicate, or inconsistent identity.");
    }
    memcpy(output, "RSV1", 4);
    write_u64(output + 4, state->record_count + UINT64_C(1));
    write_u64(output + 12, identity->slot);
    write_u64(output + 20, utc_ms);
    write_u32(output + 28, state->chain_crc);
    crc = journal_crc32(output, 32);
    write_u32(output + 32, crc);
    write_u32(output + 36, ~crc);
    return 1;
}
