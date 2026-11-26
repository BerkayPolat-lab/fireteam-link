#include "fl/buzzer_patterns.h"

#include <stddef.h>
#include <string.h>

/* Typical passive piezo transducers resonate near 2.7 kHz, so the loud tones sit there. */
static const fl_buzz_step_t SOS_CONFIRM[] = {{2700, 1000}};
static const fl_buzz_step_t MESSAGE[] = {{2700, 80}, {0, 80}, {2700, 80}};
static const fl_buzz_step_t COUNTDOWN[] = {
    {2000, 150}, {0, 100}, {2400, 150}, {0, 100}, {2800, 150}, {0, 350},
};
static const fl_buzz_step_t ERROR[] = {
    {1200, 200}, {0, 100}, {1200, 200}, {0, 100}, {1200, 200},
};

#define DEF(name, steps, repeat) {name, steps, (uint8_t)(sizeof(steps) / sizeof(steps[0])), repeat}

static const fl_buzz_def_t PATTERNS[FL_BUZZ_COUNT] = {
    [FL_BUZZ_SOS_CONFIRM] = DEF("sos", SOS_CONFIRM, false),
    [FL_BUZZ_MESSAGE] = DEF("message", MESSAGE, false),
    [FL_BUZZ_COUNTDOWN] = DEF("countdown", COUNTDOWN, true),
    [FL_BUZZ_ERROR] = DEF("error", ERROR, false),
};

const fl_buzz_def_t *fl_buzz_pattern(fl_buzz_pattern_t pattern)
{
    if ((unsigned)pattern >= FL_BUZZ_COUNT) {
        return NULL;
    }
    return &PATTERNS[pattern];
}

fl_buzz_pattern_t fl_buzz_by_name(const char *name)
{
    for (unsigned i = 0; i < FL_BUZZ_COUNT; i++) {
        if (strcmp(PATTERNS[i].name, name) == 0) {
            return (fl_buzz_pattern_t)i;
        }
    }
    return FL_BUZZ_COUNT;
}
