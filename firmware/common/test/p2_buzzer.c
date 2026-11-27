/* P2-R06: every buzzer pattern exists and has a distinct rhythm (decisions 0027, 0006). */
#include <string.h>

#include "fl/buzzer_patterns.h"
#include "fl_test.h"

#define REQ "P2-R06"
#define DEC "0027,0006"

static uint32_t on_time(const fl_buzz_def_t *d)
{
    uint32_t total = 0;
    for (unsigned i = 0; i < d->step_count; i++) {
        total += d->steps[i].freq_hz ? d->steps[i].duration_ms : 0u;
    }
    return total;
}

static void test_every_pattern_is_playable(void)
{
    for (unsigned p = 0; p < FL_BUZZ_COUNT; p++) {
        const fl_buzz_def_t *d = fl_buzz_pattern((fl_buzz_pattern_t)p);
        TEST_ASSERT_NOT_NULL(d);
        TEST_ASSERT_TRUE(d->step_count > 0);
        TEST_ASSERT_TRUE(d->steps[0].freq_hz != 0); /* starts audibly, no dead lead-in */
        for (unsigned i = 0; i < d->step_count; i++) {
            uint16_t f = d->steps[i].freq_hz;
            TEST_ASSERT_TRUE(f == 0 || (f >= 1000 && f <= 4000));
            TEST_ASSERT_TRUE(d->steps[i].duration_ms >= 50);
        }
    }
    TEST_ASSERT_NULL(fl_buzz_pattern(FL_BUZZ_COUNT));
}

static void test_patterns_have_distinct_rhythms(void)
{
    for (unsigned a = 0; a < FL_BUZZ_COUNT; a++) {
        for (unsigned b = a + 1; b < FL_BUZZ_COUNT; b++) {
            const fl_buzz_def_t *x = fl_buzz_pattern((fl_buzz_pattern_t)a);
            const fl_buzz_def_t *y = fl_buzz_pattern((fl_buzz_pattern_t)b);
            bool same = x->step_count == y->step_count;
            for (unsigned i = 0; same && i < x->step_count; i++) {
                same = (x->steps[i].freq_hz != 0) == (y->steps[i].freq_hz != 0) &&
                       x->steps[i].duration_ms == y->steps[i].duration_ms;
            }
            TEST_ASSERT_FALSE_MESSAGE(same, x->name);
        }
    }
}

static void test_sos_is_one_long_tone_and_only_the_countdown_repeats(void)
{
    const fl_buzz_def_t *sos = fl_buzz_pattern(FL_BUZZ_SOS_CONFIRM);
    TEST_ASSERT_EQUAL_UINT8(1, sos->step_count);
    TEST_ASSERT_TRUE(on_time(sos) >= 800);
    for (unsigned p = 0; p < FL_BUZZ_COUNT; p++) {
        const fl_buzz_def_t *d = fl_buzz_pattern((fl_buzz_pattern_t)p);
        TEST_ASSERT_EQUAL(p == FL_BUZZ_COUNTDOWN, d->repeat);
    }
}

static void test_names_round_trip(void)
{
    for (unsigned p = 0; p < FL_BUZZ_COUNT; p++) {
        TEST_ASSERT_EQUAL_INT(p, fl_buzz_by_name(fl_buzz_pattern((fl_buzz_pattern_t)p)->name));
    }
    TEST_ASSERT_EQUAL_INT(FL_BUZZ_COUNT, fl_buzz_by_name("siren"));
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_every_pattern_is_playable, REQ, DEC);
    FL_TEST(test_patterns_have_distinct_rhythms, REQ, DEC);
    FL_TEST(test_sos_is_one_long_tone_and_only_the_countdown_repeats, REQ, DEC);
    FL_TEST(test_names_round_trip, REQ, DEC);
    return FL_END();
}
