/* LoRa packet codec and receive checks (spec sections 3 and 4, decisions 0002, 0008, 0009). */
#include "fl/packet.h"

#include <string.h>

#include "fl/aead.h"

/* Derived sizes must agree with the generated constants (decision 0034). */
_Static_assert(FL_PACKET_HEADER_LEN == 10u, "header is 10 bytes");
_Static_assert(FL_PACKET_AAD_LEN == 8u, "AAD is the first 8 header bytes");
_Static_assert(FL_BODY_LEN_STATUS == 4u + 4u + 4u + 2u + 1u + 1u + 2u + 1u, "STATUS body layout");
_Static_assert(FL_BODY_LEN_SOS == 2u + 1u + 4u + 4u + 4u + 1u, "SOS body layout");
_Static_assert(FL_BODY_LEN_MAN_DOWN == FL_BODY_LEN_SOS, "MAN_DOWN shares the SOS layout");
_Static_assert(FL_BODY_LEN_EVENT_ACK == 2u + 1u, "EVENT_ACK body layout");
_Static_assert(FL_BODY_LEN_COMMAND_MIN == 2u + 1u + 1u, "COMMAND head layout");
_Static_assert(FL_BODY_LEN_COMMAND_MAX == FL_BODY_LEN_COMMAND_MIN + FL_PACKET_MAX_COMMAND_TEXT,
               "COMMAND body with the longest text");
_Static_assert(FL_BODY_LEN_COMMAND_ACK == 2u + 1u, "COMMAND_ACK body layout");
_Static_assert(FL_PACKET_MAX_PACKET_LEN ==
                   FL_PACKET_HEADER_LEN + FL_BODY_LEN_COMMAND_MAX + FL_PACKET_TAG_LEN,
               "longest packet is a COMMAND with 48 characters");
_Static_assert(FL_PACKET_HOP_LIMIT <= 3u, "hop_limit fits in two bits");

static const char *const RESULT_NAMES[FL_REJECT_COUNT] = {
    [FL_RX_OK] = "ok",
    [FL_REJECT_TRUNCATED] = "truncated",
    [FL_REJECT_TRAILING_BYTES] = "trailing_bytes",
    [FL_REJECT_UNSUPPORTED_VERSION] = "unsupported_version",
    [FL_REJECT_UNKNOWN_TYPE] = "unknown_type",
    [FL_REJECT_RESERVED_BITS] = "reserved_bits",
    [FL_REJECT_HOP_FIELDS] = "hop_fields",
    [FL_REJECT_WRONG_NETWORK] = "wrong_network",
    [FL_REJECT_SENDER_OR_DIRECTION] = "sender_or_direction",
    [FL_REJECT_DUPLICATE] = "duplicate",
    [FL_REJECT_STALE] = "stale",
    [FL_REJECT_AUTH_FAILED] = "auth_failed",
    [FL_REJECT_BODY_INVALID] = "body_invalid",
};

const char *fl_rx_result_name(fl_rx_result_t result)
{
    return (unsigned)result < FL_REJECT_COUNT ? RESULT_NAMES[result] : "unknown";
}

/* Little-endian field access. */
static void put16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
    p[2] = (uint8_t)(v >> 16);
    p[3] = (uint8_t)(v >> 24);
}

static uint16_t get16(const uint8_t *p)
{
    return (uint16_t)(p[0] | (p[1] << 8));
}

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

/* Two's complement conversions. Signed to unsigned is defined by C (modulo 2^32); unsigned to
 * signed is not, so it goes through int64_t. */
static uint32_t from_i32(int32_t v)
{
    return (uint32_t)v;
}

static int32_t to_i32(uint32_t v)
{
    return v <= INT32_MAX ? (int32_t)v : (int32_t)((int64_t)v - 4294967296LL);
}

bool fl_msg_type_known(uint8_t type)
{
    return type >= FL_MSG_STATUS && type <= FL_MSG_COMMAND_ACK;
}

bool fl_msg_is_uplink(uint8_t type)
{
    return type == FL_MSG_STATUS || type == FL_MSG_SOS || type == FL_MSG_MAN_DOWN ||
           type == FL_MSG_COMMAND_ACK;
}

uint8_t fl_msg_direction(uint8_t type)
{
    return fl_msg_is_uplink(type) ? FL_DIRECTIONS_UPLINK : FL_DIRECTIONS_DOWNLINK;
}

size_t fl_msg_body_len(uint8_t type)
{
    switch (type) {
    case FL_MSG_STATUS:
        return FL_BODY_LEN_STATUS;
    case FL_MSG_SOS:
        return FL_BODY_LEN_SOS;
    case FL_MSG_MAN_DOWN:
        return FL_BODY_LEN_MAN_DOWN;
    case FL_MSG_EVENT_ACK:
        return FL_BODY_LEN_EVENT_ACK;
    case FL_MSG_COMMAND_ACK:
        return FL_BODY_LEN_COMMAND_ACK;
    default:
        return 0;
    }
}

void fl_header_encode(const fl_header_t *h, uint8_t out[FL_PACKET_HEADER_LEN])
{
    out[0] = (uint8_t)(((h->version & 0x07u) << 5) | (h->type & 0x1Fu));
    out[1] = h->net_id;
    out[2] = h->src;
    out[3] = h->dst;
    put32(&out[4], h->counter);
    out[8] = (uint8_t)((h->hop_count & 0x03u) | ((h->hop_limit & 0x03u) << 2));
    out[9] = h->last_hop;
}

fl_rx_result_t fl_header_parse(const uint8_t *packet, size_t len, int expected_net_id,
                               fl_header_t *out)
{
    if (len < FL_PACKET_HEADER_LEN) {
        return FL_REJECT_TRUNCATED;
    }
    fl_header_t h = {
        .version = (uint8_t)(packet[0] >> 5),
        .type = (uint8_t)(packet[0] & 0x1Fu),
        .net_id = packet[1],
        .src = packet[2],
        .dst = packet[3],
        .counter = get32(&packet[4]),
        .hop_count = (uint8_t)(packet[8] & 0x03u),
        .hop_limit = (uint8_t)((packet[8] >> 2) & 0x03u),
        .last_hop = packet[9],
    };
    *out = h; /* also on a reject, for logging; only FL_RX_OK means the fields are valid */
    if (len < FL_PACKET_HEADER_LEN + FL_PACKET_TAG_LEN) {
        return FL_REJECT_TRUNCATED;
    }
    if (h.version != FL_PACKET_PROTOCOL_VERSION) {
        return FL_REJECT_UNSUPPORTED_VERSION;
    }
    if (!fl_msg_type_known(h.type)) {
        return FL_REJECT_UNKNOWN_TYPE;
    }
    if (packet[8] & 0xF0u) {
        return FL_REJECT_RESERVED_BITS;
    }
    if (h.hop_limit > FL_PACKET_HOP_LIMIT || h.hop_count > h.hop_limit) {
        return FL_REJECT_HOP_FIELDS;
    }
    if (expected_net_id >= 0 && h.net_id != (uint8_t)expected_net_id) {
        return FL_REJECT_WRONG_NETWORK;
    }
    size_t body_len = len - FL_PACKET_HEADER_LEN - FL_PACKET_TAG_LEN;
    size_t low = fl_msg_body_len(h.type);
    size_t high = low;
    if (h.type == FL_MSG_COMMAND) {
        /* text_len is encrypted, so only the bounds can be checked before decryption. */
        low = FL_BODY_LEN_COMMAND_MIN;
        high = FL_BODY_LEN_COMMAND_MAX;
    }
    if (body_len < low) {
        return FL_REJECT_TRUNCATED;
    }
    if (body_len > high) {
        return FL_REJECT_TRAILING_BYTES;
    }
    return FL_RX_OK;
}

static bool is_tracker(uint8_t id)
{
    return id >= FL_PACKET_TRACKER_ID_MIN && id <= FL_PACKET_TRACKER_ID_MAX;
}

fl_rx_result_t fl_check_addressing(const fl_header_t *h)
{
    bool ok;
    if (fl_msg_is_uplink(h->type)) {
        ok = is_tracker(h->src) && h->dst == FL_PACKET_ADDR_COMMAND_POST;
    } else {
        ok = h->src == FL_PACKET_ADDR_COMMAND_POST && is_tracker(h->dst);
    }
    return ok ? FL_RX_OK : FL_REJECT_SENDER_OR_DIRECTION;
}

fl_rx_result_t fl_check_receiver(const fl_header_t *h, uint8_t self_id)
{
    bool ok;
    if (self_id == FL_PACKET_ADDR_COMMAND_POST) {
        ok = fl_msg_is_uplink(h->type) && is_tracker(h->src) &&
             h->dst == FL_PACKET_ADDR_COMMAND_POST;
    } else {
        ok = !fl_msg_is_uplink(h->type) && h->src == FL_PACKET_ADDR_COMMAND_POST &&
             h->dst == self_id;
    }
    return ok ? FL_RX_OK : FL_REJECT_SENDER_OR_DIRECTION;
}

void fl_nonce_build(uint8_t direction, uint8_t net_id, uint8_t src, uint8_t dst, uint32_t counter,
                    uint8_t out[FL_PACKET_NONCE_LEN])
{
    out[0] = direction;
    out[1] = net_id;
    out[2] = src;
    out[3] = dst;
    out[4] = out[5] = out[6] = out[7] = 0;
    put32(&out[8], counter);
}

static bool printable(const uint8_t *text, size_t len)
{
    for (size_t i = 0; i < len; i++) {
        if (text[i] < FL_PACKET_COMMAND_TEXT_MIN_BYTE || text[i] > FL_PACKET_COMMAND_TEXT_MAX_BYTE) {
            return false;
        }
    }
    return true;
}

size_t fl_body_encode(const fl_body_t *body, uint8_t out[FL_BODY_MAX])
{
    switch (body->type) {
    case FL_MSG_STATUS: {
        const fl_status_body_t *s = &body->u.status;
        put32(&out[0], s->fix_time);
        put32(&out[4], from_i32(s->lat_e7));
        put32(&out[8], from_i32(s->lon_e7));
        put16(&out[12], s->speed_cms);
        out[14] = s->hdop_x10;
        out[15] = s->sats;
        put16(&out[16], s->battery_mv);
        out[18] = s->flags;
        return FL_BODY_LEN_STATUS;
    }
    case FL_MSG_SOS:
    case FL_MSG_MAN_DOWN: {
        const fl_urgent_body_t *u = &body->u.urgent;
        put16(&out[0], u->event_id);
        out[2] = u->attempt;
        put32(&out[3], u->fix_time);
        put32(&out[7], from_i32(u->lat_e7));
        put32(&out[11], from_i32(u->lon_e7));
        out[15] = u->flags;
        return FL_BODY_LEN_SOS;
    }
    case FL_MSG_EVENT_ACK:
        put16(&out[0], body->u.event_ack.event_id);
        out[2] = body->u.event_ack.event_type;
        return FL_BODY_LEN_EVENT_ACK;
    case FL_MSG_COMMAND: {
        const fl_command_body_t *c = &body->u.command;
        if (c->text_len > FL_PACKET_MAX_COMMAND_TEXT || !printable(c->text, c->text_len)) {
            return 0;
        }
        put16(&out[0], c->cmd_id);
        out[2] = c->attempt;
        out[3] = c->text_len;
        memcpy(&out[4], c->text, c->text_len);
        return FL_BODY_LEN_COMMAND_MIN + c->text_len;
    }
    case FL_MSG_COMMAND_ACK:
        put16(&out[0], body->u.command_ack.cmd_id);
        out[2] = body->u.command_ack.result;
        return FL_BODY_LEN_COMMAND_ACK;
    default:
        return 0;
    }
}

static bool coordinates_ok(int32_t lat_e7, int32_t lon_e7)
{
    return lat_e7 >= -FL_LAT_E7_LIMIT && lat_e7 <= FL_LAT_E7_LIMIT && lon_e7 >= -FL_LON_E7_LIMIT &&
           lon_e7 <= FL_LON_E7_LIMIT;
}

fl_rx_result_t fl_body_decode(uint8_t type, const uint8_t *p, size_t len, fl_body_t *out)
{
    memset(out, 0, sizeof(*out));
    out->type = type;
    size_t expected = fl_msg_body_len(type);
    if (type == FL_MSG_COMMAND) {
        if (len < FL_BODY_LEN_COMMAND_MIN || len > FL_BODY_LEN_COMMAND_MAX) {
            return FL_REJECT_BODY_INVALID;
        }
    } else if (expected == 0 || len != expected) {
        return FL_REJECT_BODY_INVALID;
    }
    switch (type) {
    case FL_MSG_STATUS: {
        fl_status_body_t *s = &out->u.status;
        s->fix_time = get32(&p[0]);
        s->lat_e7 = to_i32(get32(&p[4]));
        s->lon_e7 = to_i32(get32(&p[8]));
        s->speed_cms = get16(&p[12]);
        s->hdop_x10 = p[14];
        s->sats = p[15];
        s->battery_mv = get16(&p[16]);
        s->flags = p[18];
        /* STATUS reports the current fix: FIX_VALID exactly when fix_time is not 0. */
        bool fix_valid = (s->flags & FL_FLAG_FIX_VALID) != 0;
        if (fix_valid != (s->fix_time != 0) || !coordinates_ok(s->lat_e7, s->lon_e7)) {
            return FL_REJECT_BODY_INVALID;
        }
        return FL_RX_OK;
    }
    case FL_MSG_SOS:
    case FL_MSG_MAN_DOWN: {
        fl_urgent_body_t *u = &out->u.urgent;
        u->event_id = get16(&p[0]);
        u->attempt = p[2];
        u->fix_time = get32(&p[3]);
        u->lat_e7 = to_i32(get32(&p[7]));
        u->lon_e7 = to_i32(get32(&p[11]));
        u->flags = p[15];
        if (u->event_id == 0 || u->attempt == 0) {
            return FL_REJECT_BODY_INVALID;
        }
        /* The last valid fix may be older than a fix since lost: FIX_VALID only implies a time. */
        if (((u->flags & FL_FLAG_FIX_VALID) && u->fix_time == 0) ||
            !coordinates_ok(u->lat_e7, u->lon_e7)) {
            return FL_REJECT_BODY_INVALID;
        }
        return FL_RX_OK;
    }
    case FL_MSG_EVENT_ACK: {
        fl_event_ack_body_t *a = &out->u.event_ack;
        a->event_id = get16(&p[0]);
        a->event_type = p[2];
        bool type_ok = a->event_type == FL_MSG_SOS || a->event_type == FL_MSG_MAN_DOWN;
        return type_ok && a->event_id != 0 ? FL_RX_OK : FL_REJECT_BODY_INVALID;
    }
    case FL_MSG_COMMAND: {
        fl_command_body_t *c = &out->u.command;
        c->cmd_id = get16(&p[0]);
        c->attempt = p[2];
        c->text_len = p[3];
        size_t text_len = len - FL_BODY_LEN_COMMAND_MIN;
        if (c->text_len != text_len || c->cmd_id == 0 || c->attempt == 0) {
            return FL_REJECT_BODY_INVALID;
        }
        memcpy(c->text, &p[4], text_len); /* shown with '?' for bytes outside 0x20 to 0x7E */
        return FL_RX_OK;
    }
    case FL_MSG_COMMAND_ACK: {
        fl_command_ack_body_t *a = &out->u.command_ack;
        a->cmd_id = get16(&p[0]);
        a->result = p[2];
        bool result_ok = a->result == FL_COMMAND_ACK_RESULTS_ACCEPTED ||
                         a->result == FL_COMMAND_ACK_RESULTS_DUPLICATE;
        return result_ok && a->cmd_id != 0 ? FL_RX_OK : FL_REJECT_BODY_INVALID;
    }
    default:
        return FL_REJECT_BODY_INVALID;
    }
}

static void nonce_for(const uint8_t *header_bytes, uint8_t direction,
                      uint8_t nonce[FL_PACKET_NONCE_LEN])
{
    fl_nonce_build(direction, header_bytes[1], header_bytes[2], header_bytes[3],
                   get32(&header_bytes[4]), nonce);
}

size_t fl_packet_seal(const uint8_t key[FL_PACKET_KEY_LEN], const fl_header_t *header,
                      const fl_body_t *body, uint8_t out[FL_PACKET_MAX_PACKET_LEN])
{
    if (body->type != header->type) {
        return 0;
    }
    uint8_t plaintext[FL_BODY_MAX];
    size_t body_len = fl_body_encode(body, plaintext);
    if (body_len == 0) {
        return 0;
    }
    fl_header_encode(header, out);
    uint8_t nonce[FL_PACKET_NONCE_LEN];
    nonce_for(out, fl_msg_direction(header->type), nonce);
    uint8_t *ciphertext = &out[FL_PACKET_HEADER_LEN];
    bool ok = fl_aead_seal(key, nonce, out, FL_PACKET_AAD_LEN, plaintext, body_len, ciphertext,
                           &ciphertext[body_len]);
    memset(plaintext, 0, sizeof(plaintext));
    return ok ? FL_PACKET_HEADER_LEN + body_len + FL_PACKET_TAG_LEN : 0;
}

fl_rx_result_t fl_packet_open(const uint8_t key[FL_PACKET_KEY_LEN], const uint8_t *packet,
                              size_t len, const fl_header_t *header, uint8_t *plaintext,
                              size_t *plaintext_len)
{
    size_t body_len = len - FL_PACKET_HEADER_LEN - FL_PACKET_TAG_LEN;
    uint8_t nonce[FL_PACKET_NONCE_LEN];
    nonce_for(packet, fl_msg_direction(header->type), nonce);
    bool ok = fl_aead_open(key, nonce, packet, FL_PACKET_AAD_LEN, &packet[FL_PACKET_HEADER_LEN],
                           body_len, &packet[FL_PACKET_HEADER_LEN + body_len], plaintext);
    *plaintext_len = ok ? body_len : 0;
    return ok ? FL_RX_OK : FL_REJECT_AUTH_FAILED;
}

void fl_packet_relayed_copy(const uint8_t *packet, size_t len, uint8_t relay_id, uint8_t *out)
{
    memmove(out, packet, len);
    uint8_t hop_count = (uint8_t)((packet[8] & 0x03u) + 1u);
    out[8] = (uint8_t)((packet[8] & 0x0Cu) | (hop_count & 0x03u));
    out[9] = relay_id;
}
