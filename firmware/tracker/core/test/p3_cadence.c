/*
 * P3-R03: report cadence follows motion mode, 10 s moving and 60 s still, with jitter of plus or
 * minus 10%, and a state-change report within 0 to 500 ms (spec sections 8 and 9.4; decisions
 * 0004, 0005, 0036).
 */
#include <string.h>

#include "fakes.h"
#include "fl/rand.h"
#include "fl_test.h"

#define REQ "P3-R03"
#define DEC "0005,0036"

static sim_t sim;

#define MOVING_LO (FL_TIMING_STATUS_MOVING_MS * 90u / 100u)
#define MOVING_HI (FL_TIMING_STATUS_MOVING_MS * 110u / 100u)
#define STILL_LO (FL_TIMING_STATUS_STILL_MS * 90u / 100u)
#define STILL_HI (FL_TIMING_STATUS_STILL_MS * 110u / 100u)

static void boot(void)
{
    fl_core_config_t cfg = fake_config(2, true);
    sim_init(&sim, &cfg);
}

static void gnss(uint16_t speed_cms)
{
    fl_core_fix_t fix = {.valid = true, .fix_time = 1794787200u + (uint32_t)(sim.now / 1000u),
                         .lat_e7 = 405000000, .lon_e7 = -740000000, .speed_cms = speed_cms,
                         .hdop_x10 = 9, .sats = 9};
    fl_core_fix(&sim.core, sim.now, &fix);
}

/* Runs `seconds` with a GNSS reading every second at this speed. */
static void run_with_speed(uint16_t speed_cms, int seconds)
{
    for (int i = 0; i < seconds; i++) {
        gnss(speed_cms);
        sim_run_for(&sim, 1000);
    }
}

/* Intervals between consecutive STATUS reports sent at or after `from_ms`. */
static size_t intervals(uint64_t from_ms, uint64_t *out, size_t cap)
{
    size_t n = 0;
    uint64_t prev = 0;
    bool have_prev = false;
    for (size_t i = 0; i < sim.sent_count && n < cap; i++) {
        if (sim.sent[i].tx.type != FL_MSG_STATUS || sim.sent[i].at_ms < from_ms) {
            continue;
        }
        if (have_prev) {
            out[n++] = sim.sent[i].at_ms - prev;
        }
        prev = sim.sent[i].at_ms;
        have_prev = true;
    }
    return n;
}

static bool moving_flag_of_last_status(void)
{
    long i = -1;
    for (size_t k = 0; k < sim.sent_count; k++) {
        if (sim.sent[k].tx.type == FL_MSG_STATUS) {
            i = (long)k;
        }
    }
    TEST_ASSERT_TRUE(i >= 0);
    fl_body_t b = sim_body(&sim, (size_t)i, NULL);
    return (b.u.status.flags & FL_FLAG_MOVING) != 0;
}

static void test_still_interval_is_60_s_with_10_percent_jitter(void)
{
    boot();
    sim_run_for(&sim, 2u * 60u * 60u * 1000u);
    uint64_t iv[256];
    size_t n = intervals(1000, iv, 256);
    TEST_ASSERT_TRUE(n >= 100);
    uint64_t lo = UINT64_MAX, hi = 0;
    for (size_t i = 0; i < n; i++) {
        TEST_ASSERT_TRUE(iv[i] >= STILL_LO && iv[i] <= STILL_HI);
        lo = iv[i] < lo ? iv[i] : lo;
        hi = iv[i] > hi ? iv[i] : hi;
    }
    /* The jitter is random, not constant: draws spread over most of the 12 s range. */
    TEST_ASSERT_TRUE(hi - lo > 8000u);
    TEST_ASSERT_FALSE(moving_flag_of_last_status());
}

static void test_moving_interval_is_10_s_with_10_percent_jitter(void)
{
    boot();
    run_with_speed(140, 30 * 60);
    uint64_t iv[256];
    size_t n = intervals(5000, iv, 256);
    TEST_ASSERT_TRUE(n >= 150);
    uint64_t lo = UINT64_MAX, hi = 0, sum = 0;
    for (size_t i = 0; i < n; i++) {
        TEST_ASSERT_TRUE(iv[i] >= MOVING_LO && iv[i] <= MOVING_HI);
        lo = iv[i] < lo ? iv[i] : lo;
        hi = iv[i] > hi ? iv[i] : hi;
        sum += iv[i];
    }
    TEST_ASSERT_TRUE(hi - lo > 1500u);
    uint64_t mean = sum / n; /* uniform jitter centres on the interval */
    TEST_ASSERT_TRUE(mean > 9700u && mean < 10300u);
    TEST_ASSERT_TRUE(moving_flag_of_last_status());
}

static void test_jitter_maps_random_words_onto_the_whole_range(void)
{
    /* The scheduler draws from the spec section 1 mapping: word 0 gives the low end and
     * 0xFFFFFFFF the high end. */
    TEST_ASSERT_EQUAL_UINT32(STILL_LO, fl_rand_range(0, STILL_LO, STILL_HI));
    TEST_ASSERT_EQUAL_UINT32(STILL_HI, fl_rand_range(UINT32_MAX, STILL_LO, STILL_HI));
    boot();
    sim_run_for(&sim, 1000); /* first report sent */
    size_t first = sim.sent_count;
    uint32_t words[] = {0u, UINT32_MAX, 0u};
    fake_random_script(&sim.world, words, 3);
    sim_run_for(&sim, 3u * STILL_HI);
    uint64_t iv[8];
    size_t n = intervals(sim.sent[first - 1].at_ms, iv, 8);
    TEST_ASSERT_TRUE(n >= 2);
    /* The first interval was drawn at boot; the scripted draws give the next ones. */
    TEST_ASSERT_EQUAL_UINT64(STILL_LO, iv[1]);
    TEST_ASSERT_EQUAL_UINT64(STILL_HI, iv[2]);
}

static void test_still_to_moving_reports_within_500_ms(void)
{
    boot();
    run_with_speed(0, 3 * 60);
    for (int round = 0; round < 20; round++) {
        size_t before = sim.sent_count;
        uint64_t change_at = sim.now;
        gnss(200); /* above 0.7 m/s */
        sim_run_for(&sim, 600);
        TEST_ASSERT_EQUAL_size_t(1, sim_count(&sim, FL_MSG_STATUS, before));
        uint64_t delay = sim.sent[before].at_ms - change_at;
        TEST_ASSERT_TRUE(delay <= FL_TIMING_MODE_CHANGE_JITTER_MAX_MS);
        fl_body_t b = sim_body(&sim, before, NULL);
        TEST_ASSERT_TRUE(b.u.status.flags & FL_FLAG_MOVING);
        /* Moving for a while, then still again for longer than the 20 s hold. */
        run_with_speed(200, 25);
        run_with_speed(0, 90);
        TEST_ASSERT_FALSE(moving_flag_of_last_status());
    }
}

static void test_moving_to_still_needs_20_s_without_motion(void)
{
    boot();
    run_with_speed(200, 60);
    TEST_ASSERT_TRUE(sim.core.moving);
    run_with_speed(0, 19);
    TEST_ASSERT_TRUE(sim.core.moving); /* 19 s after the last motion */
    run_with_speed(0, 2);
    TEST_ASSERT_FALSE(sim.core.moving);
    /* After the switch the reports space out to the still interval. */
    uint64_t switch_at = sim.now;
    run_with_speed(0, 5 * 60);
    uint64_t iv[16];
    size_t n = intervals(switch_at + 15000u, iv, 16);
    TEST_ASSERT_TRUE(n >= 3);
    for (size_t i = 0; i < n; i++) {
        TEST_ASSERT_TRUE(iv[i] >= STILL_LO && iv[i] <= STILL_HI);
    }
}

static void test_acceleration_alone_switches_to_moving(void)
{
    boot();
    sim_run_for(&sim, 10000);
    TEST_ASSERT_FALSE(sim.core.moving);
    /* Magnitude alternating 900 and 1100 mg: deviation 100 mg, above 80 mg over 5 s. */
    sim.imu_alternate = true;
    sim.imu_sample = fake_sample(0, 0, 900);
    sim.imu_alt = fake_sample(0, 0, 1100);
    size_t before = sim.sent_count;
    sim_run_for(&sim, 5500);
    TEST_ASSERT_TRUE(sim.core.moving);
    TEST_ASSERT_TRUE(sim_count(&sim, FL_MSG_STATUS, before) >= 1);
    /* Deviation of 70 mg (930 and 1070) is below the 80 mg limit: still after the hold. */
    sim.imu_sample = fake_sample(0, 0, 930);
    sim.imu_alt = fake_sample(0, 0, 1070);
    sim_run_for(&sim, 26000);
    TEST_ASSERT_FALSE(sim.core.moving);
}

static void test_busy_channel_skips_without_shifting_the_schedule(void)
{
    boot();
    run_with_speed(140, 60);
    size_t before = sim.sent_count;
    sim.radio_result = FL_TX_DONE_BUSY;
    run_with_speed(140, 60);
    sim.radio_result = FL_TX_DONE_OK;
    run_with_speed(140, 60);
    /* Skipped reports are not sent again early: every interval stays inside the bounds. */
    uint64_t iv[64];
    size_t n = intervals(sim.sent[before].at_ms, iv, 64);
    TEST_ASSERT_TRUE(n >= 10); /* 120 s at about 10 s */
    for (size_t i = 0; i < n; i++) {
        TEST_ASSERT_TRUE(iv[i] >= MOVING_LO && iv[i] <= MOVING_HI);
    }
    TEST_ASSERT_GREATER_OR_EQUAL_UINT32(5, sim.core.stats.tx_busy);
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_still_interval_is_60_s_with_10_percent_jitter, REQ, DEC);
    FL_TEST(test_moving_interval_is_10_s_with_10_percent_jitter, REQ, DEC);
    FL_TEST(test_jitter_maps_random_words_onto_the_whole_range, REQ, DEC);
    FL_TEST(test_still_to_moving_reports_within_500_ms, REQ, DEC);
    FL_TEST(test_moving_to_still_needs_20_s_without_motion, REQ, "0006,0036");
    FL_TEST(test_acceleration_alone_switches_to_moving, REQ, "0006,0038");
    FL_TEST(test_busy_channel_skips_without_shifting_the_schedule, REQ, "0004,0005,0036");
    return FL_END();
}
