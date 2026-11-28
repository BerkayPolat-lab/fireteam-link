#include "fl/debounce.h"

#include "fl/constants.h"

enum { IDLE = 0, PRESS_PENDING, PRESSED, RELEASE_PENDING };

void fl_button_init(fl_button_t *button, uint32_t hold_ms)
{
    button->state = IDLE;
    button->hold_sent = false;
    button->hold_ms = hold_ms;
    button->pressed_at = 0;
    button->released_at = 0;
}

bool fl_button_busy(const fl_button_t *button)
{
    return button->state != IDLE;
}

static fl_button_event_t check_hold(fl_button_t *b, uint32_t now_ms)
{
    if (!b->hold_sent && (uint32_t)(now_ms - b->pressed_at) >= b->hold_ms) {
        b->hold_sent = true;
        return FL_BUTTON_HOLD;
    }
    return FL_BUTTON_NONE;
}

fl_button_event_t fl_button_step(fl_button_t *b, bool pressed, uint32_t now_ms)
{
    switch (b->state) {
    case IDLE:
        if (pressed) {
            b->state = PRESS_PENDING;
            b->pressed_at = now_ms;
            b->hold_sent = false;
        }
        return FL_BUTTON_NONE;
    case PRESS_PENDING:
        if ((uint32_t)(now_ms - b->pressed_at) < FL_INPUTS_BUTTON_DEBOUNCE_MS) {
            return FL_BUTTON_NONE;
        }
        if (!pressed) {
            b->state = IDLE; /* a bounce or a glitch shorter than the debounce delay */
            return FL_BUTTON_NONE;
        }
        b->state = PRESSED;
        return FL_BUTTON_PRESS;
    case PRESSED:
        if (!pressed) {
            b->state = RELEASE_PENDING;
            b->released_at = now_ms;
            return FL_BUTTON_NONE;
        }
        return check_hold(b, now_ms);
    case RELEASE_PENDING:
        if (pressed) {
            b->state = PRESSED; /* contact bounce during the release */
            return check_hold(b, now_ms);
        }
        if ((uint32_t)(now_ms - b->released_at) < FL_INPUTS_BUTTON_DEBOUNCE_MS) {
            return FL_BUTTON_NONE;
        }
        b->state = IDLE;
        return b->hold_sent ? FL_BUTTON_RELEASE : FL_BUTTON_SHORT;
    default:
        b->state = IDLE;
        return FL_BUTTON_NONE;
    }
}
