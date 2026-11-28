/*
 * Buzzer patterns (decision 0027): one table, each pattern with a distinct rhythm so the wearer
 * can tell them apart without looking.
 */
#ifndef FL_BUZZER_PATTERNS_H
#define FL_BUZZER_PATTERNS_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    FL_BUZZ_SOS_CONFIRM = 0, /* one long tone */
    FL_BUZZ_MESSAGE,         /* two short chirps */
    FL_BUZZ_COUNTDOWN,       /* rising three-note pattern, repeated while the countdown runs */
    FL_BUZZ_ERROR,           /* three low tones */
    FL_BUZZ_COUNT
} fl_buzz_pattern_t;

typedef struct {
    uint16_t freq_hz; /* 0 is silence */
    uint16_t duration_ms;
} fl_buzz_step_t;

typedef struct {
    const char *name;
    const fl_buzz_step_t *steps;
    uint8_t step_count;
    bool repeat;
} fl_buzz_def_t;

/* NULL for an unknown pattern. */
const fl_buzz_def_t *fl_buzz_pattern(fl_buzz_pattern_t pattern);

/* The pattern with this name, or FL_BUZZ_COUNT. */
fl_buzz_pattern_t fl_buzz_by_name(const char *name);

#ifdef __cplusplus
}
#endif

#endif /* FL_BUZZER_PATTERNS_H */
