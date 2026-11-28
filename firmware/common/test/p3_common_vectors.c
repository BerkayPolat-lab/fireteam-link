/*
 * P3-R01: the shared protocol code in firmware/common produces and accepts exactly the bytes in
 * every Phase 1 vector (decisions 0001, 0002, 0003, 0007, 0008, 0009, 0010, 0011, 0034, 0035).
 *
 * The committed JSON files in protocol/test-vectors/ are read at run time, so they stay the only
 * contract. Pi-side negative vectors (receiver 0) run through the command post's receive order
 * with the keystore of the vectors (trackers 2 and 3 enabled).
 */
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "fakes.h"
#include "fl/aead.h"
#include "fl/constants.h"
#include "fl/packet.h"
#include "fl/relay.h"
#include "fl/replay.h"
#include "fl_test.h"
#include "fl_tracker/store.h"
#include "framing_vectors.h"

#define REQ "P3-R01"

static cJSON *packets, *nonces, *replay, *relay, *ids, *frames, *constants;

static cJSON *load(const char *path)
{
    char *text = fl_test_read_file(path);
    cJSON *json = cJSON_Parse(text);
    free(text);
    return json;
}

static const cJSON *item(const cJSON *obj, const char *name)
{
    const cJSON *it = cJSON_GetObjectItemCaseSensitive(obj, name);
    TEST_ASSERT_NOT_NULL_MESSAGE(it, name);
    return it;
}

static int64_t num(const cJSON *obj, const char *name)
{
    return (int64_t)item(obj, name)->valuedouble;
}

static const char *str(const cJSON *obj, const char *name)
{
    const cJSON *it = item(obj, name);
    TEST_ASSERT_TRUE_MESSAGE(cJSON_IsString(it), name);
    return it->valuestring;
}

static int hex(const cJSON *obj, const char *name, uint8_t *out, int cap)
{
    int n = fl_test_unhex(str(obj, name), out, cap);
    TEST_ASSERT_TRUE_MESSAGE(n >= 0, name);
    return n;
}

static uint8_t type_code(const char *name)
{
    for (uint8_t t = FL_MSG_STATUS; t <= FL_MSG_COMMAND_ACK; t++) {
        if (strcmp(fl_msg_type_name(t), name) == 0) {
            return t;
        }
    }
    TEST_FAIL_MESSAGE(name);
    return 0;
}

static uint8_t flags_of(const cJSON *list)
{
    static const char *const NAMES[] = {"FIX_VALID", "MOVING", "SOS_ACTIVE",
                                        "MAN_DOWN_COUNTDOWN", "MAN_DOWN_ACTIVE", "LOW_BATTERY",
                                        "RELAY_ENABLED", "IMU_FAULT"};
    unsigned flags = 0;
    const cJSON *f;
    cJSON_ArrayForEach(f, list)
    {
        bool found = false;
        for (unsigned bit = 0; bit < 8; bit++) {
            if (strcmp(NAMES[bit], f->valuestring) == 0) {
                flags |= 1u << bit;
                found = true;
            }
        }
        TEST_ASSERT_TRUE_MESSAGE(found, f->valuestring);
    }
    return (uint8_t)flags;
}

static fl_header_t header_of(const cJSON *h)
{
    fl_header_t out = {
        .version = (uint8_t)num(h, "version"),
        .type = type_code(str(h, "type")),
        .net_id = (uint8_t)num(h, "net_id"),
        .src = (uint8_t)num(h, "src"),
        .dst = (uint8_t)num(h, "dst"),
        .counter = (uint32_t)num(h, "counter"),
        .hop_count = (uint8_t)num(h, "hop_count"),
        .hop_limit = (uint8_t)num(h, "hop_limit"),
        .last_hop = (uint8_t)num(h, "last_hop"),
    };
    return out;
}

static fl_body_t body_of(uint8_t type, const cJSON *b)
{
    fl_body_t out;
    memset(&out, 0, sizeof(out));
    out.type = type;
    switch (type) {
    case FL_MSG_STATUS:
        out.u.status = (fl_status_body_t){
            .fix_time = (uint32_t)num(b, "fix_time"),
            .lat_e7 = (int32_t)num(b, "lat_e7"),
            .lon_e7 = (int32_t)num(b, "lon_e7"),
            .speed_cms = (uint16_t)num(b, "speed_cms"),
            .hdop_x10 = (uint8_t)num(b, "hdop_x10"),
            .sats = (uint8_t)num(b, "sats"),
            .battery_mv = (uint16_t)num(b, "battery_mv"),
            .flags = flags_of(item(b, "flags")),
        };
        break;
    case FL_MSG_SOS:
    case FL_MSG_MAN_DOWN:
        out.u.urgent = (fl_urgent_body_t){
            .event_id = (uint16_t)num(b, "event_id"),
            .attempt = (uint8_t)num(b, "attempt"),
            .fix_time = (uint32_t)num(b, "fix_time"),
            .lat_e7 = (int32_t)num(b, "lat_e7"),
            .lon_e7 = (int32_t)num(b, "lon_e7"),
            .flags = flags_of(item(b, "flags")),
        };
        break;
    case FL_MSG_EVENT_ACK:
        out.u.event_ack.event_id = (uint16_t)num(b, "event_id");
        out.u.event_ack.event_type = type_code(str(b, "event_type"));
        break;
    case FL_MSG_COMMAND: {
        const char *text = str(b, "text");
        out.u.command.cmd_id = (uint16_t)num(b, "cmd_id");
        out.u.command.attempt = (uint8_t)num(b, "attempt");
        out.u.command.text_len = (uint8_t)num(b, "text_len");
        TEST_ASSERT_EQUAL_size_t(out.u.command.text_len, strlen(text));
        memcpy(out.u.command.text, text, out.u.command.text_len);
        break;
    }
    case FL_MSG_COMMAND_ACK:
        out.u.command_ack.cmd_id = (uint16_t)num(b, "cmd_id");
        out.u.command_ack.result = (uint8_t)(strcmp(str(b, "result"), "ACCEPTED") == 0
                                                 ? FL_COMMAND_ACK_RESULTS_ACCEPTED
                                                 : FL_COMMAND_ACK_RESULTS_DUPLICATE);
        break;
    default:
        TEST_FAIL();
    }
    return out;
}

/* ---- Constants (decision 0034) ---- */

typedef struct {
    const char *section;
    const char *name;
    long long value;
} constant_t;

static const constant_t CONSTANTS[] = {
    {"packet", "protocol_version", FL_PACKET_PROTOCOL_VERSION},
    {"packet", "header_len", FL_PACKET_HEADER_LEN},
    {"packet", "aad_len", FL_PACKET_AAD_LEN},
    {"packet", "tag_len", FL_PACKET_TAG_LEN},
    {"packet", "nonce_len", FL_PACKET_NONCE_LEN},
    {"packet", "key_len", FL_PACKET_KEY_LEN},
    {"packet", "max_command_text", FL_PACKET_MAX_COMMAND_TEXT},
    {"packet", "max_packet_len", FL_PACKET_MAX_PACKET_LEN},
    {"packet", "addr_command_post", FL_PACKET_ADDR_COMMAND_POST},
    {"packet", "addr_broadcast", FL_PACKET_ADDR_BROADCAST},
    {"packet", "tracker_id_min", FL_PACKET_TRACKER_ID_MIN},
    {"packet", "tracker_id_max", FL_PACKET_TRACKER_ID_MAX},
    {"packet", "hop_limit", FL_PACKET_HOP_LIMIT},
    {"packet", "command_text_min_byte", FL_PACKET_COMMAND_TEXT_MIN_BYTE},
    {"packet", "command_text_max_byte", FL_PACKET_COMMAND_TEXT_MAX_BYTE},
    {"message_types", "STATUS", FL_MESSAGE_TYPES_STATUS},
    {"message_types", "SOS", FL_MESSAGE_TYPES_SOS},
    {"message_types", "MAN_DOWN", FL_MESSAGE_TYPES_MAN_DOWN},
    {"message_types", "EVENT_ACK", FL_MESSAGE_TYPES_EVENT_ACK},
    {"message_types", "COMMAND", FL_MESSAGE_TYPES_COMMAND},
    {"message_types", "COMMAND_ACK", FL_MESSAGE_TYPES_COMMAND_ACK},
    {"body_len", "STATUS", FL_BODY_LEN_STATUS},
    {"body_len", "SOS", FL_BODY_LEN_SOS},
    {"body_len", "MAN_DOWN", FL_BODY_LEN_MAN_DOWN},
    {"body_len", "EVENT_ACK", FL_BODY_LEN_EVENT_ACK},
    {"body_len", "COMMAND_MIN", FL_BODY_LEN_COMMAND_MIN},
    {"body_len", "COMMAND_MAX", FL_BODY_LEN_COMMAND_MAX},
    {"body_len", "COMMAND_ACK", FL_BODY_LEN_COMMAND_ACK},
    {"status_flags", "FIX_VALID", FL_STATUS_FLAGS_FIX_VALID},
    {"status_flags", "MOVING", FL_STATUS_FLAGS_MOVING},
    {"status_flags", "SOS_ACTIVE", FL_STATUS_FLAGS_SOS_ACTIVE},
    {"status_flags", "MAN_DOWN_COUNTDOWN", FL_STATUS_FLAGS_MAN_DOWN_COUNTDOWN},
    {"status_flags", "MAN_DOWN_ACTIVE", FL_STATUS_FLAGS_MAN_DOWN_ACTIVE},
    {"status_flags", "LOW_BATTERY", FL_STATUS_FLAGS_LOW_BATTERY},
    {"status_flags", "RELAY_ENABLED", FL_STATUS_FLAGS_RELAY_ENABLED},
    {"status_flags", "IMU_FAULT", FL_STATUS_FLAGS_IMU_FAULT},
    {"command_ack_results", "ACCEPTED", FL_COMMAND_ACK_RESULTS_ACCEPTED},
    {"command_ack_results", "DUPLICATE", FL_COMMAND_ACK_RESULTS_DUPLICATE},
    {"directions", "UPLINK", FL_DIRECTIONS_UPLINK},
    {"directions", "DOWNLINK", FL_DIRECTIONS_DOWNLINK},
    {"framing", "max_payload", FL_FRAMING_MAX_PAYLOAD},
    {"framing", "max_encoded", FL_FRAMING_MAX_ENCODED},
    {"framing", "rx_buffer", FL_FRAMING_RX_BUFFER},
    {"framing", "crc_poly", FL_FRAMING_CRC_POLY},
    {"framing", "crc_init", FL_FRAMING_CRC_INIT},
    {"framing", "baud", FL_FRAMING_BAUD},
    {"framing", "tx_queue_len", FL_FRAMING_TX_QUEUE_LEN},
    {"framing", "cad_retries", FL_FRAMING_CAD_RETRIES},
    {"framing", "cad_wait_min_ms", FL_FRAMING_CAD_WAIT_MIN_MS},
    {"framing", "cad_wait_max_ms", FL_FRAMING_CAD_WAIT_MAX_MS},
    {"framing", "heartbeat_interval_ms", FL_FRAMING_HEARTBEAT_INTERVAL_MS},
    {"frame_types", "RADIO_RX", FL_FRAME_TYPES_RADIO_RX},
    {"frame_types", "RADIO_TX", FL_FRAME_TYPES_RADIO_TX},
    {"frame_types", "TX_RESULT", FL_FRAME_TYPES_TX_RESULT},
    {"frame_types", "HELLO", FL_FRAME_TYPES_HELLO},
    {"frame_types", "HEARTBEAT", FL_FRAME_TYPES_HEARTBEAT},
    {"frame_types", "LOG", FL_FRAME_TYPES_LOG},
    {"frame_types", "HELLO_REQ", FL_FRAME_TYPES_HELLO_REQ},
    {"tx_status", "OK", FL_TX_STATUS_OK},
    {"tx_status", "CHANNEL_BUSY", FL_TX_STATUS_CHANNEL_BUSY},
    {"tx_status", "QUEUE_FULL", FL_TX_STATUS_QUEUE_FULL},
    {"tx_status", "TOO_LONG", FL_TX_STATUS_TOO_LONG},
    {"tx_status", "RADIO_ERROR", FL_TX_STATUS_RADIO_ERROR},
    {"radio", "profile_id", FL_RADIO_PROFILE_ID},
    {"radio", "frequency_hz", FL_RADIO_FREQUENCY_HZ},
    {"radio", "bandwidth_hz", FL_RADIO_BANDWIDTH_HZ},
    {"radio", "spreading_factor", FL_RADIO_SPREADING_FACTOR},
    {"radio", "coding_rate_denominator", FL_RADIO_CODING_RATE_DENOMINATOR},
    {"radio", "preamble_symbols", FL_RADIO_PREAMBLE_SYMBOLS},
    {"radio", "sync_word", FL_RADIO_SYNC_WORD},
    {"radio", "tx_power_dbm_at_antenna", FL_RADIO_TX_POWER_DBM_AT_ANTENNA},
    {"radio", "dwell_limit_ms", FL_RADIO_DWELL_LIMIT_MS},
    {"radio", "channel_load_budget_pct", FL_RADIO_CHANNEL_LOAD_BUDGET_PCT},
    {"timing", "status_moving_ms", FL_TIMING_STATUS_MOVING_MS},
    {"timing", "status_still_ms", FL_TIMING_STATUS_STILL_MS},
    {"timing", "status_jitter_pct", FL_TIMING_STATUS_JITTER_PCT},
    {"timing", "mode_change_jitter_max_ms", FL_TIMING_MODE_CHANGE_JITTER_MAX_MS},
    {"timing", "urgent_jitter_pct", FL_TIMING_URGENT_JITTER_PCT},
    {"timing", "command_max_attempts", FL_TIMING_COMMAND_MAX_ATTEMPTS},
    {"timing", "command_jitter_pct", FL_TIMING_COMMAND_JITTER_PCT},
    {"timing", "command_stagger_ms", FL_TIMING_COMMAND_STAGGER_MS},
    {"timing", "ack_jitter_max_ms", FL_TIMING_ACK_JITTER_MAX_MS},
    {"timing", "relay_delay_min_ms", FL_TIMING_RELAY_DELAY_MIN_MS},
    {"timing", "relay_delay_max_ms", FL_TIMING_RELAY_DELAY_MAX_MS},
    {"timing", "seen_cache_ttl_ms", FL_TIMING_SEEN_CACHE_TTL_MS},
    {"timing", "seen_cache_entries", FL_TIMING_SEEN_CACHE_ENTRIES},
    {"timing", "comms_loss_intervals", FL_TIMING_COMMS_LOSS_INTERVALS},
    {"timing", "comms_loss_jitter_pct", FL_TIMING_COMMS_LOSS_JITTER_PCT},
    {"timing", "comms_loss_margin_ms", FL_TIMING_COMMS_LOSS_MARGIN_MS},
    {"inputs", "sos_hold_ms", FL_INPUTS_SOS_HOLD_MS},
    {"inputs", "cancel_hold_ms", FL_INPUTS_CANCEL_HOLD_MS},
    {"inputs", "button_poll_ms", FL_INPUTS_BUTTON_POLL_MS},
    {"inputs", "button_debounce_ms", FL_INPUTS_BUTTON_DEBOUNCE_MS},
    {"inputs", "imu_period_ms", FL_INPUTS_IMU_PERIOD_MS},
    {"inputs", "imu_fault_after_reads", FL_INPUTS_IMU_FAULT_AFTER_READS},
    {"inputs", "message_display_ms", FL_INPUTS_MESSAGE_DISPLAY_MS},
    {"inputs", "message_history", FL_INPUTS_MESSAGE_HISTORY},
    {"man_down", "impact_threshold_mg", FL_MAN_DOWN_IMPACT_THRESHOLD_MG},
    {"man_down", "orientation_change_deg", FL_MAN_DOWN_ORIENTATION_CHANGE_DEG},
    {"man_down", "orientation_window_ms", FL_MAN_DOWN_ORIENTATION_WINDOW_MS},
    {"man_down", "pre_impact_mean_ms", FL_MAN_DOWN_PRE_IMPACT_MEAN_MS},
    {"man_down", "stillness_ms", FL_MAN_DOWN_STILLNESS_MS},
    {"man_down", "stillness_accel_std_mg", FL_MAN_DOWN_STILLNESS_ACCEL_STD_MG},
    {"man_down", "stillness_gyro_dps", FL_MAN_DOWN_STILLNESS_GYRO_DPS},
    {"man_down", "countdown_ms", FL_MAN_DOWN_COUNTDOWN_MS},
    {"man_down", "cool_down_ms", FL_MAN_DOWN_COOL_DOWN_MS},
    {"man_down", "moving_speed_cms", FL_MAN_DOWN_MOVING_SPEED_CMS},
    {"man_down", "moving_accel_std_mg", FL_MAN_DOWN_MOVING_ACCEL_STD_MG},
    {"man_down", "moving_window_ms", FL_MAN_DOWN_MOVING_WINDOW_MS},
    {"man_down", "still_hold_ms", FL_MAN_DOWN_STILL_HOLD_MS},
    {"security", "counter_block", FL_SECURITY_COUNTER_BLOCK},
    {"security", "counter_refill_remaining", FL_SECURITY_COUNTER_REFILL_REMAINING},
    {"security", "replay_window", FL_SECURITY_REPLAY_WINDOW},
    {"security", "event_id_block", FL_SECURITY_EVENT_ID_BLOCK},
    {"security", "event_id_refill_remaining", FL_SECURITY_EVENT_ID_REFILL_REMAINING},
    {"security", "event_retry_horizon_ms", FL_SECURITY_EVENT_RETRY_HORIZON_MS},
    {"security", "command_id_window", FL_SECURITY_COMMAND_ID_WINDOW},
    {"security", "relay_bucket_tokens", FL_SECURITY_RELAY_BUCKET_TOKENS},
    {"security", "relay_refill_per_s", FL_SECURITY_RELAY_REFILL_PER_S},
};

static void test_generated_constants_match_constants_json(void)
{
    for (size_t i = 0; i < sizeof(CONSTANTS) / sizeof(CONSTANTS[0]); i++) {
        const cJSON *section = item(constants, CONSTANTS[i].section);
        TEST_ASSERT_EQUAL_INT64_MESSAGE(num(section, CONSTANTS[i].name), CONSTANTS[i].value,
                                        CONSTANTS[i].name);
    }
    static const uint32_t waits[] = FL_TIMING_URGENT_WAITS_MS_INIT;
    const cJSON *json_waits = item(item(constants, "timing"), "urgent_waits_ms");
    TEST_ASSERT_EQUAL_INT(cJSON_GetArraySize(json_waits), FL_TIMING_URGENT_WAITS_MS_COUNT);
    for (int i = 0; i < cJSON_GetArraySize(json_waits); i++) {
        TEST_ASSERT_EQUAL_UINT32(cJSON_GetArrayItem(json_waits, i)->valueint, waits[i]);
    }
}

static void test_derived_sizes(void)
{
    /* The compile-time checks in packet.c and detector.h hold; these restate them at run time. */
    TEST_ASSERT_EQUAL_UINT(FL_PACKET_HEADER_LEN + FL_BODY_LEN_STATUS + FL_PACKET_TAG_LEN, 45);
    TEST_ASSERT_EQUAL_UINT(FL_PACKET_HEADER_LEN + FL_BODY_LEN_SOS + FL_PACKET_TAG_LEN, 42);
    TEST_ASSERT_EQUAL_UINT(FL_PACKET_MAX_PACKET_LEN,
                           FL_PACKET_HEADER_LEN + FL_BODY_LEN_COMMAND_MAX + FL_PACKET_TAG_LEN);
}

/* ---- Packets ---- */

static void test_positive_packets_seal_and_open(void)
{
    const cJSON *v;
    int count = 0;
    cJSON_ArrayForEach(v, item(packets, "positive"))
    {
        const char *name = str(v, "name");
        uint8_t key[16], expected[FL_PACKET_MAX_PACKET_LEN], nonce[12], plain[FL_BODY_MAX];
        hex(v, "key_hex", key, 16);
        int len = hex(v, "packet_hex", expected, (int)sizeof(expected));
        hex(v, "nonce_hex", nonce, 12);
        int plen = hex(v, "plaintext_hex", plain, (int)sizeof(plain));
        fl_header_t h = header_of(item(v, "header"));
        fl_body_t b = body_of(h.type, item(v, "body"));

        uint8_t built_nonce[12];
        fl_nonce_build(fl_msg_direction(h.type), h.net_id, h.src, h.dst, h.counter, built_nonce);
        TEST_ASSERT_EQUAL_MEMORY_MESSAGE(nonce, built_nonce, 12, name);
        uint8_t encoded[FL_BODY_MAX];
        TEST_ASSERT_EQUAL_size_t_MESSAGE((size_t)plen, fl_body_encode(&b, encoded), name);
        TEST_ASSERT_EQUAL_MEMORY_MESSAGE(plain, encoded, (size_t)plen, name);

        uint8_t sealed[FL_PACKET_MAX_PACKET_LEN];
        size_t n = fl_packet_seal(key, &h, &b, sealed);
        TEST_ASSERT_EQUAL_size_t_MESSAGE((size_t)len, n, name);
        TEST_ASSERT_EQUAL_size_t_MESSAGE((size_t)num(v, "packet_len"), n, name);
        TEST_ASSERT_EQUAL_MEMORY_MESSAGE(expected, sealed, n, name);

        fl_header_t parsed;
        TEST_ASSERT_EQUAL_INT_MESSAGE(FL_RX_OK, fl_header_parse(expected, (size_t)len, 1, &parsed),
                                      name);
        /* Compare the defined wire fields; native structures may contain padding. */
        uint8_t header_bytes[FL_PACKET_HEADER_LEN];
        fl_header_encode(&parsed, header_bytes);
        TEST_ASSERT_EQUAL_MEMORY_MESSAGE(expected, header_bytes, sizeof(header_bytes), name);
        TEST_ASSERT_EQUAL_INT_MESSAGE(FL_RX_OK, fl_check_addressing(&parsed), name);
        uint8_t opened[FL_BODY_MAX];
        size_t olen = 0;
        TEST_ASSERT_EQUAL_INT_MESSAGE(
            FL_RX_OK, fl_packet_open(key, expected, (size_t)len, &parsed, opened, &olen), name);
        fl_body_t decoded;
        TEST_ASSERT_EQUAL_INT_MESSAGE(FL_RX_OK, fl_body_decode(h.type, opened, olen, &decoded),
                                      name);
        TEST_ASSERT_EQUAL_UINT8_MESSAGE(h.type, decoded.type, name);
        TEST_ASSERT_EQUAL_size_t_MESSAGE((size_t)plen, fl_body_encode(&decoded, encoded), name);
        TEST_ASSERT_EQUAL_MEMORY_MESSAGE(plain, encoded, (size_t)plen, name);
        count++;
    }
    TEST_ASSERT_EQUAL_INT(24, count);
}

/* The receive order of spec section 3.4 without the replay window, as the vectors define it. */
static fl_rx_result_t receive(int receiver, int net_id, const uint8_t *key, const uint8_t *p,
                              size_t len)
{
    fl_header_t h;
    fl_rx_result_t r = fl_header_parse(p, len, net_id, &h);
    if (r != FL_RX_OK) {
        return r;
    }
    if (receiver == 0 && (!fl_msg_is_uplink(h.type) || (h.src != 2 && h.src != 3))) {
        return FL_REJECT_SENDER_OR_DIRECTION; /* the Pi's keystore enables trackers 2 and 3 */
    }
    r = fl_check_receiver(&h, (uint8_t)receiver);
    if (r != FL_RX_OK) {
        return r;
    }
    uint8_t plain[FL_BODY_MAX];
    size_t plen = 0;
    r = fl_packet_open(key, p, len, &h, plain, &plen);
    if (r != FL_RX_OK) {
        return r;
    }
    fl_body_t body;
    return fl_body_decode(h.type, plain, plen, &body);
}

static void test_negative_packets_are_rejected_with_their_reason(void)
{
    const cJSON *v;
    int count = 0;
    cJSON_ArrayForEach(v, item(packets, "negative"))
    {
        const char *name = str(v, "name");
        uint8_t key[16], p[128];
        hex(v, "key_hex", key, 16);
        int len = hex(v, "packet_hex", p, (int)sizeof(p));
        /* null: checked without a network filter */
        const cJSON *net = item(v, "expected_net_id");
        int net_id = cJSON_IsNull(net) ? -1 : net->valueint;
        fl_rx_result_t r = receive((int)num(v, "receiver"), net_id, key, p, (size_t)len);
        TEST_ASSERT_EQUAL_STRING_MESSAGE(str(v, "expected_reason"), fl_rx_result_name(r), name);
        count++;
    }
    TEST_ASSERT_EQUAL_INT(32, count);
}

static bool tag_ok(const uint8_t *key, uint8_t direction, const uint8_t *p, size_t len)
{
    uint8_t nonce[12], plain[FL_BODY_MAX];
    uint32_t counter = (uint32_t)p[4] | ((uint32_t)p[5] << 8) | ((uint32_t)p[6] << 16) |
                       ((uint32_t)p[7] << 24);
    fl_nonce_build(direction, p[1], p[2], p[3], counter, nonce);
    size_t body = len - FL_PACKET_HEADER_LEN - FL_PACKET_TAG_LEN;
    return fl_aead_open(key, nonce, p, FL_PACKET_AAD_LEN, &p[FL_PACKET_HEADER_LEN], body,
                        &p[FL_PACKET_HEADER_LEN + body], plain);
}

static void test_relay_metadata_changes_keep_or_break_the_tag(void)
{
    const cJSON *v;
    cJSON_ArrayForEach(v, item(packets, "relay_metadata"))
    {
        uint8_t key[16], p[128];
        hex(v, "key_hex", key, 16);
        int len = hex(v, "packet_hex", p, (int)sizeof(p));
        uint8_t dir = strcmp(str(v, "direction"), "UPLINK") == 0 ? FL_DIRECTIONS_UPLINK
                                                                  : FL_DIRECTIONS_DOWNLINK;
        bool ok = tag_ok(key, dir, p, (size_t)len);
        TEST_ASSERT_EQUAL_STRING_MESSAGE(str(v, "expected"), ok ? "accepted" : "auth_failed",
                                         str(v, "name"));
    }
}

static void test_every_pair_of_keys_is_separate(void)
{
    const cJSON *v;
    cJSON_ArrayForEach(v, item(packets, "cross_key"))
    {
        uint8_t key[16], p[128];
        hex(v, "key_hex", key, 16);
        int len = hex(v, "packet_hex", p, (int)sizeof(p));
        bool ok = tag_ok(key, fl_msg_direction(p[0] & 0x1Fu), p, (size_t)len);
        TEST_ASSERT_EQUAL_STRING(str(v, "expected"), ok ? "accepted" : "auth_failed");
    }
}

static void test_relayed_copy_changes_only_hop_fields(void)
{
    const cJSON *v = cJSON_GetArrayItem(item(packets, "positive"), 0);
    uint8_t p[FL_PACKET_MAX_PACKET_LEN], copy[FL_PACKET_MAX_PACKET_LEN];
    int len = hex(v, "packet_hex", p, (int)sizeof(p));
    fl_packet_relayed_copy(p, (size_t)len, 3, copy);
    TEST_ASSERT_EQUAL_MEMORY(p, copy, 8);
    TEST_ASSERT_EQUAL_HEX8(0x09, copy[8]); /* hop_count 1, hop_limit 2 */
    TEST_ASSERT_EQUAL_UINT8(3, copy[9]);
    TEST_ASSERT_EQUAL_MEMORY(&p[10], &copy[10], (size_t)len - 10u);
}

static void test_command_text_must_be_printable_to_encode(void)
{
    fl_body_t b = {.type = FL_MSG_COMMAND};
    b.u.command = (fl_command_body_t){.cmd_id = 1, .attempt = 1, .text_len = 2};
    b.u.command.text[0] = 'A';
    b.u.command.text[1] = 0x07;
    uint8_t out[FL_BODY_MAX];
    TEST_ASSERT_EQUAL_size_t(0, fl_body_encode(&b, out));
    b.u.command.text_len = FL_PACKET_MAX_COMMAND_TEXT + 1u;
    TEST_ASSERT_EQUAL_size_t(0, fl_body_encode(&b, out));
}

/* ---- Nonces ---- */

static void test_nonce_vectors(void)
{
    const cJSON *v;
    int count = 0;
    cJSON_ArrayForEach(v, item(nonces, "vectors"))
    {
        uint8_t expected[12], built[12];
        hex(v, "nonce_hex", expected, 12);
        uint8_t dir = strcmp(str(v, "direction"), "UPLINK") == 0 ? FL_DIRECTIONS_UPLINK
                                                                  : FL_DIRECTIONS_DOWNLINK;
        fl_nonce_build(dir, (uint8_t)num(v, "net_id"), (uint8_t)num(v, "src"),
                       (uint8_t)num(v, "dst"), (uint32_t)num(v, "counter"), built);
        TEST_ASSERT_EQUAL_MEMORY_MESSAGE(expected, built, 12, str(v, "note"));
        count++;
    }
    TEST_ASSERT_TRUE(count >= 8);
}

/* ---- Replay window ---- */

static fl_replay_t window_of(const cJSON *state)
{
    fl_replay_t w = {.highest = (uint32_t)num(state, "highest")};
    uint8_t seen[8];
    TEST_ASSERT_EQUAL_INT(8, hex(state, "seen_hex", seen, 8));
    for (int i = 0; i < 8; i++) {
        w.seen = (w.seen << 8) | seen[i];
    }
    return w;
}

static void test_replay_vectors(void)
{
    const cJSON *c;
    cJSON_ArrayForEach(c, item(replay, "cases"))
    {
        const char *name = str(c, "name");
        fl_replay_t w = window_of(item(c, "initial"));
        const cJSON *s;
        cJSON_ArrayForEach(s, item(c, "steps"))
        {
            uint32_t counter = (uint32_t)num(s, "counter");
            fl_replay_result_t r = fl_replay_check(&w, counter);
            TEST_ASSERT_EQUAL_STRING_MESSAGE(str(s, "expected"), fl_replay_result_name(r), name);
            fl_replay_accept(&w, counter);
        }
        fl_replay_t final = window_of(item(c, "final"));
        TEST_ASSERT_EQUAL_UINT32_MESSAGE(final.highest, w.highest, name);
        TEST_ASSERT_EQUAL_HEX64_MESSAGE(final.seen, w.seen, name);
    }
}

/* ---- Relay ---- */

static void test_relay_vectors(void)
{
    const cJSON *sc;
    cJSON_ArrayForEach(sc, item(relay, "scenarios"))
    {
        const char *name = str(sc, "name");
        fl_relay_t r;
        fl_relay_init(&r, (uint8_t)num(relay, "relay_id"), (uint8_t)num(relay, "net_id"));
        const cJSON *s;
        cJSON_ArrayForEach(s, item(sc, "steps"))
        {
            uint8_t p[128];
            int len = hex(s, "packet_hex", p, (int)sizeof(p));
            fl_relay_verdict_t v = fl_relay_check(&r, p, (size_t)len, (uint64_t)num(s, "now_ms"));
            TEST_ASSERT_EQUAL_STRING_MESSAGE(str(s, "expected"), fl_relay_verdict_name(v), name);
        }
    }
}

/* ---- Logical IDs ---- */

static const cJSON *ids_case(const char *name)
{
    const cJSON *c;
    cJSON_ArrayForEach(c, item(ids, "cases"))
    {
        if (strcmp(str(c, "name"), name) == 0) {
            return c;
        }
    }
    TEST_FAIL_MESSAGE(name);
    return NULL;
}

static void test_tracker_command_window_vector(void)
{
    const cJSON *c = ids_case("tracker_command_window");
    TEST_ASSERT_EQUAL_INT(FL_SECURITY_COMMAND_ID_WINDOW, num(c, "window"));
    fl_replay_t w = {0};
    const cJSON *s;
    cJSON_ArrayForEach(s, item(c, "steps"))
    {
        uint16_t id = (uint16_t)num(s, "cmd_id");
        bool fresh = fl_replay_check(&w, id) == FL_REPLAY_NEW;
        fl_replay_accept(&w, id);
        TEST_ASSERT_EQUAL_STRING(str(s, "expected_result"), fresh ? "ACCEPTED" : "DUPLICATE");
        TEST_ASSERT_EQUAL(cJSON_IsTrue(item(s, "show")), fresh);
    }
}

static void test_event_id_blocks_across_restarts_and_wrap(void)
{
    const cJSON *c = ids_case("event_id_blocks_restarts_wrap");
    static fake_world_t world;
    fake_world_init(&world);
    fl_ports_t ports = fake_ports(&world);
    fl_store_t store;
    const cJSON *s;
    cJSON_ArrayForEach(s, item(c, "steps"))
    {
        const char *op = str(s, "op");
        uint32_t mark = 0;
        if (strcmp(op, "boot") == 0) {
            fake_kv_reboot(&world.kv);
            TEST_ASSERT_EQUAL_INT(FL_STORE_OK,
                                  fl_store_open(&store, &ports.kv, (uint16_t)num(s, "key_ver")));
            TEST_ASSERT_EQUAL_UINT16(num(s, "expected_next"), store.ev_next);
        } else if (strcmp(op, "take") == 0) {
            const cJSON *id;
            cJSON_ArrayForEach(id, item(s, "expected_ids"))
            {
                TEST_ASSERT_EQUAL_UINT16(id->valueint, fl_store_take_event_id(&store));
                fl_store_background(&store);
            }
        } else if (strcmp(op, "set_stored_mark") == 0) {
            fake_kv_put_u32(&world.kv, FL_KV_EV_MARK, (uint32_t)num(s, "value"));
            continue;
        } else {
            TEST_FAIL_MESSAGE(op);
        }
        TEST_ASSERT_TRUE(fake_kv_get_u32(&world.kv, FL_KV_EV_MARK, &mark));
        TEST_ASSERT_EQUAL_UINT32_MESSAGE(num(s, "expected_mark"), mark, op);
    }
}

/* ---- Framing ---- */

static void test_framing_encode_vectors(void)
{
    fl_framing_check_encode_vectors(frames);
}

static void test_framing_stream_vectors(void)
{
    fl_framing_check_stream_vectors(frames);
}

int main(void)
{
    packets = load("protocol/test-vectors/packets.json");
    nonces = load("protocol/test-vectors/nonces.json");
    replay = load("protocol/test-vectors/replay.json");
    relay = load("protocol/test-vectors/relay.json");
    ids = load("protocol/test-vectors/ids.json");
    frames = load("protocol/test-vectors/frames.json");
    constants = load("protocol/constants.json");
    FL_BEGIN();
    if (!packets || !nonces || !replay || !relay || !ids || !frames || !constants) {
        TEST_FAIL_MESSAGE("a vector file does not parse");
    }
    FL_TEST(test_generated_constants_match_constants_json, REQ, "0001,0034");
    FL_TEST(test_derived_sizes, REQ, "0002,0034");
    FL_TEST(test_positive_packets_seal_and_open, REQ, "0002,0007,0008,0035");
    FL_TEST(test_negative_packets_are_rejected_with_their_reason, REQ, "0002,0008,0009,0035");
    FL_TEST(test_relay_metadata_changes_keep_or_break_the_tag, REQ, "0010,0035");
    FL_TEST(test_every_pair_of_keys_is_separate, REQ, "0007,0035");
    FL_TEST(test_relayed_copy_changes_only_hop_fields, REQ, "0010");
    FL_TEST(test_command_text_must_be_printable_to_encode, REQ, "0002");
    FL_TEST(test_nonce_vectors, REQ, "0008");
    FL_TEST(test_replay_vectors, REQ, "0009");
    FL_TEST(test_relay_vectors, REQ, "0005,0010");
    FL_TEST(test_tracker_command_window_vector, REQ, "0011");
    FL_TEST(test_event_id_blocks_across_restarts_and_wrap, REQ, "0011,0037");
    FL_TEST(test_framing_encode_vectors, REQ, "0003");
    FL_TEST(test_framing_stream_vectors, REQ, "0003");
    cJSON_Delete(packets);
    cJSON_Delete(nonces);
    cJSON_Delete(replay);
    cJSON_Delete(relay);
    cJSON_Delete(ids);
    cJSON_Delete(frames);
    cJSON_Delete(constants);
    return FL_END();
}
