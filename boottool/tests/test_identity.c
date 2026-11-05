#include "mat_boottool.h"
#include "../src/identity_internal.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned long checks;

#define CHECK(condition) do { \
    ++checks; \
    if (!(condition)) { \
        fprintf(stderr, "identity test failed at %s:%d: %s\n", __FILE__, __LINE__, #condition); \
        exit(1); \
    } \
} while (0)

static uint64_t slot_time(uint64_t slot)
{
    CHECK(slot <= (UINT64_MAX - MAT_EPOCH_UNIX_MS) / MAT_ID_INTERVAL_MS);
    return MAT_EPOCH_UNIX_MS + slot * MAT_ID_INTERVAL_MS;
}

static void check_wait(uint64_t now, int has_previous, uint64_t previous,
                        uint64_t expected_wait)
{
    mat_identity id;
    mat_error error;
    memset(&id, 0xa5, sizeof id);
    CHECK(mat_identity_next(now, has_previous, previous, &id, &error) == 0);
    CHECK(id.slot == 0 && id.cycle == 0 && id.device_id == 0);
    CHECK(id.wait_until_unix_ms == expected_wait);
    CHECK(id.wait_until_unix_ms > now);
    CHECK(error.message[0] == '\0');
}

static void check_issue(uint64_t now, int has_previous, uint64_t previous,
                         uint64_t expected_slot, uint64_t expected_cycle,
                         uint32_t expected_id)
{
    mat_identity id;
    mat_error error;
    CHECK(mat_identity_next(now, has_previous, previous, &id, &error) == 1);
    CHECK(id.slot == expected_slot);
    CHECK(id.cycle == expected_cycle);
    CHECK(id.device_id == expected_id);
    CHECK(id.device_id > 0 && id.device_id < UINT32_C(0xffffff));
    CHECK(id.wait_until_unix_ms == 0);
    CHECK(error.message[0] == '\0');
}

static void test_boundaries(void)
{
    mat_identity id;
    mat_error error;
    const uint64_t last = UINT64_C(922337114010917);
    CHECK(mat_identity_next(MAT_EPOCH_UNIX_MS - 1, 0, 0, &id, &error) == -1);
    CHECK(error.message[0] != '\0');
    CHECK(id.device_id == 0 && id.wait_until_unix_ms == 0);
    CHECK(mat_identity_next(0, 0, 0, &id, NULL) == -1);
    CHECK(mat_identity_next(MAT_EPOCH_UNIX_MS, 0, 0, NULL, &error) == -1);

    check_wait(MAT_EPOCH_UNIX_MS, 0, 0, MAT_EPOCH_UNIX_MS + 20000);
    check_wait(MAT_EPOCH_UNIX_MS + 19999, 0, 0, MAT_EPOCH_UNIX_MS + 20000);
    check_issue(MAT_EPOCH_UNIX_MS + 20000, 0, 0, 1, 0, 1);
    check_issue(MAT_EPOCH_UNIX_MS + 39999, 0, 0, 1, 0, 1);
    check_issue(MAT_EPOCH_UNIX_MS + 40000, 0, 0, 2, 0, 2);
    /* Independently calculated UTC constants, not just slot_time() fixtures. */
    check_issue(UINT64_C(1793664000000), 0, 0, 8640, 0, UINT32_C(0x0021c0));
    check_issue(UINT64_C(2129035480000), 0, 0, 16777214, 0, UINT32_C(0xfffffe));
    check_issue(UINT64_C(2129035499999), 0, 0, 16777214, 0, UINT32_C(0xfffffe));
    check_wait(UINT64_C(2129035500000), 0, 0, UINT64_C(2129035540000));
    check_wait(UINT64_C(2129035519999), 0, 0, UINT64_C(2129035540000));
    check_wait(UINT64_C(2129035520000), 0, 0, UINT64_C(2129035540000));
    check_wait(UINT64_C(2129035539999), 0, 0, UINT64_C(2129035540000));
    check_issue(UINT64_C(2129035540000), 0, 0, 16777217, 1, 1);

    CHECK(last == (UINT64_MAX - MAT_EPOCH_UNIX_MS) / MAT_ID_INTERVAL_MS);
    check_issue(UINT64_MAX, 0, 0, last, last / MAT_ID_MODULUS, UINT32_C(734501));
    CHECK(mat_identity_next(UINT64_MAX, 1, last, &id, &error) == -1);
    CHECK(id.slot == 0 && id.device_id == 0 && id.wait_until_unix_ms == 0);
    CHECK(mat_identity_next(slot_time(2), 1, UINT64_MAX, &id, &error) == -1);
    CHECK(mat_identity_next(slot_time(2), 1, UINT64_MAX - 1, &id, &error) == -1);
    CHECK(mat_identity_next(slot_time(2), 1, UINT64_MAX - 2, &id, &error) == -1);
    /* A value in the unused previous-slot argument must have no effect. */
    check_issue(slot_time(2), 0, UINT64_MAX, 2, 0, 2);
}

static void test_waiting_and_rollback(void)
{
    mat_identity a, b;
    mat_error error;
    uint64_t current = slot_time(8640);
    CHECK(mat_identity_next(current + 19000, 0, 0, &a, &error) == 1);
    /* Model the next process after the first one atomically commits its slot. */
    CHECK(mat_identity_next(current + 19000, 1, a.slot, &b, &error) == 0);
    CHECK(b.wait_until_unix_ms - (current + 19000) == 1000);
    CHECK(b.device_id == 0);
    check_wait(current + 19999, 1, a.slot, current + 20000);
    check_issue(current + 20000, 1, a.slot, 8641, 0, 8641);
    /* Another GUI/CLI won the boundary: recompute, do not issue stale b. */
    check_wait(current + 20000, 1, 8641, current + 40000);
    /* If the system wakes late, assign the actual current slot. */
    check_issue(current + 200000, 1, a.slot, 8650, 0, 8650);
    /* Consumed reservations include failures and cancellations after flush. */
    check_wait(current + 1000, 1, a.slot, current + 20000);
    /* A backward clock jump waits past the full high-water mark, not a low ID. */
    check_wait(slot_time(100) + 5000, 1, 200, slot_time(201));
    check_wait(slot_time(100) + 5000, 1, MAT_ID_MODULUS + 100,
               slot_time(MAT_ID_MODULUS + 101));
    check_wait(UINT64_C(2129035499999), 1, 16777214, UINT64_C(2129035540000));
    check_issue(slot_time(MAT_ID_MODULUS + 1), 1, 1, MAT_ID_MODULUS + 1, 1, 1);
}

static void test_sampled_arithmetic(void)
{
    uint64_t random = UINT64_C(0x91a3b7c5d2e49061);
    unsigned i;
    for (i = 0; i < 25000; ++i) {
        uint64_t now, current, target, previous;
        int has_previous, result;
        mat_identity id;
        mat_error error;
        random ^= random << 13;
        random ^= random >> 7;
        random ^= random << 17;
        now = random;
        if (now < MAT_EPOCH_UNIX_MS) now = MAT_EPOCH_UNIX_MS;
        current = (now - MAT_EPOCH_UNIX_MS) / MAT_ID_INTERVAL_MS;
        has_previous = (int)(i % 2u);
        previous = current + (uint64_t)(i % 5u);
        target = has_previous ? previous + 1 : current;
        while (target % MAT_ID_MODULUS == 0 || target % MAT_ID_MODULUS == MAT_ID_MODULUS - 1) {
            ++target;
        }
        result = mat_identity_next(now, has_previous, previous, &id, &error);
        if (target == current) {
            CHECK(result == 1);
            CHECK(id.slot == current && id.device_id == current % MAT_ID_MODULUS);
            CHECK(id.cycle == current / MAT_ID_MODULUS);
            CHECK(id.wait_until_unix_ms == 0);
        } else if (target > (UINT64_MAX - MAT_EPOCH_UNIX_MS) / MAT_ID_INTERVAL_MS) {
            CHECK(result == -1);
            CHECK(id.device_id == 0 && id.wait_until_unix_ms == 0);
        } else {
            CHECK(result == 0);
            CHECK(id.slot == 0 && id.device_id == 0);
            CHECK(id.wait_until_unix_ms == MAT_EPOCH_UNIX_MS + target * MAT_ID_INTERVAL_MS);
            CHECK(id.wait_until_unix_ms > now);
        }
    }
}

static int same_state(const mat_id_journal_state *a, const mat_id_journal_state *b)
{
    return a->record_count == b->record_count && a->last_slot == b->last_slot &&
           a->last_utc_ms == b->last_utc_ms && a->chain_crc == b->chain_crc &&
           a->initialized == b->initialized;
}

/* Fault fixtures deliberately recompute checksums to reach semantic validation.
 * This is not a signing operation: the journal is not a hostile-user boundary. */
static void test_u64(uint8_t *bytes, uint64_t value)
{
    unsigned i;
    for (i = 0; i < 8; ++i) bytes[i] = (uint8_t)(value >> (8u * i));
}

static void fix_record_checksum(uint8_t bytes[MAT_ID_JOURNAL_RECORD_BYTES])
{
    uint32_t crc = UINT32_C(0xffffffff);
    unsigned i, bit;
    for (i = 0; i < 32; ++i) {
        crc ^= bytes[i];
        for (bit = 0; bit < 8; ++bit) {
            if (crc & 1u) crc = (crc >> 1) ^ UINT32_C(0xedb88320);
            else crc >>= 1;
        }
    }
    crc = ~crc;
    for (i = 0; i < 4; ++i) {
        bytes[32 + i] = (uint8_t)(crc >> (8u * i));
        bytes[36 + i] = (uint8_t)((~crc) >> (8u * i));
    }
}

static void expect_bad_record(const uint8_t *bytes, size_t length,
                               mat_id_journal_state *state)
{
    mat_id_journal_state before = *state;
    mat_error error;
    CHECK(mat_id_journal_read(bytes, length, state, &error) == -1);
    CHECK(error.message[0] != '\0');
    CHECK(same_state(state, &before));
}

static void test_journal(void)
{
    uint8_t header[MAT_ID_JOURNAL_HEADER_BYTES + 1];
    uint8_t changed_header[MAT_ID_JOURNAL_HEADER_BYTES + 1];
    uint8_t first[MAT_ID_JOURNAL_RECORD_BYTES + 1];
    uint8_t second[MAT_ID_JOURNAL_RECORD_BYTES + 1];
    uint8_t corrupt[MAT_ID_JOURNAL_RECORD_BYTES + 1];
    mat_id_journal_state initial, state, saved;
    mat_identity id;
    mat_error error;
    unsigned i, bit;

    memset(header, 0, sizeof header);
    memset(first, 0, sizeof first);
    memset(second, 0, sizeof second);
    memset(&initial, 0, sizeof initial);
    mat_id_journal_header(NULL);
    mat_id_journal_header(header);
    CHECK(mat_id_journal_begin(header, MAT_ID_JOURNAL_HEADER_BYTES, &initial, &error) == 1);
    CHECK(initial.record_count == 0 && initial.initialized == 1);
    CHECK(initial.last_slot == 0 && initial.last_utc_ms == 0);
    state = initial;
    for (i = 0; i < MAT_ID_JOURNAL_HEADER_BYTES; ++i) {
        CHECK(mat_id_journal_begin(header, i, &state, &error) == -1);
        CHECK(same_state(&state, &initial));
        for (bit = 0; bit < 8; ++bit) {
            memcpy(changed_header, header, sizeof header);
            changed_header[i] ^= (uint8_t)(1u << bit);
            CHECK(mat_id_journal_begin(changed_header, MAT_ID_JOURNAL_HEADER_BYTES, &state, &error) == -1);
            CHECK(same_state(&state, &initial));
        }
    }
    CHECK(mat_id_journal_begin(header, sizeof header, &state, &error) == -1);
    CHECK(mat_id_journal_begin(NULL, MAT_ID_JOURNAL_HEADER_BYTES, &state, &error) == -1);
    CHECK(mat_id_journal_begin(header, MAT_ID_JOURNAL_HEADER_BYTES, NULL, &error) == -1);

    CHECK(mat_identity_next(slot_time(1) + 1234, 0, 0, &id, &error) == 1);
    CHECK(mat_id_journal_encode(&initial, &id, slot_time(1) + 1234, first, &error) == 1);
    CHECK(mat_id_journal_read(first, MAT_ID_JOURNAL_RECORD_BYTES, &state, &error) == 1);
    CHECK(state.record_count == 1 && state.last_slot == 1);
    CHECK(state.last_utc_ms == slot_time(1) + 1234);
    saved = state;
    expect_bad_record(first, MAT_ID_JOURNAL_RECORD_BYTES, &state); /* replay */
    CHECK(mat_id_journal_encode(&state, &id, slot_time(1) + 1234, second, &error) == -1);

    /* Same low ID, different full slot and cycle: explicitly permitted. */
    CHECK(mat_identity_next(slot_time(MAT_ID_MODULUS + 1), 1, state.last_slot, &id, &error) == 1);
    CHECK(id.device_id == 1 && id.cycle == 1);
    CHECK(mat_id_journal_encode(&state, &id, slot_time(MAT_ID_MODULUS + 1), second, &error) == 1);
    CHECK(mat_id_journal_read(second, MAT_ID_JOURNAL_RECORD_BYTES, &state, &error) == 1);
    CHECK(state.record_count == 2 && state.last_slot == MAT_ID_MODULUS + 1);
    CHECK(mat_id_journal_encode(&saved, &id, slot_time(MAT_ID_MODULUS + 2), corrupt, &error) == -1);
    ++id.device_id;
    CHECK(mat_id_journal_encode(&saved, &id, slot_time(MAT_ID_MODULUS + 1), corrupt, &error) == -1);
    --id.device_id;
    id.wait_until_unix_ms = 1;
    CHECK(mat_id_journal_encode(&saved, &id, slot_time(MAT_ID_MODULUS + 1), corrupt, &error) == -1);

    state = saved;
    for (i = 0; i < MAT_ID_JOURNAL_RECORD_BYTES; ++i) {
        expect_bad_record(second, i, &state);
        for (bit = 0; bit < 8; ++bit) {
            memcpy(corrupt, second, sizeof second);
            corrupt[i] ^= (uint8_t)(1u << bit);
            expect_bad_record(corrupt, MAT_ID_JOURNAL_RECORD_BYTES, &state);
        }
    }
    expect_bad_record(second, sizeof second, &state);
    expect_bad_record(NULL, MAT_ID_JOURNAL_RECORD_BYTES, &state);
    expect_bad_record(second, MAT_ID_JOURNAL_RECORD_BYTES, &initial); /* omitted predecessor */

    memcpy(corrupt, second, sizeof second);
    test_u64(corrupt + 4, 7); /* reordered sequence, valid CRC */
    fix_record_checksum(corrupt);
    expect_bad_record(corrupt, MAT_ID_JOURNAL_RECORD_BYTES, &state);
    memcpy(corrupt, second, sizeof second);
    test_u64(corrupt + 12, 1);
    test_u64(corrupt + 20, slot_time(1)); /* duplicate full slot, valid CRC */
    fix_record_checksum(corrupt);
    expect_bad_record(corrupt, MAT_ID_JOURNAL_RECORD_BYTES, &state);
    memcpy(corrupt, second, sizeof second);
    test_u64(corrupt + 12, MAT_ID_MODULUS);
    test_u64(corrupt + 20, slot_time(MAT_ID_MODULUS)); /* reserved zero */
    fix_record_checksum(corrupt);
    expect_bad_record(corrupt, MAT_ID_JOURNAL_RECORD_BYTES, &state);
    memcpy(corrupt, second, sizeof second);
    test_u64(corrupt + 12, MAT_ID_MODULUS - 1);
    test_u64(corrupt + 20, slot_time(MAT_ID_MODULUS - 1)); /* reserved FFFFFF */
    fix_record_checksum(corrupt);
    expect_bad_record(corrupt, MAT_ID_JOURNAL_RECORD_BYTES, &state);
    memcpy(corrupt, second, sizeof second);
    test_u64(corrupt + 20, slot_time(MAT_ID_MODULUS + 2)); /* UTC does not match slot */
    fix_record_checksum(corrupt);
    expect_bad_record(corrupt, MAT_ID_JOURNAL_RECORD_BYTES, &state);
    memcpy(corrupt, second, sizeof second);
    test_u64(corrupt + 20, MAT_EPOCH_UNIX_MS - 1);
    fix_record_checksum(corrupt);
    expect_bad_record(corrupt, MAT_ID_JOURNAL_RECORD_BYTES, &state);
    memcpy(corrupt, second, sizeof second);
    test_u64(corrupt + 12, UINT64_MAX);
    fix_record_checksum(corrupt);
    expect_bad_record(corrupt, MAT_ID_JOURNAL_RECORD_BYTES, &state);
    state.record_count = UINT64_MAX;
    expect_bad_record(second, MAT_ID_JOURNAL_RECORD_BYTES, &state);
    state.initialized = 0;
    expect_bad_record(second, MAT_ID_JOURNAL_RECORD_BYTES, &state);
}

int main(void)
{
    test_boundaries();
    test_waiting_and_rollback();
    test_sampled_arithmetic();
    test_journal();
    printf("identity: %lu checks passed (UTC20, wrap, rollback, journal faults)\n", checks);
    return 0;
}
