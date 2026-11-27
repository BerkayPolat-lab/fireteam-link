/*
 * Integer signal processing for the man-down detector and motion mode (spec section 9.4,
 * decisions 0006 and 0038).
 *
 * Works in milli-g and milli-degrees per second only, and counts time in IMU samples at the fixed
 * 50 Hz rate, so results are bit-identical on the host, the board, and a Python replay. Means and
 * deviations come from running sums over ring buffers, so every sample costs constant time.
 * Failed reads never enter the buffers; FL_INPUTS_IMU_FAULT_AFTER_READS of them in a row raise
 * the fault, and the next good read clears it.
 *
 * Integer rules a replay must follow exactly:
 * - magnitude = floor(sqrt(x^2 + y^2 + z^2)) (fl_imu_magnitude);
 * - a mean vector component = sum / n, truncated toward zero (C division);
 * - deviation over n samples is compared as n * sum(m^2) - sum(m)^2 against limit^2 * n^2, so no
 *   square root or division is taken;
 * - the orientation test is in fl_orientation_changed.
 */
#ifndef FL_TRACKER_DETECTOR_H
#define FL_TRACKER_DETECTOR_H

#include <stdbool.h>
#include <stdint.h>

#include "fl/constants.h"
#include "fl/imu_convert.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Window lengths in samples at the 50 Hz IMU rate. */
#define FL_MD_SAMPLES(ms) ((ms) / FL_INPUTS_IMU_PERIOD_MS)
#define FL_MD_PRE_IMPACT_SAMPLES FL_MD_SAMPLES(FL_MAN_DOWN_PRE_IMPACT_MEAN_MS)       /* 50 */
#define FL_MD_ORIENTATION_SAMPLES FL_MD_SAMPLES(FL_MAN_DOWN_ORIENTATION_WINDOW_MS)  /* 100 */
#define FL_MD_STILLNESS_SAMPLES FL_MD_SAMPLES(FL_MAN_DOWN_STILLNESS_MS)             /* 1500 */
#define FL_MD_COUNTDOWN_SAMPLES FL_MD_SAMPLES(FL_MAN_DOWN_COUNTDOWN_MS)             /* 750 */
#define FL_MD_COOL_DOWN_SAMPLES FL_MD_SAMPLES(FL_MAN_DOWN_COOL_DOWN_MS)             /* 500 */
#define FL_MD_MOVING_SAMPLES FL_MD_SAMPLES(FL_MAN_DOWN_MOVING_WINDOW_MS)            /* 250 */
/* Deviation window of the stillness test: the 1,000 ms pre-impact window length. */
#define FL_MD_STILL_WINDOW_SAMPLES FL_MD_PRE_IMPACT_SAMPLES

_Static_assert(FL_MAN_DOWN_STILLNESS_MS % FL_INPUTS_IMU_PERIOD_MS == 0, "whole samples");
_Static_assert(FL_MAN_DOWN_COUNTDOWN_MS % FL_INPUTS_IMU_PERIOD_MS == 0, "whole samples");
_Static_assert(FL_MD_ORIENTATION_SAMPLES >= FL_MD_PRE_IMPACT_SAMPLES, "vector ring holds both");

typedef struct {
    /* Last FL_MD_ORIENTATION_SAMPLES acceleration vectors, for the gravity means. */
    int32_t vec[FL_MD_ORIENTATION_SAMPLES][3];
    int64_t vec_sum_long[3];  /* over the last FL_MD_ORIENTATION_SAMPLES */
    int64_t vec_sum_short[3]; /* over the last FL_MD_PRE_IMPACT_SAMPLES */
    uint16_t vec_head;
    uint16_t vec_count;
    /* Last FL_MD_MOVING_SAMPLES magnitudes, for the deviations. */
    uint16_t mag[FL_MD_MOVING_SAMPLES];
    uint64_t mag_sum_long, mag_sq_long;   /* over FL_MD_MOVING_SAMPLES */
    uint64_t mag_sum_short, mag_sq_short; /* over FL_MD_STILL_WINDOW_SAMPLES */
    uint16_t mag_head;
    uint16_t mag_count;
    uint32_t consecutive_failures;
    bool fault;
    int64_t cos_q15; /* cos(orientation threshold) in Q15, from constants.json */
} fl_detector_t;

/* What one sample (or failed read) means. */
typedef struct {
    bool good;               /* a sample, not a failed read */
    uint32_t magnitude_mg;
    bool impact;             /* magnitude at least FL_MAN_DOWN_IMPACT_THRESHOLD_MG */
    bool still_window;       /* the stillness window is full */
    bool still;              /* still_window, deviation and rotation below the limits */
    bool moving_window;      /* the motion window is full */
    bool moving_accel;       /* deviation over the motion window above the moving limit */
    bool fault_raised;       /* this failed read made it FL_INPUTS_IMU_FAULT_AFTER_READS */
    bool fault_cleared;      /* the first good read after a fault */
    int32_t pre_mean[3];     /* gravity mean over the FL_MD_PRE_IMPACT_SAMPLES before this one */
    bool pre_mean_valid;
} fl_detector_out_t;

void fl_detector_init(fl_detector_t *d);

/* Feeds one 20 ms IMU period: `sample` is NULL for a failed read. */
void fl_detector_push(fl_detector_t *d, const fl_imu_sample_t *sample, fl_detector_out_t *out);

/* Gravity mean over the last FL_MD_ORIENTATION_SAMPLES samples (fewer if not yet that many).
 * False if there are none. */
bool fl_detector_post_mean(const fl_detector_t *d, int32_t out[3]);

/* True when the angle between the two vectors is at least FL_MAN_DOWN_ORIENTATION_CHANGE_DEG:
 * dot(a, b) * 32768 <= cos_q15 * |a| * |b|, with |v| = floor(sqrt(v . v)). A zero vector
 * counts as no change. */
bool fl_orientation_changed(const fl_detector_t *d, const int32_t a[3], const int32_t b[3]);

/* Integer deviation test: true when the deviation of n values is at least `limit`. */
bool fl_deviation_at_least(uint64_t n, uint64_t sum, uint64_t sum_sq, uint32_t limit);

#ifdef __cplusplus
}
#endif

#endif /* FL_TRACKER_DETECTOR_H */
