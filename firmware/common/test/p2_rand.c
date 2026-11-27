/* P2-R07: random waits use the spec section 1 mapping, for the CAD retry wait (decision 0028). */
#include "fl/constants.h"
#include "fl/rand.h"
#include "fl_test.h"

#define REQ "P2-R07"
#define DEC "0028,0004"

static void test_range_ends_and_middle(void)
{
    const uint32_t lo = FL_FRAMING_CAD_WAIT_MIN_MS;
    const uint32_t hi = FL_FRAMING_CAD_WAIT_MAX_MS;
    TEST_ASSERT_EQUAL_UINT32(lo, fl_rand_range(0, lo, hi));
    TEST_ASSERT_EQUAL_UINT32(hi, fl_rand_range(UINT32_MAX, lo, hi));
    TEST_ASSERT_EQUAL_UINT32(100, fl_rand_range(0x80000000u, lo, hi));
}

static void test_full_range_and_single_value(void)
{
    TEST_ASSERT_EQUAL_UINT32(UINT32_MAX, fl_rand_range(UINT32_MAX, 0, UINT32_MAX));
    TEST_ASSERT_EQUAL_UINT32(0xDEADBEEFu, fl_rand_range(0xDEADBEEFu, 0, UINT32_MAX));
    TEST_ASSERT_EQUAL_UINT32(7, fl_rand_range(0x12345678u, 7, 7));
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_range_ends_and_middle, REQ, DEC);
    FL_TEST(test_full_range_and_single_value, REQ, DEC);
    return FL_END();
}
