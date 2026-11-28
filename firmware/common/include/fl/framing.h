/*
 * Serial framing between the gateway and the Pi (spec section 6, decision 0003).
 *
 * On the wire: COBS(frame_type u8 | seq u8 | payload 0..255 | crc16 LE) followed by 0x00.
 * Byte-identical with commandpost/src/fireteam_link/protocol/framing.py and checked against
 * protocol/test-vectors/frames.json by the p2_framing host test.
 */
#ifndef FL_FRAMING_H
#define FL_FRAMING_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "fl/constants.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Decoded frame: type, seq, payload, CRC. */
#define FL_FRAME_RAW_MAX (2u + FL_FRAMING_MAX_PAYLOAD + 2u)
/* Longest encoded frame before its delimiter. */
#define FL_FRAME_BODY_MAX (FL_FRAMING_MAX_ENCODED - 1u)

uint16_t fl_crc16_ccitt_false(const uint8_t *data, size_t len);

/* Canonical COBS (no trailing 0x01 after a final run of 254). `out` holds at least
 * len + len / 254 + 1 bytes. Returns the encoded length, without a delimiter. */
size_t fl_cobs_encode(const uint8_t *in, size_t len, uint8_t *out);

/* Returns the decoded length, or -1 if the input is not valid COBS or does not fit. */
int fl_cobs_decode(const uint8_t *in, size_t len, uint8_t *out, size_t out_cap);

/* Encodes a frame including the trailing 0x00 into `out`. Returns the encoded length, or 0 if
 * the payload is longer than FL_FRAMING_MAX_PAYLOAD. */
size_t fl_frame_encode(uint8_t frame_type, uint8_t seq, const uint8_t *payload, size_t len,
                       uint8_t out[FL_FRAMING_MAX_ENCODED]);

bool fl_frame_type_known(uint8_t frame_type);

typedef struct {
    uint8_t type;
    uint8_t seq;
    uint16_t len;
    uint8_t payload[FL_FRAMING_MAX_PAYLOAD];
} fl_frame_t;

typedef struct {
    uint32_t frames;
    uint32_t crc_errors;
    uint32_t cobs_errors;
    uint32_t short_frames;
    uint32_t overflows;
    uint32_t unknown_types;
} fl_frame_stats_t;

/* Incremental decoder. A frame longer than FL_FRAME_BODY_MAX is discarded up to the next
 * delimiter, so garbage never costs the valid frame that follows. */
typedef struct {
    uint8_t buf[FL_FRAME_BODY_MAX];
    size_t len;
    bool discarding;
    fl_frame_stats_t stats;
} fl_frame_decoder_t;

void fl_frame_decoder_init(fl_frame_decoder_t *dec);

/* Feeds one byte. Returns true when a valid frame completes; it is written to `out`. */
bool fl_frame_decoder_push(fl_frame_decoder_t *dec, uint8_t byte, fl_frame_t *out);

#ifdef __cplusplus
}
#endif

#endif /* FL_FRAMING_H */
