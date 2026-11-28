/* P2-R08: the gateway framer passes every Phase 1 framing vector (decision 0003). */
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "fl/framing.h"
#include "fl_test.h"
#include "framing_vectors.h"

#define REQ "P2-R08"
#define DEC "0003,0029"

static cJSON *vectors;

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
    fl_framing_check_encode_vectors(vectors);
}

static void test_payload_too_long_is_refused(void)
{
    uint8_t payload[FL_FRAMING_MAX_PAYLOAD + 1] = {0};
    uint8_t out[FL_FRAMING_MAX_ENCODED];
    TEST_ASSERT_EQUAL_size_t(0, fl_frame_encode(1, 0, payload, sizeof(payload), out));
}

static void test_stream_vectors(void)
{
    fl_framing_check_stream_vectors(vectors);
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
