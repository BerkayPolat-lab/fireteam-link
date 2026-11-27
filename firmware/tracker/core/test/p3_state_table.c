/*
 * P3-R06: the SOS and man-down state machines follow every row of spec section 9.3 (S1 to S6 and
 * M1 to M18), and every transition is logged with its row ID (decisions 0006, 0011, 0039).
 */
#include <stdio.h>
#include <string.h>

#include "fakes.h"
#include "fl_test.h"

#define REQ "P3-R06"
#define DEC "0006,0039"

static sim_t sim;

/* Row IDs seen in the logs of every case so far, checked by the last case. */
static const char *const ROWS[] = {"S1",  "S2",  "S3",  "S4",  "S5",  "S6",  "M1",  "M2",
                                   "M3",  "M4",  "M5",  "M6",  "M7",  "M8",  "M9",  "M10",
                                   "M11", "M12", "M13", "M14", "M15", "M16", "M17", "M18"};
#define ROW_COUNT (sizeof(ROWS) / sizeof(ROWS[0]))
static bool row_seen[ROW_COUNT];

static void collect_rows(void)
{
    for (size_t i = 0; i < sim.world.line_count; i++) {
        const char *p = strstr(sim.world.lines[i], ",state,");
        if (p == NULL) {
            continue;
        }
        p += strlen(",state,");
        for (size_t r = 0; r < ROW_COUNT; r++) {
            size_t n = strlen(ROWS[r]);
            if (strncmp(p, ROWS[r], n) == 0 && p[n] == ',') {
                row_seen[r] = true;
            }
        }
    }
}

static void boot(void)
{
    collect_rows(); /* from the previous case */
    fl_core_config_t cfg = fake_config(2, false);
    sim_init(&sim, &cfg);
    sim.imu_feed = false;
    sim_upright(&sim, 300);
}

static void expect_row(const char *row_and_states)
{
    TEST_ASSERT_NOT_NULL_MESSAGE(fake_log_last(&sim.world, "state", row_and_states),
                                 row_and_states);
}

static void to_countdown(void)
{
    sim_fall(&sim);
    sim_lying(&sim, FL_MD_STILLNESS_SAMPLES);
    TEST_ASSERT_EQUAL_INT(FL_MD_COUNTDOWN, sim.core.md);
}

static void to_alarm(void)
{
    to_countdown();
    sim_lying(&sim, FL_MD_COUNTDOWN_SAMPLES);
    TEST_ASSERT_EQUAL_INT(FL_MD_ALARM_ACTIVE, sim.core.md);
}

static uint32_t downlink_counter = 1000;

static void ack(uint16_t event_id, uint8_t event_type)
{
    fl_body_t b = {.type = FL_MSG_EVENT_ACK};
    b.u.event_ack.event_id = event_id;
    b.u.event_ack.event_type = event_type;
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fake_downlink(2, ++downlink_counter, &b, p);
    sim_rx(&sim, p, len);
}

/* Flags of the last STATUS sent at or after index `from`, with a check that one was sent. */
static uint8_t last_status_flags(size_t from)
{
    long found = -1;
    for (size_t i = from; i < sim.sent_count; i++) {
        if (sim.sent[i].tx.type == FL_MSG_STATUS) {
            found = (long)i;
        }
    }
    TEST_ASSERT_TRUE_MESSAGE(found >= 0, "no STATUS sent");
    return sim_body(&sim, (size_t)found, NULL).u.status.flags;
}

/* IMU periods covering the 0 to 500 ms state-change report delay. */
#define REPORT_SAMPLES (FL_TIMING_MODE_CHANGE_JITTER_MAX_MS / FL_INPUTS_IMU_PERIOD_MS + 1u)

/* Lets the state-change STATUS (0 to 500 ms) go out. */
static void settle(void)
{
    sim_upright(&sim, 0);
    sim_run_for(&sim, FL_TIMING_MODE_CHANGE_JITTER_MAX_MS + 1u);
}

/* ---- SOS ---- */

static void test_sos_rows_s1_to_s6(void)
{
    boot();
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_SHORT);
    expect_row("S2,sos,SOS_IDLE,SOS_IDLE");
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    expect_row("S1,sos,SOS_IDLE,SOS_ACTIVE");
    sim_run_for(&sim, 3000);
    expect_row("S3,sos,SOS_ACTIVE,SOS_ACTIVE");
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    expect_row("S5,sos,SOS_ACTIVE,SOS_ACTIVE");
    ack(sim.core.sos_event.event_id, FL_MSG_SOS);
    expect_row("S4,sos,SOS_ACTIVE,SOS_ACTIVE");
    size_t before = sim.sent_count;
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    expect_row("S6,sos,SOS_ACTIVE,SOS_IDLE");
    settle();
    TEST_ASSERT_FALSE(last_status_flags(before) & FL_FLAG_SOS_ACTIVE);
}

static void test_user_hold_without_an_alarm_changes_nothing(void)
{
    boot();
    size_t lines = fake_log_count(&sim.world, "state", NULL);
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    TEST_ASSERT_EQUAL_INT(FL_SOS_IDLE, sim.core.sos);
    TEST_ASSERT_EQUAL_INT(FL_MD_MONITORING, sim.core.md);
    TEST_ASSERT_EQUAL_size_t(lines, fake_log_count(&sim.world, "state", NULL));
}

/* ---- Man-down ---- */

static void test_full_alarm_path_m1_m3_m7_m11_m12_m13(void)
{
    boot();
    sim_fall(&sim);
    expect_row("M1,man_down,MONITORING,IMPACT_SEEN");
    expect_row("M3,man_down,IMPACT_SEEN,STILLNESS_CHECK");
    size_t before = sim.sent_count;
    sim_lying(&sim, FL_MD_STILLNESS_SAMPLES);
    expect_row("M7,man_down,STILLNESS_CHECK,COUNTDOWN");
    sim_lying(&sim, REPORT_SAMPLES); /* the state-change STATUS goes out within 500 ms */
    TEST_ASSERT_TRUE(last_status_flags(before) & FL_FLAG_MAN_DOWN_COUNTDOWN);
    before = sim.sent_count;
    sim_lying(&sim, FL_MD_COUNTDOWN_SAMPLES - REPORT_SAMPLES);
    expect_row("M11,man_down,COUNTDOWN,ALARM_ACTIVE");
    sim_lying(&sim, REPORT_SAMPLES);
    uint8_t f = last_status_flags(before);
    TEST_ASSERT_TRUE(f & FL_FLAG_MAN_DOWN_ACTIVE);
    TEST_ASSERT_FALSE(f & FL_FLAG_MAN_DOWN_COUNTDOWN);
    long md = sim_find(&sim, FL_MSG_MAN_DOWN, 0);
    TEST_ASSERT_TRUE(md >= 0);
    TEST_ASSERT_EQUAL_UINT8(1, sim_body(&sim, (size_t)md, NULL).u.urgent.attempt);
    sim_lying(&sim, 150 - REPORT_SAMPLES); /* 3 s: past the first 2 s (+25%) wait */
    expect_row("M12,man_down,ALARM_ACTIVE,ALARM_ACTIVE");
    TEST_ASSERT_EQUAL_size_t(2, sim_count(&sim, FL_MSG_MAN_DOWN, 0));
    ack(sim.core.md_event.event_id, FL_MSG_MAN_DOWN);
    expect_row("M13,man_down,ALARM_ACTIVE,ALARM_ACTIVE");
    sim_lying(&sim, 3000); /* a minute: no more attempts, the alarm stays latched */
    TEST_ASSERT_EQUAL_size_t(2, sim_count(&sim, FL_MSG_MAN_DOWN, 0));
    TEST_ASSERT_EQUAL_INT(FL_MD_ALARM_ACTIVE, sim.core.md);
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_ALARM, sim.world.screen.kind);
}

static void test_impact_without_orientation_change_m4(void)
{
    boot();
    sim_impact(&sim, 3000);
    expect_row("M1,man_down,MONITORING,IMPACT_SEEN");
    sim_upright(&sim, FL_MD_ORIENTATION_SAMPLES);
    expect_row("M4,man_down,IMPACT_SEEN,MONITORING");
}

static void test_movement_during_the_stillness_check_m6(void)
{
    boot();
    sim_fall(&sim);
    fl_imu_sample_t turning = fake_sample(1000, 0, 0);
    turning.gyro_mdps[1] = -12000; /* rolling over at 12 degrees per second */
    sim_feed(&sim, &turning, 1);
    expect_row("M6,man_down,STILLNESS_CHECK,MONITORING");
}

static void test_movement_never_clears_an_alarm_m14(void)
{
    boot();
    to_alarm();
    fl_imu_sample_t a = fake_sample(0, 0, 800), b = fake_sample(0, 0, 1300);
    for (int i = 0; i < 500; i++) { /* 20 s of being carried */
        sim_feed(&sim, &a, 1);
        sim_feed(&sim, &b, 1);
    }
    TEST_ASSERT_EQUAL_INT(FL_MD_ALARM_ACTIVE, sim.core.md);
    TEST_ASSERT_EQUAL_size_t(1, fake_log_count(&sim.world, "state", "M14,")); /* logged once */
    TEST_ASSERT_TRUE(fl_core_flags(&sim.core, sim.now) & FL_FLAG_MAN_DOWN_ACTIVE);
}

static void test_hold_clears_the_alarm_and_cool_down_ignores_impacts_m15_m16_m17(void)
{
    boot();
    to_alarm();
    size_t before = sim.sent_count;
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    expect_row("M15,man_down,ALARM_ACTIVE,COOL_DOWN");
    settle();
    TEST_ASSERT_FALSE(last_status_flags(before) & FL_FLAG_MAN_DOWN_ACTIVE);
    before = sim.sent_count;
    /* Getting up hard, then lying down: cool-down never re-triggers. */
    sim_impact(&sim, 4000);
    expect_row("M16,man_down,COOL_DOWN,COOL_DOWN");
    sim_lying(&sim, FL_MD_COOL_DOWN_SAMPLES - 120u); /* the cool-down runs from the hold */
    TEST_ASSERT_EQUAL_INT(FL_MD_COOL_DOWN, sim.core.md);
    sim_lying(&sim, 120);
    expect_row("M17,man_down,COOL_DOWN,MONITORING");
    TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_MAN_DOWN, before)); /* retries stopped */
}

static void test_rearm_after_cool_down_is_a_new_event(void)
{
    boot();
    to_alarm();
    uint16_t first = sim.core.md_event.event_id;
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    sim_upright(&sim, FL_MD_COOL_DOWN_SAMPLES + 300u);
    TEST_ASSERT_EQUAL_INT(FL_MD_MONITORING, sim.core.md);
    to_alarm();
    TEST_ASSERT_EQUAL_UINT16(first + 1u, sim.core.md_event.event_id);
    long last = sim_find(&sim, FL_MSG_MAN_DOWN, sim_count(&sim, FL_MSG_MAN_DOWN, 0) - 1u);
    fl_body_t b = sim_body(&sim, (size_t)last, NULL);
    TEST_ASSERT_EQUAL_UINT16(first + 1u, b.u.urgent.event_id);
    TEST_ASSERT_EQUAL_UINT8(1, b.u.urgent.attempt);
}

static void test_hold_clears_man_down_and_sos_together(void)
{
    boot();
    to_alarm();
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    TEST_ASSERT_EQUAL_INT(FL_SOS_ACTIVE, sim.core.sos);
    size_t before = sim.sent_count;
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    expect_row("M15,man_down");
    expect_row("S6,sos");
    settle();
    uint8_t f = last_status_flags(before);
    TEST_ASSERT_FALSE(f & (FL_FLAG_MAN_DOWN_ACTIVE | FL_FLAG_SOS_ACTIVE));
    sim_lying(&sim, 3000);
    TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_SOS, before + 1u));
    TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_MAN_DOWN, before));
}

static void test_cancel_on_the_first_and_last_countdown_sample_m9(void)
{
    for (int last = 0; last <= 1; last++) {
        boot();
        to_countdown();
        if (last) {
            sim_lying(&sim, FL_MD_COUNTDOWN_SAMPLES - 1u);
        }
        size_t before = sim.sent_count;
        sim_button(&sim, FL_INPUT_USER, FL_BUTTON_SHORT);
        expect_row("M9,man_down,COUNTDOWN,MONITORING");
        TEST_ASSERT_EQUAL_INT(FL_BUZZ_COUNT, sim.world.last_pattern); /* tone stopped */
        settle();
        TEST_ASSERT_FALSE(last_status_flags(before) & FL_FLAG_MAN_DOWN_COUNTDOWN);
        sim_lying(&sim, FL_MD_COUNTDOWN_SAMPLES * 2u);
        TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_MAN_DOWN, 0));
    }
}

static void test_sos_during_countdown_m10(void)
{
    boot();
    to_countdown();
    size_t before = sim.sent_count;
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    expect_row("M10,man_down,COUNTDOWN,MONITORING");
    expect_row("S1,sos,SOS_IDLE,SOS_ACTIVE");
    TEST_ASSERT_EQUAL_UINT8(FL_MSG_SOS, sim.sent[before].tx.type);
    sim_lying(&sim, FL_MD_COUNTDOWN_SAMPLES * 2u);
    TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_MAN_DOWN, 0));
}

static void test_imu_fault_rows_m2_m5_m8_m18(void)
{
    boot();
    sim_feed(&sim, NULL, FL_INPUTS_IMU_FAULT_AFTER_READS);
    expect_row("M2,man_down,MONITORING,MONITORING");
    TEST_ASSERT_TRUE(fl_core_flags(&sim.core, sim.now) & FL_FLAG_IMU_FAULT);
    /* The first good read clears the fault and detection resumes with it. */
    sim_upright(&sim, 1);
    expect_row("M18,man_down,MONITORING,MONITORING");
    TEST_ASSERT_FALSE(fl_core_flags(&sim.core, sim.now) & FL_FLAG_IMU_FAULT);

    boot();
    sim_impact(&sim, 3000);
    sim_feed(&sim, NULL, FL_INPUTS_IMU_FAULT_AFTER_READS);
    expect_row("M5,man_down,IMPACT_SEEN,MONITORING");

    boot();
    sim_fall(&sim);
    sim_feed(&sim, NULL, FL_INPUTS_IMU_FAULT_AFTER_READS);
    expect_row("M8,man_down,STILLNESS_CHECK,MONITORING");
}

static void test_countdown_and_alarm_continue_through_an_imu_fault(void)
{
    boot();
    to_countdown();
    sim_feed(&sim, NULL, FL_MD_COUNTDOWN_SAMPLES);
    TEST_ASSERT_EQUAL_INT(FL_MD_ALARM_ACTIVE, sim.core.md);
    TEST_ASSERT_TRUE(fl_core_flags(&sim.core, sim.now) & FL_FLAG_IMU_FAULT);
    sim_feed(&sim, NULL, 200);
    TEST_ASSERT_EQUAL_INT(FL_MD_ALARM_ACTIVE, sim.core.md);
}

static void test_countdown_ends_by_the_clock_if_samples_stop(void)
{
    boot();
    to_countdown();
    uint64_t started = sim.now;
    sim_run_for(&sim, 15000); /* no IMU periods at all */
    TEST_ASSERT_EQUAL_INT(FL_MD_COUNTDOWN, sim.core.md);
    sim_run_for(&sim, 1000);
    TEST_ASSERT_EQUAL_INT(FL_MD_ALARM_ACTIVE, sim.core.md);
    TEST_ASSERT_TRUE(sim.now - started <= 16000u);
    TEST_ASSERT_EQUAL_size_t(1, sim_count(&sim, FL_MSG_MAN_DOWN, 0));
}

static void test_every_row_id_appears_in_the_log(void)
{
    collect_rows();
    for (size_t r = 0; r < ROW_COUNT; r++) {
        TEST_ASSERT_TRUE_MESSAGE(row_seen[r], ROWS[r]);
    }
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_sos_rows_s1_to_s6, REQ, "0011,0039");
    FL_TEST(test_user_hold_without_an_alarm_changes_nothing, REQ, DEC);
    FL_TEST(test_full_alarm_path_m1_m3_m7_m11_m12_m13, REQ, "0006,0011,0039");
    FL_TEST(test_impact_without_orientation_change_m4, REQ, DEC);
    FL_TEST(test_movement_during_the_stillness_check_m6, REQ, DEC);
    FL_TEST(test_movement_never_clears_an_alarm_m14, REQ, DEC);
    FL_TEST(test_hold_clears_the_alarm_and_cool_down_ignores_impacts_m15_m16_m17, REQ, DEC);
    FL_TEST(test_rearm_after_cool_down_is_a_new_event, REQ, "0006,0011,0039");
    FL_TEST(test_hold_clears_man_down_and_sos_together, REQ, DEC);
    FL_TEST(test_cancel_on_the_first_and_last_countdown_sample_m9, REQ, DEC);
    FL_TEST(test_sos_during_countdown_m10, REQ, DEC);
    FL_TEST(test_imu_fault_rows_m2_m5_m8_m18, REQ, "0006,0038,0039");
    FL_TEST(test_countdown_and_alarm_continue_through_an_imu_fault, REQ, DEC);
    FL_TEST(test_countdown_ends_by_the_clock_if_samples_stop, REQ, "0038,0039");
    FL_TEST(test_every_row_id_appears_in_the_log, REQ, "0039,0041");
    return FL_END();
}
