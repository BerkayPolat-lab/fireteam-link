/* Integer man-down detector (decision 0038). */
#include "fl_tracker/detector.h"

#include <math.h>
#include <string.h>

#define GYRO_LIMIT_MDPS (FL_MAN_DOWN_STILLNESS_GYRO_DPS * 1000u)

void fl_detector_init(fl_detector_t *d)
{
    memset(d, 0, sizeof(*d));
    /* The only floating point in the detector, evaluated once: the threshold as an integer. */
    const double pi = 3.14159265358979323846;
#ifdef FL_MD_BENCH_ANGLE_DEG
    const int orientation_deg = FL_MD_BENCH_ANGLE_DEG;
#else
    const int orientation_deg = FL_MAN_DOWN_ORIENTATION_CHANGE_DEG;
#endif
    d->cos_q15 = (int64_t)llround(cos(orientation_deg * pi / 180.0) * 32768.0);
}

bool fl_deviation_at_least(uint64_t n, uint64_t sum, uint64_t sum_sq, uint32_t limit)
{
    /* n * sum_sq - sum^2 is n^2 times the variance, never negative for real data. */
    uint64_t spread = n * sum_sq;
    uint64_t sq = sum * sum;
    uint64_t scaled = spread > sq ? spread - sq : 0;
    return scaled >= (uint64_t)limit * limit * n * n;
}

static void push_vector(fl_detector_t *d, const int32_t v[3])
{
    /* The vector leaving the short window is FL_MD_PRE_IMPACT_SAMPLES back from the head. */
    if (d->vec_count >= FL_MD_PRE_IMPACT_SAMPLES) {
        uint16_t idx = (uint16_t)((d->vec_head + FL_MD_ORIENTATION_SAMPLES -
                                   FL_MD_PRE_IMPACT_SAMPLES) % FL_MD_ORIENTATION_SAMPLES);
        for (int i = 0; i < 3; i++) {
            d->vec_sum_short[i] -= d->vec[idx][i];
        }
    }
    if (d->vec_count >= FL_MD_ORIENTATION_SAMPLES) {
        for (int i = 0; i < 3; i++) {
            d->vec_sum_long[i] -= d->vec[d->vec_head][i];
        }
    } else {
        d->vec_count++;
    }
    for (int i = 0; i < 3; i++) {
        d->vec[d->vec_head][i] = v[i];
        d->vec_sum_long[i] += v[i];
        d->vec_sum_short[i] += v[i];
    }
    d->vec_head = (uint16_t)((d->vec_head + 1u) % FL_MD_ORIENTATION_SAMPLES);
}

static void push_magnitude(fl_detector_t *d, uint16_t m)
{
    if (d->mag_count >= FL_MD_STILL_WINDOW_SAMPLES) {
        uint16_t idx = (uint16_t)((d->mag_head + FL_MD_MOVING_SAMPLES -
                                   FL_MD_STILL_WINDOW_SAMPLES) % FL_MD_MOVING_SAMPLES);
        uint64_t old = d->mag[idx];
        d->mag_sum_short -= old;
        d->mag_sq_short -= old * old;
    }
    if (d->mag_count >= FL_MD_MOVING_SAMPLES) {
        uint64_t old = d->mag[d->mag_head];
        d->mag_sum_long -= old;
        d->mag_sq_long -= old * old;
    } else {
        d->mag_count++;
    }
    d->mag[d->mag_head] = m;
    d->mag_sum_long += m;
    d->mag_sq_long += (uint64_t)m * m;
    d->mag_sum_short += m;
    d->mag_sq_short += (uint64_t)m * m;
    d->mag_head = (uint16_t)((d->mag_head + 1u) % FL_MD_MOVING_SAMPLES);
}

static bool mean_of(const int64_t sum[3], uint16_t n, int32_t out[3])
{
    if (n == 0) {
        return false;
    }
    for (int i = 0; i < 3; i++) {
        out[i] = (int32_t)(sum[i] / n); /* truncated toward zero */
    }
    return true;
}

void fl_detector_push(fl_detector_t *d, const fl_imu_sample_t *sample, fl_detector_out_t *out)
{
    memset(out, 0, sizeof(*out));
    if (sample == NULL) {
        d->consecutive_failures++;
        if (!d->fault && d->consecutive_failures >= FL_INPUTS_IMU_FAULT_AFTER_READS) {
            d->fault = true;
            out->fault_raised = true;
        }
        return;
    }
    out->good = true;
    d->consecutive_failures = 0;
    if (d->fault) {
        d->fault = false;
        out->fault_cleared = true;
    }
    uint16_t short_n = d->vec_count < FL_MD_PRE_IMPACT_SAMPLES ? d->vec_count
                                                                : FL_MD_PRE_IMPACT_SAMPLES;
    out->pre_mean_valid = mean_of(d->vec_sum_short, short_n, out->pre_mean);

    uint32_t m = fl_imu_magnitude(sample->accel_mg);
    out->magnitude_mg = m;
    out->impact = m >= FL_MAN_DOWN_IMPACT_THRESHOLD_MG;
    push_vector(d, sample->accel_mg);
    push_magnitude(d, m > UINT16_MAX ? UINT16_MAX : (uint16_t)m);

    out->still_window = d->mag_count >= FL_MD_STILL_WINDOW_SAMPLES;
    if (out->still_window) {
        bool deviating = fl_deviation_at_least(FL_MD_STILL_WINDOW_SAMPLES, d->mag_sum_short,
                                               d->mag_sq_short,
                                               FL_MAN_DOWN_STILLNESS_ACCEL_STD_MG);
        bool rotating = fl_imu_magnitude(sample->gyro_mdps) >= GYRO_LIMIT_MDPS;
        out->still = !deviating && !rotating;
    }
    out->moving_window = d->mag_count >= FL_MD_MOVING_SAMPLES;
    if (out->moving_window) {
        /* "above 0.08 g": strictly greater, so at least limit + 1 in integer milli-g. */
        out->moving_accel = fl_deviation_at_least(FL_MD_MOVING_SAMPLES, d->mag_sum_long,
                                                  d->mag_sq_long,
                                                  FL_MAN_DOWN_MOVING_ACCEL_STD_MG + 1u);
    }
}

bool fl_detector_post_mean(const fl_detector_t *d, int32_t out[3])
{
    return mean_of(d->vec_sum_long, d->vec_count, out);
}

bool fl_orientation_changed(const fl_detector_t *d, const int32_t a[3], const int32_t b[3])
{
    int64_t dot = 0;
    uint64_t aa = 0;
    uint64_t bb = 0;
    for (int i = 0; i < 3; i++) {
        dot += (int64_t)a[i] * b[i];
        aa += (uint64_t)((int64_t)a[i] * a[i]);
        bb += (uint64_t)((int64_t)b[i] * b[i]);
    }
    if (aa == 0 || bb == 0) {
        return false;
    }
    int64_t na = (int64_t)fl_isqrt64(aa);
    int64_t nb = (int64_t)fl_isqrt64(bb);
    return dot * 32768 <= d->cos_q15 * na * nb;
}
