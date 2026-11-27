/* P2-R04: battery voltage, correction, and the voltage-to-percentage mapping (decision 0025). */
#include "fl/battery.h"
#include "fl_test.h"

#define REQ "P2-R04"
#define DEC "0025"

static void test_percentage_at_and_beyond_the_edges(void)
{
    unsigned n;
    const fl_battery_point_t *t = fl_battery_table(&n);
    TEST_ASSERT_EQUAL_UINT8(0, fl_battery_percent(0)); /* unavailable */
    TEST_ASSERT_EQUAL_UINT8(0, fl_battery_percent(1));
    TEST_ASSERT_EQUAL_UINT8(0, fl_battery_percent((uint16_t)(t[0].mv - 1)));
    TEST_ASSERT_EQUAL_UINT8(0, fl_battery_percent(t[0].mv));
    TEST_ASSERT_EQUAL_UINT8(100, fl_battery_percent(t[n - 1].mv));
    TEST_ASSERT_EQUAL_UINT8(100, fl_battery_percent((uint16_t)(t[n - 1].mv + 1)));
    TEST_ASSERT_EQUAL_UINT8(100, fl_battery_percent(0xFFFF));
}

static void test_percentage_at_table_points_and_between(void)
{
    unsigned n;
    const fl_battery_point_t *t = fl_battery_table(&n);
    for (unsigned i = 0; i < n; i++) {
        TEST_ASSERT_EQUAL_UINT8(t[i].percent, fl_battery_percent(t[i].mv));
    }
    TEST_ASSERT_EQUAL_UINT8(33, fl_battery_percent(3725)); /* halfway from 25% to 40% is 32.5 */
}

static void test_table_is_monotonic_and_percentage_never_decreases(void)
{
    unsigned n;
    const fl_battery_point_t *t = fl_battery_table(&n);
    TEST_ASSERT_TRUE(n >= 2);
    TEST_ASSERT_EQUAL_UINT8(0, t[0].percent);
    TEST_ASSERT_EQUAL_UINT8(100, t[n - 1].percent);
    for (unsigned i = 1; i < n; i++) {
        TEST_ASSERT_TRUE(t[i].mv > t[i - 1].mv);
        TEST_ASSERT_TRUE(t[i].percent >= t[i - 1].percent);
    }
    uint8_t last = 0;
    for (uint32_t mv = 1; mv <= 4500; mv++) {
        uint8_t p = fl_battery_percent((uint16_t)mv);
        TEST_ASSERT_TRUE(p >= last);
        last = p;
    }
}

static void test_low_battery_threshold(void)
{
    TEST_ASSERT_FALSE(fl_battery_low(0));
    TEST_ASSERT_TRUE(fl_battery_low(FL_BATTERY_LOW_MV - 1));
    TEST_ASSERT_FALSE(fl_battery_low(FL_BATTERY_LOW_MV));
}

static void test_divider_and_identity_correction(void)
{
    const fl_battery_cal_t id = FL_BATTERY_CAL_IDENTITY;
    TEST_ASSERT_EQUAL_UINT16(4198, fl_battery_mv(820, &id)); /* 820 mV x 5.12 */
    TEST_ASSERT_EQUAL_UINT16(0, fl_battery_mv(0, &id));
    TEST_ASSERT_EQUAL_UINT16(0xFFFF, fl_battery_mv(20000, &id));
}

static void test_two_point_correction_reproduces_the_meter(void)
{
    fl_battery_cal_t cal;
    TEST_ASSERT_TRUE(fl_battery_cal_from_points(3600, 3650, 4100, 4180, &cal));
    TEST_ASSERT_EQUAL_INT32(1060000, cal.gain_ppm);
    TEST_ASSERT_INT_WITHIN(1, 3650, fl_battery_apply_cal(3600, &cal));
    TEST_ASSERT_INT_WITHIN(1, 4180, fl_battery_apply_cal(4100, &cal));
    /* Between and beyond the calibration points the correction stays linear. */
    TEST_ASSERT_INT_WITHIN(1, 3915, fl_battery_apply_cal(3850, &cal));
}

static void test_correction_rejects_bad_points(void)
{
    fl_battery_cal_t cal = FL_BATTERY_CAL_IDENTITY;
    TEST_ASSERT_FALSE(fl_battery_cal_from_points(3700, 3700, 3700, 4100, &cal));
    TEST_ASSERT_FALSE(fl_battery_cal_from_points(3600, 3600, 4100, 3600, &cal)); /* gain 0 */
    TEST_ASSERT_FALSE(fl_battery_cal_from_points(3600, 1000, 4100, 2500, &cal)); /* offset */
    TEST_ASSERT_EQUAL_INT32(1000000, cal.gain_ppm);
}

static void test_correction_clamps(void)
{
    const fl_battery_cal_t low = {1000000, -500};
    const fl_battery_cal_t high = {1500000, 1000};
    TEST_ASSERT_EQUAL_UINT16(0, fl_battery_apply_cal(100, &low));
    TEST_ASSERT_EQUAL_UINT16(0xFFFF, fl_battery_apply_cal(60000, &high));
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_percentage_at_and_beyond_the_edges, REQ, DEC);
    FL_TEST(test_percentage_at_table_points_and_between, REQ, DEC);
    FL_TEST(test_table_is_monotonic_and_percentage_never_decreases, REQ, DEC);
    FL_TEST(test_low_battery_threshold, REQ, DEC);
    FL_TEST(test_divider_and_identity_correction, REQ, DEC);
    FL_TEST(test_two_point_correction_reproduces_the_meter, REQ, DEC);
    FL_TEST(test_correction_rejects_bad_points, REQ, DEC);
    FL_TEST(test_correction_clamps, REQ, DEC);
    return FL_END();
}
