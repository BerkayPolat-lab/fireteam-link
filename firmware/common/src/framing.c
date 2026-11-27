#include "fl/framing.h"

#include <string.h>

#define FL_RAW_MIN 4u /* type, seq, crc16 */

uint16_t fl_crc16_ccitt_false(const uint8_t *data, size_t len)
{
    uint16_t crc = (uint16_t)FL_FRAMING_CRC_INIT;
    for (size_t i = 0; i < len; i++) {
        crc = (uint16_t)(crc ^ ((uint32_t)data[i] << 8));
        for (int bit = 0; bit < 8; bit++) {
            uint32_t shifted = (uint32_t)crc << 1;
            crc = (uint16_t)((crc & 0x8000u) ? (shifted ^ FL_FRAMING_CRC_POLY) : shifted);
        }
    }
    return crc;
}

size_t fl_cobs_encode(const uint8_t *in, size_t len, uint8_t *out)
{
    size_t out_len = 1;
    size_t code_index = 0;
    uint8_t code = 1;
    out[0] = 0;
    for (size_t i = 0; i < len; i++) {
        uint8_t byte = in[i];
        if (byte != 0) {
            out[out_len++] = byte;
            code++;
        }
        if (byte == 0 || code == 0xFF) {
            out[code_index] = code;
            code = 1;
            code_index = out_len;
            if (byte == 0 || i < len - 1) {
                out[out_len++] = 0;
            }
        }
    }
    if (code_index < out_len) {
        out[code_index] = code;
    }
    return out_len;
}

int fl_cobs_decode(const uint8_t *in, size_t len, uint8_t *out, size_t out_cap)
{
    size_t out_len = 0;
    size_t i = 0;
    while (i < len) {
        uint8_t code = in[i];
        if (code == 0) {
            return -1;
        }
        size_t end = i + code;
        if (end > len) {
            return -1;
        }
        for (size_t j = i + 1; j < end; j++) {
            if (in[j] == 0 || out_len >= out_cap) {
                return -1;
            }
            out[out_len++] = in[j];
        }
        i = end;
        if (code != 0xFF && i < len) {
            if (out_len >= out_cap) {
                return -1;
            }
            out[out_len++] = 0;
        }
    }
    return (int)out_len;
}

size_t fl_frame_encode(uint8_t frame_type, uint8_t seq, const uint8_t *payload, size_t len,
                       uint8_t out[FL_FRAMING_MAX_ENCODED])
{
    if (len > FL_FRAMING_MAX_PAYLOAD) {
        return 0;
    }
    uint8_t raw[FL_FRAME_RAW_MAX];
    raw[0] = frame_type;
    raw[1] = seq;
    if (len > 0) {
        memcpy(&raw[2], payload, len);
    }
    uint16_t crc = fl_crc16_ccitt_false(raw, len + 2);
    raw[len + 2] = (uint8_t)(crc & 0xFFu);
    raw[len + 3] = (uint8_t)(crc >> 8);
    size_t n = fl_cobs_encode(raw, len + 4, out);
    out[n++] = 0;
    return n;
}

bool fl_frame_type_known(uint8_t frame_type)
{
    return frame_type >= FL_FRAME_TYPES_RADIO_RX && frame_type <= FL_FRAME_TYPES_HELLO_REQ;
}

void fl_frame_decoder_init(fl_frame_decoder_t *dec)
{
    memset(dec, 0, sizeof(*dec));
}

static bool finish(fl_frame_decoder_t *dec, fl_frame_t *out)
{
    uint8_t raw[FL_FRAME_RAW_MAX];
    int n = fl_cobs_decode(dec->buf, dec->len, raw, sizeof(raw));
    if (n < 0) {
        dec->stats.cobs_errors++;
        return false;
    }
    size_t raw_len = (size_t)n;
    if (raw_len < FL_RAW_MIN) {
        dec->stats.short_frames++;
        return false;
    }
    uint16_t crc = (uint16_t)(raw[raw_len - 2] | (raw[raw_len - 1] << 8));
    if (fl_crc16_ccitt_false(raw, raw_len - 2) != crc) {
        dec->stats.crc_errors++;
        return false;
    }
    if (!fl_frame_type_known(raw[0])) {
        dec->stats.unknown_types++;
        return false;
    }
    dec->stats.frames++;
    out->type = raw[0];
    out->seq = raw[1];
    out->len = (uint16_t)(raw_len - FL_RAW_MIN);
    memcpy(out->payload, &raw[2], out->len);
    return true;
}

bool fl_frame_decoder_push(fl_frame_decoder_t *dec, uint8_t byte, fl_frame_t *out)
{
    if (byte != 0) {
        if (dec->discarding) {
            return false;
        }
        if (dec->len >= FL_FRAME_BODY_MAX) {
            dec->stats.overflows++;
            dec->len = 0;
            dec->discarding = true;
            return false;
        }
        dec->buf[dec->len++] = byte;
        return false;
    }
    if (dec->discarding) {
        dec->discarding = false;
        return false;
    }
    if (dec->len == 0) {
        return false;
    }
    bool ok = finish(dec, out);
    dec->len = 0;
    return ok;
}
