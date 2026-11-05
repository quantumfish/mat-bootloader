#ifndef MAT_IDENTITY_INTERNAL_H
#define MAT_IDENTITY_INTERNAL_H

#include "mat_boottool.h"

/* Private on-disk codec, shared with native fault tests. No filesystem access.
 * Integers have an explicit little-endian representation, never a C layout. */
#define MAT_ID_JOURNAL_HEADER_BYTES 32u
#define MAT_ID_JOURNAL_RECORD_BYTES 40u

typedef struct {
    uint64_t record_count;
    uint64_t last_slot;
    uint64_t last_utc_ms;
    uint32_t chain_crc;
    unsigned initialized;
} mat_id_journal_state;

void mat_id_journal_header(uint8_t output[MAT_ID_JOURNAL_HEADER_BYTES]);
int mat_id_journal_begin(const uint8_t *bytes, size_t length,
                         mat_id_journal_state *state, mat_error *error);
/* On rejection, a previously validated state remains unchanged. */
int mat_id_journal_read(const uint8_t *bytes, size_t length,
                        mat_id_journal_state *state, mat_error *error);
int mat_id_journal_encode(const mat_id_journal_state *state,
                          const mat_identity *identity, uint64_t utc_ms,
                          uint8_t output[MAT_ID_JOURNAL_RECORD_BYTES],
                          mat_error *error);

#endif
