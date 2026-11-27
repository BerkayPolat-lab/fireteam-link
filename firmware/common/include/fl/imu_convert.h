/*
 * MPU-6050 raw-to-unit conversion (decision 0024).
 *
 * Acceleration in milli-g and rotation in milli-degrees per second, as integers, so the man-down
 * detector and the Phase 11 analysis see identical values on the host and on the board.
 */
#ifndef FL_IMU_CONVERT_H
#define FL_IMU_CONVERT_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Register values of ACCEL_CONFIG AFS_SEL and GYRO_CONFIG FS_SEL. */
typedef enum { FL_ACCEL_2G = 0, FL_ACCEL_4G = 1, FL_ACCEL_8G = 2, FL_ACCEL_16G = 3 } fl_accel_range_t;
typedef enum {
    FL_GYRO_250DPS = 0,
    FL_GYRO_500DPS = 1,
    FL_GYRO_1000DPS = 2,
    FL_GYRO_2000DPS = 3,
} fl_gyro_range_t;

/* Ranges chosen in decision 0024. */
#define FL_IMU_ACCEL_RANGE FL_ACCEL_8G
#define FL_IMU_GYRO_RANGE FL_GYRO_500DPS
/* CONFIG register DLPF_CFG 4: accelerometer 21 Hz, gyroscope 20 Hz bandwidth. */
#define FL_IMU_DLPF_CFG 4u
/* Length of one burst read from ACCEL_XOUT_H (0x3B) to GYRO_ZOUT_L (0x48). */
#define FL_IMU_BURST_LEN 14u

typedef struct {
    int32_t accel_mg[3];
    int32_t gyro_mdps[3];
    int32_t temp_cdeg; /* hundredths of a degree Celsius */
} fl_imu_sample_t;

int32_t fl_imu_accel_mg(int16_t raw, fl_accel_range_t range);
int32_t fl_imu_gyro_mdps(int16_t raw, fl_gyro_range_t range);
int32_t fl_imu_temp_cdeg(int16_t raw);

/* Converts one big-endian burst read at the given ranges. */
void fl_imu_decode_burst(const uint8_t raw[FL_IMU_BURST_LEN], fl_accel_range_t accel,
                         fl_gyro_range_t gyro, fl_imu_sample_t *out);

/* Integer square root, for magnitudes. */
uint32_t fl_isqrt64(uint64_t value);

/* Magnitude of a three-axis vector, in the vector's units. */
uint32_t fl_imu_magnitude(const int32_t v[3]);

#ifdef __cplusplus
}
#endif

#endif /* FL_IMU_CONVERT_H */
