/*
 * P3-R05: the man-down detector implements impact, orientation change, and 30 s of stillness,
 * followed by a 15 s buzzer countdown (spec section 9.4; decisions 0006, 0038).
 *
 * Synthetic cases drive the core sample by sample; every CSV trace in traces/ (synthetic now,
 * recorded on the bench later) is replayed and must end in the outcome its header names.
 */
#include <dirent.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fakes.h"
#include "fl_test.h"

#define REQ "P3-R05"
#define DEC "0006,0038"

static sim_t sim;

static void boot(void)
{
    fl_core_config_t cfg = fake_config(2, false);
    sim_init(&sim, &cfg);
    sim.imu_feed = false;
    sim_upright(&sim, 300); /* fill every window with standing still */
}

static fl_md_state_t md(void)
{
    return sim.core.md;
}

static void test_impact_alone_returns_to_monitoring(void)
{
    boot();
    sim_impact(&sim, 3000);
    TEST_ASSERT_EQUAL_INT(FL_MD_IMPACT_SEEN, md());
    sim_upright(&sim, FL_MD_ORIENTATION_SAMPLES - 1u);
    TEST_ASSERT_EQUAL_INT(FL_MD_IMPACT_SEEN, md());
    sim_upright(&sim, 1); /* 2,000 ms without an orientation change: row M4 */
    TEST_ASSERT_EQUAL_INT(FL_MD_MONITORING, md());
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "state", "M4,man_down"));
}

static void test_impact_and_orientation_change_then_movement(void)
{
    boot();
    sim_fall(&sim);
    TEST_ASSERT_EQUAL_INT(FL_MD_STILLNESS_CHECK, md());
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "state", "M3,man_down"));
    sim_lying(&sim, 500);
    /* Getting up: the magnitude swings between 0.9 and 1.15 g, a 1 s standard deviation well
     * above 0.05 g once enough of the window holds the motion. */
    fl_imu_sample_t a = fake_sample(900, 0, 0), b = fake_sample(1150, 0, 0);
    for (int i = 0; i < 25 && md() != FL_MD_MONITORING; i++) {
        sim_feed(&sim, &a, 1);
        sim_feed(&sim, &b, 1);
    }
    TEST_ASSERT_EQUAL_INT(FL_MD_MONITORING, md());
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "state", "M6,man_down"));
    TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_MAN_DOWN, 0));
}

static void test_rotation_alone_counts_as_movement(void)
{
    boot();
    sim_fall(&sim);
    fl_imu_sample_t turning = fake_sample(1000, 0, 0);
    turning.gyro_mdps[2] = 10000; /* 10 degrees per second */
    sim_feed(&sim, &turning, 1);
    TEST_ASSERT_EQUAL_INT(FL_MD_MONITORING, md());
    boot();
    sim_fall(&sim);
    turning.gyro_mdps[2] = 9999;
    sim_feed(&sim, &turning, 1);
    TEST_ASSERT_EQUAL_INT(FL_MD_STILLNESS_CHECK, md());
}

static void test_full_sequence_raises_the_alarm(void)
{
    boot();
    sim_fall(&sim);
    sim_lying(&sim, FL_MD_STILLNESS_SAMPLES);
    TEST_ASSERT_EQUAL_INT(FL_MD_COUNTDOWN, md());
    TEST_ASSERT_EQUAL_INT(FL_BUZZ_COUNTDOWN, sim.world.last_pattern);
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_COUNTDOWN, sim.world.screen.kind);
    TEST_ASSERT_EQUAL_UINT8(15, sim.world.screen.seconds_left);
    sim_lying(&sim, FL_MD_COUNTDOWN_SAMPLES);
    TEST_ASSERT_EQUAL_INT(FL_MD_ALARM_ACTIVE, md());
    TEST_ASSERT_EQUAL_INT(FL_BUZZ_COUNT, sim.world.last_pattern); /* the tone stopped */
    TEST_ASSERT_EQUAL_size_t(1, sim_count(&sim, FL_MSG_MAN_DOWN, 0));
}

static void test_stillness_boundary_1499_and_1500_samples(void)
{
    boot();
    sim_fall(&sim);
    sim_lying(&sim, FL_MD_STILLNESS_SAMPLES - 1u); /* 29,980 ms */
    TEST_ASSERT_EQUAL_INT(FL_MD_STILLNESS_CHECK, md());
    sim_lying(&sim, 1); /* 30,000 ms */
    TEST_ASSERT_EQUAL_INT(FL_MD_COUNTDOWN, md());
}

static void test_countdown_boundary_749_and_750_samples(void)
{
    boot();
    sim_fall(&sim);
    sim_lying(&sim, FL_MD_STILLNESS_SAMPLES);
    sim_lying(&sim, FL_MD_COUNTDOWN_SAMPLES - 1u); /* 14,980 ms */
    TEST_ASSERT_EQUAL_INT(FL_MD_COUNTDOWN, md());
    TEST_ASSERT_EQUAL_UINT8(1, sim.world.screen.seconds_left);
    TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_MAN_DOWN, 0));
    sim_lying(&sim, 1); /* 15,000 ms */
    TEST_ASSERT_EQUAL_INT(FL_MD_ALARM_ACTIVE, md());
    TEST_ASSERT_EQUAL_size_t(1, sim_count(&sim, FL_MSG_MAN_DOWN, 0));
}

/* Posture after the impact at `deg` degrees from upright. */
static bool orientation_triggers(double deg)
{
    boot();
    sim_impact(&sim, 3000);
    double r = deg * 3.14159265358979323846 / 180.0;
    fl_imu_sample_t tilted = fake_sample((int32_t)lround(1000.0 * sin(r)), 0,
                                         (int32_t)lround(1000.0 * cos(r)));
    sim_feed(&sim, &tilted, FL_MD_ORIENTATION_SAMPLES);
    return md() == FL_MD_STILLNESS_CHECK;
}

static void test_orientation_just_under_and_over_60_degrees(void)
{
    TEST_ASSERT_FALSE(orientation_triggers(59.0));
    TEST_ASSERT_TRUE(orientation_triggers(61.0));
    TEST_ASSERT_TRUE(orientation_triggers(90.0));
    TEST_ASSERT_TRUE(orientation_triggers(180.0));
    TEST_ASSERT_FALSE(orientation_triggers(30.0));
}

static void test_orientation_threshold_in_integers(void)
{
    fl_detector_t d;
    fl_detector_init(&d);
    TEST_ASSERT_EQUAL_INT64(16384, d.cos_q15); /* cos 60 degrees in Q15 */
    const int32_t up[3] = {0, 0, 1000};
    const int32_t at_59[3] = {857, 0, 515};
    const int32_t at_61[3] = {875, 0, 485};
    const int32_t zero[3] = {0, 0, 0};
    TEST_ASSERT_FALSE(fl_orientation_changed(&d, up, at_59));
    TEST_ASSERT_TRUE(fl_orientation_changed(&d, up, at_61));
    TEST_ASSERT_FALSE(fl_orientation_changed(&d, up, zero));
}

static void test_impact_just_under_and_over_2_5_g(void)
{
    boot();
    fl_imu_sample_t under = fake_sample(0, 0, 2499);
    sim_feed(&sim, &under, 1);
    TEST_ASSERT_EQUAL_INT(FL_MD_MONITORING, md());
    fl_imu_sample_t over = fake_sample(0, 0, 2500);
    sim_feed(&sim, &over, 1);
    TEST_ASSERT_EQUAL_INT(FL_MD_IMPACT_SEEN, md());
}

static void test_failed_reads_never_count_as_stillness(void)
{
    boot();
    sim_fall(&sim);
    sim_lying(&sim, 1000);
    /* 24 failed reads in a row: no fault, and no stillness credit. */
    sim_feed(&sim, NULL, FL_INPUTS_IMU_FAULT_AFTER_READS - 1u);
    TEST_ASSERT_EQUAL_INT(FL_MD_STILLNESS_CHECK, md());
    TEST_ASSERT_FALSE(fl_core_flags(&sim.core, sim.now) & FL_FLAG_IMU_FAULT);
    sim_lying(&sim, FL_MD_STILLNESS_SAMPLES - 1000u - 1u);
    TEST_ASSERT_EQUAL_INT(FL_MD_STILLNESS_CHECK, md()); /* 1,499 good samples */
    sim_lying(&sim, 1);
    TEST_ASSERT_EQUAL_INT(FL_MD_COUNTDOWN, md());
}

static void test_25_failed_reads_set_imu_fault_and_pause_detection(void)
{
    boot();
    sim_fall(&sim);
    sim_feed(&sim, NULL, FL_INPUTS_IMU_FAULT_AFTER_READS);
    TEST_ASSERT_EQUAL_INT(FL_MD_MONITORING, md()); /* row M8 */
    TEST_ASSERT_TRUE(fl_core_flags(&sim.core, sim.now) & FL_FLAG_IMU_FAULT);
    /* Reads succeed again (row M18) and detection resumes. */
    sim_upright(&sim, 100);
    TEST_ASSERT_FALSE(fl_core_flags(&sim.core, sim.now) & FL_FLAG_IMU_FAULT);
    sim_impact(&sim, 3000);
    TEST_ASSERT_EQUAL_INT(FL_MD_IMPACT_SEEN, md());
}

static void test_a_silent_imu_counts_as_failed_reads(void)
{
    boot();
    sim_run_for(&sim, 499); /* no IMU periods at all */
    TEST_ASSERT_FALSE(fl_core_flags(&sim.core, sim.now) & FL_FLAG_IMU_FAULT);
    sim_run_for(&sim, 2);
    TEST_ASSERT_TRUE(fl_core_flags(&sim.core, sim.now) & FL_FLAG_IMU_FAULT);
}

static void test_detector_arithmetic_is_exact(void)
{
    /* Deviation as n * sum(m^2) - sum(m)^2 against limit^2 * n^2: 50 samples alternating
     * 950 and 1050 have a deviation of exactly 50. */
    uint64_t sum = 25u * 950u + 25u * 1050u;
    uint64_t sq = 25u * 950u * 950u + 25u * 1050u * 1050u;
    TEST_ASSERT_TRUE(fl_deviation_at_least(50, sum, sq, 50));
    TEST_ASSERT_FALSE(fl_deviation_at_least(50, sum, sq, 51));
    TEST_ASSERT_FALSE(fl_deviation_at_least(50, 50u * 1000u, 50u * 1000u * 1000u, 1));
}

/* ---- Traces ---- */

typedef enum { EXPECT_ALARM, EXPECT_COUNTDOWN, EXPECT_NONE } expect_t;

static int replay_trace(const char *path, expect_t *expect)
{
    FILE *f = fopen(path, "r");
    TEST_ASSERT_NOT_NULL_MESSAGE(f, path);
    char line[160];
    TEST_ASSERT_NOT_NULL(fgets(line, sizeof(line), f));
    if (strstr(line, "# expect: alarm")) {
        *expect = EXPECT_ALARM;
    } else if (strstr(line, "# expect: countdown")) {
        *expect = EXPECT_COUNTDOWN;
    } else {
        TEST_ASSERT_NOT_NULL_MESSAGE(strstr(line, "# expect: none"), path);
        *expect = EXPECT_NONE;
    }
    int samples = 0;
    while (fgets(line, sizeof(line), f) != NULL) {
        if (strncmp(line, "fail", 4) == 0) {
            sim_feed(&sim, NULL, 1);
        } else {
            fl_imu_sample_t s;
            memset(&s, 0, sizeof(s));
            int n = sscanf(line, "%d,%d,%d,%d,%d,%d", &s.accel_mg[0], &s.accel_mg[1],
                           &s.accel_mg[2], &s.gyro_mdps[0], &s.gyro_mdps[1], &s.gyro_mdps[2]);
            TEST_ASSERT_EQUAL_INT_MESSAGE(6, n, path);
            sim_feed(&sim, &s, 1);
        }
        samples++;
    }
    fclose(f);
    return samples;
}

static void test_every_trace_ends_in_its_expected_outcome(void)
{
    const char *dir = FL_REPO_DIR "/firmware/tracker/core/test/traces";
    DIR *d = opendir(dir);
    TEST_ASSERT_NOT_NULL(d);
    int traces = 0;
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        size_t len = strlen(e->d_name);
        if (len < 5 || strcmp(&e->d_name[len - 4], ".csv") != 0) {
            continue;
        }
        char path[512];
        int n = snprintf(path, sizeof(path), "%s/%s", dir, e->d_name);
        TEST_ASSERT_TRUE_MESSAGE(n > 0 && (size_t)n < sizeof(path), e->d_name);
        boot();
        expect_t expect;
        TEST_ASSERT_TRUE(replay_trace(path, &expect) > 0);
        size_t alarms = sim_count(&sim, FL_MSG_MAN_DOWN, 0);
        if (expect == EXPECT_ALARM) {
            TEST_ASSERT_EQUAL_INT_MESSAGE(FL_MD_ALARM_ACTIVE, md(), e->d_name);
            TEST_ASSERT_TRUE_MESSAGE(alarms >= 1, e->d_name);
        } else if (expect == EXPECT_COUNTDOWN) {
            TEST_ASSERT_EQUAL_INT_MESSAGE(FL_MD_COUNTDOWN, md(), e->d_name);
        } else {
            TEST_ASSERT_EQUAL_INT_MESSAGE(FL_MD_MONITORING, md(), e->d_name);
            TEST_ASSERT_EQUAL_size_t_MESSAGE(0, alarms, e->d_name);
        }
        traces++;
    }
    closedir(d);
    TEST_ASSERT_TRUE(traces >= 3);
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_impact_alone_returns_to_monitoring, REQ, DEC);
    FL_TEST(test_impact_and_orientation_change_then_movement, REQ, DEC);
    FL_TEST(test_rotation_alone_counts_as_movement, REQ, DEC);
    FL_TEST(test_full_sequence_raises_the_alarm, REQ, DEC);
    FL_TEST(test_stillness_boundary_1499_and_1500_samples, REQ, DEC);
    FL_TEST(test_countdown_boundary_749_and_750_samples, REQ, DEC);
    FL_TEST(test_orientation_just_under_and_over_60_degrees, REQ, DEC);
    FL_TEST(test_orientation_threshold_in_integers, REQ, DEC);
    FL_TEST(test_impact_just_under_and_over_2_5_g, REQ, DEC);
    FL_TEST(test_failed_reads_never_count_as_stillness, REQ, DEC);
    FL_TEST(test_25_failed_reads_set_imu_fault_and_pause_detection, REQ, DEC);
    FL_TEST(test_a_silent_imu_counts_as_failed_reads, REQ, DEC);
    FL_TEST(test_detector_arithmetic_is_exact, REQ, DEC);
    FL_TEST(test_every_trace_ends_in_its_expected_outcome, REQ, DEC);
    return FL_END();
}
