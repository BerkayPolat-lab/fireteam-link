/*
 * Button debounce and hold detection (spec section 9.1, decision 0027).
 *
 * A pure function of sampled levels and time: the input task calls fl_button_step every
 * FL_INPUTS_BUTTON_POLL_MS with the current level. A press is confirmed when the level is still
 * pressed FL_INPUTS_BUTTON_DEBOUNCE_MS after it was first seen. A hold is reported as soon as its
 * threshold is reached while still pressed. A release is confirmed when the level stays released
 * for the debounce delay; a press that ended before the hold threshold is reported as short.
 */
#ifndef FL_DEBOUNCE_H
#define FL_DEBOUNCE_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    FL_BUTTON_NONE = 0,
    FL_BUTTON_PRESS,    /* press confirmed after the debounce delay */
    FL_BUTTON_HOLD,     /* hold threshold reached while still pressed */
    FL_BUTTON_SHORT,    /* released before the hold threshold */
    FL_BUTTON_RELEASE,  /* released after a hold */
} fl_button_event_t;

typedef struct {
    uint8_t state;
    bool hold_sent;
    uint32_t hold_ms;
    uint32_t pressed_at;
    uint32_t released_at;
} fl_button_t;

void fl_button_init(fl_button_t *button, uint32_t hold_ms);

/* One poll at `now_ms` with the current level; returns at most one event. */
fl_button_event_t fl_button_step(fl_button_t *button, bool pressed, uint32_t now_ms);

/* True while a press is being debounced or held, so the task keeps polling. */
bool fl_button_busy(const fl_button_t *button);

#ifdef __cplusplus
}
#endif

#endif /* FL_DEBOUNCE_H */
