/* Checks every framing vector in protocol/test-vectors/frames.json (decision 0003); shared by the
 * p2_framing and p3_common_vectors suites. */
#include <string.h>

#define FL_TEST_LIBRARY

#include "cJSON.h"
#include "fl/framing.h"
#include "framing_vectors.h"
#include "fl_test.h"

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

void fl_framing_check_encode_vectors(const cJSON *vectors)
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

static uint32_t stat(const cJSON *stats, const char *name)
{
    const cJSON *item = cJSON_GetObjectItemCaseSensitive(stats, name);
    TEST_ASSERT_NOT_NULL_MESSAGE(item, name);
    return (uint32_t)item->valuedouble;
}

void fl_framing_check_stream_vectors(const cJSON *vectors)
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

