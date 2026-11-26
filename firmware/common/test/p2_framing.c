/* P2-R08: the gateway framer passes every Phase 1 framing vector (decision 0003). */
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "fl/framing.h"
#include "fl_test.h"

#define REQ "P2-R08"
#define DEC "0003,0029"

static cJSON *vectors;

static uint8_t type_code(const char *name)
{
    static const char *const NAMES[] = {"RADIO_RX", "RADIO_TX", "TX_RESULT", "HELLO",
                                        "HEARTBEAT", "LOG", "HELLO_REQ"};
    for (uint8_t i = 0; i < 7; i++) {
        if (strcmp(NAMES[i], name) == 0) {
            return (uint8_t)(i + 1);
        }
    }
    TEST_FAIL_MESSAGE(name);
    return 0;
}

static int unhex(const cJSON *item, uint8_t *out, int cap)
{
    TEST_ASSERT_TRUE(cJSON_IsString(item));
    int n = fl_test_unhex(item->valuestring, out, cap);
    TEST_ASSERT_TRUE_MESSAGE(n >= 0, item->valuestring);
    return n;
}

static void test_crc_check_value(void)
{
    TEST_ASSERT_EQUAL_HEX16(0x29B1, fl_crc16_ccitt_false((const uint8_t *)"123456789", 9));
}

static void test_cobs_canonical_run_of_254(void)
{
    uint8_t data[254];
    memset(data, 0x11, sizeof(data));
    uint8_t enc[260];
    size_t n = fl_cobs_encode(data, sizeof(data), enc);
    TEST_ASSERT_EQUAL_size_t(255, n); /* code 0xFF and the run, no trailing 0x01 */
    TEST_ASSERT_EQUAL_HEX8(0xFF, enc[0]);
    uint8_t dec[260];
    TEST_ASSERT_EQUAL_INT(254, fl_cobs_decode(enc, n, dec, sizeof(dec)));
    TEST_ASSERT_EQUAL_MEMORY(data, dec, sizeof(data));
}

static void test_cobs_rejects_zero_and_overrun(void)
{
    uint8_t out[16];
    const uint8_t zero_inside[] = {0x03, 0x01, 0x00};
    const uint8_t overrun[] = {0x05, 0x01, 0x02};
    TEST_ASSERT_EQUAL_INT(-1, fl_cobs_decode(zero_inside, sizeof(zero_inside), out, sizeof(out)));
    TEST_ASSERT_EQUAL_INT(-1, fl_cobs_decode(overrun, sizeof(overrun), out, sizeof(out)));
}

static void test_encode_vectors(void)
{
    const cJSON *list = cJSON_GetObjectItemCaseSensitive(vectors, "encode");
    TEST_ASSERT_TRUE(cJSON_GetArraySize(list) > 0);
    const cJSON *v;
    cJSON_ArrayForEach(v, list)
    {
        const char *name = cJSON_GetObjectItemCaseSensitive(v, "name")->valuestring;
        uint8_t payload[FL_FRAMING_MAX_PAYLOAD];
        uint8_t expected[FL_FRAMING_MAX_ENCODED];
        int plen = unhex(cJSON_GetObjectItemCaseSensitive(v, "payload_hex"), payload,
                         (int)sizeof(payload));
        int elen = unhex(cJSON_GetObjectItemCaseSensitive(v, "encoded_hex"), expected,
                         (int)sizeof(expected));
        uint8_t type = type_code(cJSON_GetObjectItemCaseSensitive(v, "frame_type")->valuestring);
        uint8_t seq = (uint8_t)cJSON_GetObjectItemCaseSensitive(v, "seq")->valueint;

        uint8_t encoded[FL_FRAMING_MAX_ENCODED];
        size_t n = fl_frame_encode(type, seq, payload, (size_t)plen, encoded);
        TEST_ASSERT_EQUAL_size_t_MESSAGE((size_t)elen, n, name);
        TEST_ASSERT_EQUAL_MEMORY_MESSAGE(expected, encoded, n, name);

        fl_frame_decoder_t dec;
        fl_frame_decoder_init(&dec);
        fl_frame_t frame;
        int complete = 0;
        for (size_t i = 0; i < n; i++) {
            if (fl_frame_decoder_push(&dec, encoded[i], &frame)) {
                complete++;
            }
        }
        TEST_ASSERT_EQUAL_INT_MESSAGE(1, complete, name);
        TEST_ASSERT_EQUAL_UINT8_MESSAGE(type, frame.type, name);
        TEST_ASSERT_EQUAL_UINT8_MESSAGE(seq, frame.seq, name);
        TEST_ASSERT_EQUAL_UINT16_MESSAGE(plen, frame.len, name);
        if (plen > 0) {
            TEST_ASSERT_EQUAL_MEMORY_MESSAGE(payload, frame.payload, (size_t)plen, name);
        }
    }
}

static void test_payload_too_long_is_refused(void)
{
    uint8_t payload[FL_FRAMING_MAX_PAYLOAD + 1] = {0};
    uint8_t out[FL_FRAMING_MAX_ENCODED];
    TEST_ASSERT_EQUAL_size_t(0, fl_frame_encode(1, 0, payload, sizeof(payload), out));
}

static uint32_t stat(const cJSON *stats, const char *name)
{
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(stats, name);
    TEST_ASSERT_NOT_NULL_MESSAGE(item, name);
    return (uint32_t)item->valuedouble;
}

static void test_stream_vectors(void)
{
    const cJSON *list = cJSON_GetObjectItemCaseSensitive(vectors, "stream");
    TEST_ASSERT_TRUE(cJSON_GetArraySize(list) > 0);
    const cJSON *v;
    cJSON_ArrayForEach(v, list)
    {
        const char *name = cJSON_GetObjectItemCaseSensitive(v, "name")->valuestring;
        fl_frame_decoder_t dec;
        fl_frame_decoder_init(&dec);
        static fl_frame_t got[64];
        int count = 0;
        const cJSON *chunk;
        cJSON_ArrayForEach(chunk, cJSON_GetObjectItemCaseSensitive(v, "chunks_hex"))
        {
            static uint8_t bytes[4096];
            int n = unhex(chunk, bytes, (int)sizeof(bytes));
            for (int i = 0; i < n; i++) {
                if (fl_frame_decoder_push(&dec, bytes[i], &got[count])) {
                    count++;
                    TEST_ASSERT_TRUE_MESSAGE(count < 64, name);
                }
            }
        }
        const cJSON *expected = cJSON_GetObjectItemCaseSensitive(v, "expected_frames");
        TEST_ASSERT_EQUAL_INT_MESSAGE(cJSON_GetArraySize(expected), count, name);
        int i = 0;
        const cJSON *e;
        cJSON_ArrayForEach(e, expected)
        {
            uint8_t payload[FL_FRAMING_MAX_PAYLOAD];
            int plen = unhex(cJSON_GetObjectItemCaseSensitive(e, "payload_hex"), payload,
                             (int)sizeof(payload));
            TEST_ASSERT_EQUAL_UINT8_MESSAGE(
                type_code(cJSON_GetObjectItemCaseSensitive(e, "frame_type")->valuestring),
                got[i].type, name);
            TEST_ASSERT_EQUAL_UINT8_MESSAGE(
                cJSON_GetObjectItemCaseSensitive(e, "seq")->valueint, got[i].seq, name);
            TEST_ASSERT_EQUAL_UINT16_MESSAGE(plen, got[i].len, name);
            if (plen > 0) {
                TEST_ASSERT_EQUAL_MEMORY_MESSAGE(payload, got[i].payload, (size_t)plen, name);
            }
            i++;
        }
        const cJSON *s = cJSON_GetObjectItemCaseSensitive(v, "expected_stats");
        TEST_ASSERT_EQUAL_UINT32_MESSAGE(stat(s, "frames"), dec.stats.frames, name);
        TEST_ASSERT_EQUAL_UINT32_MESSAGE(stat(s, "crc_errors"), dec.stats.crc_errors, name);
        TEST_ASSERT_EQUAL_UINT32_MESSAGE(stat(s, "cobs_errors"), dec.stats.cobs_errors, name);
        TEST_ASSERT_EQUAL_UINT32_MESSAGE(stat(s, "short_frames"), dec.stats.short_frames, name);
        TEST_ASSERT_EQUAL_UINT32_MESSAGE(stat(s, "overflows"), dec.stats.overflows, name);
        TEST_ASSERT_EQUAL_UINT32_MESSAGE(stat(s, "unknown_types"), dec.stats.unknown_types, name);
    }
}

int main(void)
{
    char *text = fl_test_read_file("protocol/test-vectors/frames.json");
    vectors = cJSON_Parse(text);
    free(text);
    FL_BEGIN();
    if (vectors == NULL) {
        TEST_FAIL_MESSAGE("frames.json does not parse");
    }
    FL_TEST(test_crc_check_value, REQ, DEC);
    FL_TEST(test_cobs_canonical_run_of_254, REQ, DEC);
    FL_TEST(test_cobs_rejects_zero_and_overrun, REQ, DEC);
    FL_TEST(test_encode_vectors, REQ, DEC);
    FL_TEST(test_payload_too_long_is_refused, REQ, DEC);
    FL_TEST(test_stream_vectors, REQ, DEC);
    cJSON_Delete(vectors);
    return FL_END();
}
