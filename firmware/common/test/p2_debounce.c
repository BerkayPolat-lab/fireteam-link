/* P2-R06: debounce and hold detection on synthetic edge sequences (decisions 0027, 0006). */
#include "fl/constants.h"
#include "fl/debounce.h"
#include "fl_test.h"

#define REQ "P2-R06"
#define DEC "0027,0006"
#define POLL FL_INPUTS_BUTTON_POLL_MS

/* A level for each millisecond: pressed in [start, end) of up to 8 spans. */
typedef struct {
    uint32_t start[64];
    uint32_t end[64];
    int count;
} level_t;

static bool level_at(const level_t *l, uint32_t t)
{
    for (int i = 0; i < l->count; i++) {
        if (t >= l->start[i] && t < l->end[i]) {
            return true;
        }
    }
    return false;
}

static void span(level_t *l, uint32_t start, uint32_t end)
{
    l->start[l->count] = start;
    l->end[l->count] = end;
    l->count++;
}

typedef struct {
    fl_button_event_t event;
    uint32_t at;
} hit_t;

/* Polls from `t0` every POLL ms for `duration` ms; returns the number of events. */
static int run(fl_button_t *b, const level_t *l, uint32_t t0, uint32_t duration, hit_t *hits)
{
    int n = 0;
    for (uint32_t t = 0; t <= duration; t += POLL) {
        fl_button_event_t e = fl_button_step(b, level_at(l, t), t0 + t);
        if (e != FL_BUTTON_NONE) {
            hits[n].event = e;
            hits[n].at = t;
            n++;
        }
    }
    return n;
}

static int count(const hit_t *hits, int n, fl_button_event_t e)
{
    int c = 0;
    for (int i = 0; i < n; i++) {
        c += hits[i].event == e;
    }
    return c;
}

static void test_clean_short_press(void)
{
    fl_button_t b;
    fl_button_init(&b, FL_INPUTS_CANCEL_HOLD_MS);
    level_t l = {0};
    span(&l, 100, 300);
    hit_t hits[8];
    int n = run(&b, &l, 0, 1000, hits);
    TEST_ASSERT_EQUAL_INT(2, n);
    TEST_ASSERT_EQUAL_INT(FL_BUTTON_PRESS, hits[0].event);
    TEST_ASSERT_EQUAL_UINT32(100 + FL_INPUTS_BUTTON_DEBOUNCE_MS, hits[0].at);
    TEST_ASSERT_EQUAL_INT(FL_BUTTON_SHORT, hits[1].event);
    TEST_ASSERT_EQUAL_UINT32(300 + FL_INPUTS_BUTTON_DEBOUNCE_MS, hits[1].at);
    TEST_ASSERT_FALSE(fl_button_busy(&b));
}

static void test_bounce_on_press_and_release_gives_one_press(void)
{
    fl_button_t b;
    fl_button_init(&b, FL_INPUTS_CANCEL_HOLD_MS);
    level_t l = {0};
    /* Contact bounce sampled at the poll instants: on, off, on at the press, and on, off, on at
     * the release, each phase one poll long. */
    span(&l, 100, 110);
    span(&l, 120, 400);
    span(&l, 410, 420);
    hit_t hits[8];
    int n = run(&b, &l, 0, 1000, hits);
    TEST_ASSERT_EQUAL_INT(1, count(hits, n, FL_BUTTON_PRESS));
    TEST_ASSERT_EQUAL_INT(1, count(hits, n, FL_BUTTON_SHORT));
    TEST_ASSERT_EQUAL_INT(2, n);
}

static void test_glitch_shorter_than_debounce_is_ignored(void)
{
    fl_button_t b;
    fl_button_init(&b, FL_INPUTS_CANCEL_HOLD_MS);
    level_t l = {0};
    span(&l, 100, 110); /* seen on one poll only */
    hit_t hits[8];
    TEST_ASSERT_EQUAL_INT(0, run(&b, &l, 0, 500, hits));
}

static void test_sos_hold_reported_while_still_pressed(void)
{
    fl_button_t b;
    fl_button_init(&b, FL_INPUTS_SOS_HOLD_MS);
    level_t l = {0};
    span(&l, 105, 4000); /* the press starts between polls */
    hit_t hits[8];
    int n = run(&b, &l, 0, 5000, hits);
    TEST_ASSERT_EQUAL_INT(3, n);
    TEST_ASSERT_EQUAL_INT(FL_BUTTON_PRESS, hits[0].event);
    TEST_ASSERT_EQUAL_INT(FL_BUTTON_HOLD, hits[1].event);
    TEST_ASSERT_EQUAL_INT(FL_BUTTON_RELEASE, hits[2].event);
    /* Reported before release, no later than one poll period after the 1,500 ms threshold. */
    TEST_ASSERT_TRUE(hits[1].at < 4000);
    TEST_ASSERT_TRUE(hits[1].at >= 105 + FL_INPUTS_SOS_HOLD_MS);
    TEST_ASSERT_TRUE(hits[1].at <= 105 + FL_INPUTS_SOS_HOLD_MS + POLL);
}

static void test_sos_short_press_gives_no_hold(void)
{
    fl_button_t b;
    fl_button_init(&b, FL_INPUTS_SOS_HOLD_MS);
    level_t l = {0};
    span(&l, 100, 100 + FL_INPUTS_SOS_HOLD_MS - 30);
    hit_t hits[8];
    int n = run(&b, &l, 0, 3000, hits);
    TEST_ASSERT_EQUAL_INT(0, count(hits, n, FL_BUTTON_HOLD));
    TEST_ASSERT_EQUAL_INT(1, count(hits, n, FL_BUTTON_SHORT));
}

static void test_user_button_three_second_hold(void)
{
    fl_button_t b;
    fl_button_init(&b, FL_INPUTS_CANCEL_HOLD_MS);
    level_t l = {0};
    span(&l, 0, 3500);
    hit_t hits[8];
    int n = run(&b, &l, 0, 4000, hits);
    TEST_ASSERT_EQUAL_INT(1, count(hits, n, FL_BUTTON_HOLD));
    TEST_ASSERT_EQUAL_INT(0, count(hits, n, FL_BUTTON_SHORT));
    TEST_ASSERT_EQUAL_INT(1, count(hits, n, FL_BUTTON_RELEASE));
}

static void test_both_buttons_together(void)
{
    fl_button_t sos;
    fl_button_t user;
    fl_button_init(&sos, FL_INPUTS_SOS_HOLD_MS);
    fl_button_init(&user, FL_INPUTS_CANCEL_HOLD_MS);
    level_t l = {0};
    span(&l, 50, 3600);
    int sos_holds = 0;
    int user_holds = 0;
    for (uint32_t t = 0; t <= 4000; t += POLL) {
        sos_holds += fl_button_step(&sos, level_at(&l, t), t) == FL_BUTTON_HOLD;
        user_holds += fl_button_step(&user, level_at(&l, t), t) == FL_BUTTON_HOLD;
    }
    TEST_ASSERT_EQUAL_INT(1, sos_holds);
    TEST_ASSERT_EQUAL_INT(1, user_holds);
}

static void test_twenty_presses_give_twenty_events(void)
{
    fl_button_t b;
    fl_button_init(&b, FL_INPUTS_CANCEL_HOLD_MS);
    level_t l = {0};
    for (uint32_t i = 0; i < 20; i++) {
        span(&l, 100 + i * 300, 100 + i * 300 + 120);
    }
    hit_t hits[64];
    int n = run(&b, &l, 0, 7000, hits);
    TEST_ASSERT_EQUAL_INT(20, count(hits, n, FL_BUTTON_PRESS));
    TEST_ASSERT_EQUAL_INT(20, count(hits, n, FL_BUTTON_SHORT));
}

static void test_clock_wraparound(void)
{
    fl_button_t b;
    fl_button_init(&b, FL_INPUTS_SOS_HOLD_MS);
    level_t l = {0};
    span(&l, 0, 2000);
    hit_t hits[8];
    int n = run(&b, &l, UINT32_MAX - 500, 2500, hits);
    TEST_ASSERT_EQUAL_INT(1, count(hits, n, FL_BUTTON_HOLD));
    TEST_ASSERT_EQUAL_UINT32(FL_INPUTS_SOS_HOLD_MS, hits[1].at);
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_clean_short_press, REQ, DEC);
    FL_TEST(test_bounce_on_press_and_release_gives_one_press, REQ, DEC);
    FL_TEST(test_glitch_shorter_than_debounce_is_ignored, REQ, DEC);
    FL_TEST(test_sos_hold_reported_while_still_pressed, REQ, DEC);
    FL_TEST(test_sos_short_press_gives_no_hold, REQ, DEC);
    FL_TEST(test_user_button_three_second_hold, REQ, DEC);
    FL_TEST(test_both_buttons_together, REQ, DEC);
    FL_TEST(test_twenty_presses_give_twenty_events, REQ, DEC);
    FL_TEST(test_clock_wraparound, REQ, DEC);
    return FL_END();
}
