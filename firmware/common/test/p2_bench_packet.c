/* P2-R07: the bench packet has STATUS's size and decodes identically in C and Python
 * (decisions 0031, 0004). The hex below is also asserted by commandpost/tests/bench. */
#include "fl/bench_packet.h"
#include "fl/constants.h"
#include "fl_test.h"

#define REQ "P2-R07"
#define DEC "0031,0004"

#define EXAMPLE_HEX \
    "464c42320701e8030000a0860100d00f21082cee561c42ee2ff900000000" \
    "000000000000000000000000000000"

static const fl_bench_packet_t EXAMPLE = {
    .sender = 7,
    .kind = FL_BENCH_KIND_PERIODIC,
    .seq = 1000,
    .uptime_ms = 100000,
    .battery_mv = 4048,
    .flags = FL_BENCH_FLAG_FIX_VALID | FL_BENCH_FLAG_LOW_BATTERY,
    .sats = 8,
    .lat_e7 = 475459116,
    .lon_e7 = -114299326,
};

static void test_same_length_as_status(void)
{
    TEST_ASSERT_EQUAL_UINT(FL_PACKET_HEADER_LEN + FL_BODY_LEN_STATUS + FL_PACKET_TAG_LEN,
                           FL_BENCH_PACKET_LEN);
}

static void test_encodes_to_the_shared_example(void)
{
    uint8_t expected[FL_BENCH_PACKET_LEN];
    TEST_ASSERT_EQUAL_INT(FL_BENCH_PACKET_LEN,
                          fl_test_unhex(EXAMPLE_HEX, expected, (int)sizeof(expected)));
    uint8_t out[FL_BENCH_PACKET_LEN];
    fl_bench_packet_encode(&EXAMPLE, out);
    TEST_ASSERT_EQUAL_MEMORY(expected, out, FL_BENCH_PACKET_LEN);
}

static void test_round_trip(void)
{
    uint8_t out[FL_BENCH_PACKET_LEN];
    fl_bench_packet_encode(&EXAMPLE, out);
    fl_bench_packet_t p;
    TEST_ASSERT_TRUE(fl_bench_packet_decode(out, sizeof(out), &p));
    TEST_ASSERT_EQUAL_MEMORY(&EXAMPLE.sender, &p.sender, 1);
    TEST_ASSERT_EQUAL_UINT32(EXAMPLE.seq, p.seq);
    TEST_ASSERT_EQUAL_UINT32(EXAMPLE.uptime_ms, p.uptime_ms);
    TEST_ASSERT_EQUAL_UINT16(EXAMPLE.battery_mv, p.battery_mv);
    TEST_ASSERT_EQUAL_INT32(EXAMPLE.lat_e7, p.lat_e7);
    TEST_ASSERT_EQUAL_INT32(EXAMPLE.lon_e7, p.lon_e7);
}

static void test_rejects_other_packets(void)
{
    uint8_t out[FL_BENCH_PACKET_LEN];
    fl_bench_packet_t p;
    fl_bench_packet_encode(&EXAMPLE, out);
    TEST_ASSERT_FALSE(fl_bench_packet_decode(out, sizeof(out) - 1, &p));
    out[44] = 1;
    TEST_ASSERT_FALSE(fl_bench_packet_decode(out, sizeof(out), &p));
    fl_bench_packet_encode(&EXAMPLE, out);
    out[0] = 0x21; /* a protocol ver_type byte */
    TEST_ASSERT_FALSE(fl_bench_packet_decode(out, sizeof(out), &p));
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_same_length_as_status, REQ, DEC);
    FL_TEST(test_encodes_to_the_shared_example, REQ, DEC);
    FL_TEST(test_round_trip, REQ, DEC);
    FL_TEST(test_rejects_other_packets, REQ, DEC);
    return FL_END();
}
