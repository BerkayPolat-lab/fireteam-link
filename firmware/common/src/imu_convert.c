#include "fl/imu_convert.h"

/* value * num / den rounded to nearest, halves away from zero. */
static int32_t scale(int32_t value, int32_t num, int32_t den)
{
    int64_t product = (int64_t)value * num;
    int64_t half = den / 2;
    int64_t q = product >= 0 ? (product + half) / den : (product - half) / den;
    return (int32_t)q;
}

int32_t fl_imu_accel_mg(int16_t raw, fl_accel_range_t range)
{
    /* Sensitivity 16384, 8192, 4096, 2048 LSB/g. */
    static const int32_t lsb_per_g[4] = {16384, 8192, 4096, 2048};
    return scale(raw, 1000, lsb_per_g[(unsigned)range & 3u]);
}

int32_t fl_imu_gyro_mdps(int16_t raw, fl_gyro_range_t range)
{
    /* Sensitivity 131, 65.5, 32.8, 16.4 LSB/(deg/s), written in tenths. */
    static const int32_t lsb_x10[4] = {1310, 655, 328, 164};
    return scale(raw, 10000, lsb_x10[(unsigned)range & 3u]);
}

int32_t fl_imu_temp_cdeg(int16_t raw)
{
    /* Datasheet: temperature = raw / 340 + 36.53 degrees Celsius. */
    return scale(raw, 100, 340) + 3653;
}

static int16_t be16(const uint8_t *p)
{
    return (int16_t)(uint16_t)((uint16_t)(p[0] << 8) | p[1]);
}

void fl_imu_decode_burst(const uint8_t raw[FL_IMU_BURST_LEN], fl_accel_range_t accel,
                         fl_gyro_range_t gyro, fl_imu_sample_t *out)
{
    for (int axis = 0; axis < 3; axis++) {
        out->accel_mg[axis] = fl_imu_accel_mg(be16(&raw[2 * axis]), accel);
        out->gyro_mdps[axis] = fl_imu_gyro_mdps(be16(&raw[8 + 2 * axis]), gyro);
    }
    out->temp_cdeg = fl_imu_temp_cdeg(be16(&raw[6]));
}

uint32_t fl_isqrt64(uint64_t value)
{
    uint64_t result = 0;
    uint64_t bit = 1ULL << 62;
    while (bit > value) {
        bit >>= 2;
    }
    while (bit != 0) {
        if (value >= result + bit) {
            value -= result + bit;
            result = (result >> 1) + bit;
        } else {
            result >>= 1;
        }
        bit >>= 2;
    }
    return (uint32_t)result;
}

uint32_t fl_imu_magnitude(const int32_t v[3])
{
    uint64_t sum = 0;
    for (int i = 0; i < 3; i++) {
        int64_t c = v[i];
        sum += (uint64_t)(c * c);
    }
    return fl_isqrt64(sum);
}
