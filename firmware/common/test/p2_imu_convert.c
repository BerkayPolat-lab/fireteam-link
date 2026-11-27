/* P2-R02: raw-to-unit conversion at the chosen ranges (decisions 0024, 0006). */
#include "fl/imu_convert.h"
#include "fl_test.h"

#define REQ "P2-R02"
#define DEC "0024,0006"

static void test_chosen_ranges(void)
{
    TEST_ASSERT_EQUAL_INT(FL_ACCEL_8G, FL_IMU_ACCEL_RANGE);
    TEST_ASSERT_EQUAL_INT(FL_GYRO_500DPS, FL_IMU_GYRO_RANGE);
    /* DLPF 4 is about 21 Hz, below the 25 Hz Nyquist limit of 50 Hz sampling. */
    TEST_ASSERT_EQUAL_UINT(4, FL_IMU_DLPF_CFG);
}

static void test_accel_at_8g(void)
{
    TEST_ASSERT_EQUAL_INT32(0, fl_imu_accel_mg(0, FL_ACCEL_8G));
    TEST_ASSERT_EQUAL_INT32(1000, fl_imu_accel_mg(4096, FL_ACCEL_8G));
    TEST_ASSERT_EQUAL_INT32(-1000, fl_imu_accel_mg(-4096, FL_ACCEL_8G));
    TEST_ASSERT_EQUAL_INT32(2500, fl_imu_accel_mg(10240, FL_ACCEL_8G)); /* impact threshold */
    TEST_ASSERT_EQUAL_INT32(8000, fl_imu_accel_mg(32767, FL_ACCEL_8G));
    TEST_ASSERT_EQUAL_INT32(-8000, fl_imu_accel_mg(-32768, FL_ACCEL_8G));
    /* One LSB is 0.244 mg, far finer than the 50 mg stillness limit. */
    TEST_ASSERT_EQUAL_INT32(0, fl_imu_accel_mg(1, FL_ACCEL_8G));
    TEST_ASSERT_EQUAL_INT32(50, fl_imu_accel_mg(205, FL_ACCEL_8G));
}

static void test_accel_other_ranges(void)
{
    TEST_ASSERT_EQUAL_INT32(1000, fl_imu_accel_mg(16384, FL_ACCEL_2G));
    TEST_ASSERT_EQUAL_INT32(1000, fl_imu_accel_mg(8192, FL_ACCEL_4G));
    TEST_ASSERT_EQUAL_INT32(1000, fl_imu_accel_mg(2048, FL_ACCEL_16G));
}

static void test_gyro_at_500dps(void)
{
    TEST_ASSERT_EQUAL_INT32(0, fl_imu_gyro_mdps(0, FL_GYRO_500DPS));
    TEST_ASSERT_EQUAL_INT32(10000, fl_imu_gyro_mdps(655, FL_GYRO_500DPS));
    TEST_ASSERT_EQUAL_INT32(-10000, fl_imu_gyro_mdps(-655, FL_GYRO_500DPS));
    TEST_ASSERT_EQUAL_INT32(500260, fl_imu_gyro_mdps(32767, FL_GYRO_500DPS));
    TEST_ASSERT_EQUAL_INT32(-500275, fl_imu_gyro_mdps(-32768, FL_GYRO_500DPS));
}

static void test_gyro_other_ranges(void)
{
    TEST_ASSERT_EQUAL_INT32(1000, fl_imu_gyro_mdps(131, FL_GYRO_250DPS));
    TEST_ASSERT_EQUAL_INT32(10000, fl_imu_gyro_mdps(328, FL_GYRO_1000DPS));
    TEST_ASSERT_EQUAL_INT32(10000, fl_imu_gyro_mdps(164, FL_GYRO_2000DPS));
}

static void test_burst_decode_big_endian(void)
{
    /* ax = 4096, ay = -4096, az = 0x0800, temp = -521, gx = 655, gy = -655, gz = 0. */
    const uint8_t raw[FL_IMU_BURST_LEN] = {0x10, 0x00, 0xF0, 0x00, 0x08, 0x00, 0xFD, 0xF7,
                                           0x02, 0x8F, 0xFD, 0x71, 0x00, 0x00};
    fl_imu_sample_t s;
    fl_imu_decode_burst(raw, FL_ACCEL_8G, FL_GYRO_500DPS, &s);
    TEST_ASSERT_EQUAL_INT32(1000, s.accel_mg[0]);
    TEST_ASSERT_EQUAL_INT32(-1000, s.accel_mg[1]);
    TEST_ASSERT_EQUAL_INT32(500, s.accel_mg[2]);
    TEST_ASSERT_EQUAL_INT32(10000, s.gyro_mdps[0]);
    TEST_ASSERT_EQUAL_INT32(-10000, s.gyro_mdps[1]);
    TEST_ASSERT_EQUAL_INT32(0, s.gyro_mdps[2]);
    TEST_ASSERT_EQUAL_INT32(3500, s.temp_cdeg); /* -521 / 340 + 36.53 = 35.00 C */
}

static void test_magnitude(void)
{
    const int32_t at_rest[3] = {0, 0, 1000};
    const int32_t tilted[3] = {577, 577, 577};
    const int32_t full[3] = {-8000, -8000, -8000};
    TEST_ASSERT_EQUAL_UINT32(1000, fl_imu_magnitude(at_rest));
    TEST_ASSERT_EQUAL_UINT32(999, fl_imu_magnitude(tilted));
    TEST_ASSERT_EQUAL_UINT32(13856, fl_imu_magnitude(full));
    TEST_ASSERT_EQUAL_UINT32(0, fl_isqrt64(0));
    TEST_ASSERT_EQUAL_UINT32(4294967295u, fl_isqrt64(18446744065119617025ULL));
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_chosen_ranges, REQ, DEC);
    FL_TEST(test_accel_at_8g, REQ, DEC);
    FL_TEST(test_accel_other_ranges, REQ, DEC);
    FL_TEST(test_gyro_at_500dps, REQ, DEC);
    FL_TEST(test_gyro_other_ranges, REQ, DEC);
    FL_TEST(test_burst_decode_big_endian, REQ, DEC);
    FL_TEST(test_magnitude, REQ, DEC);
    return FL_END();
}
