/* Anti-replay window (decision 0009). */
#include "fl/replay.h"

#define WINDOW FL_SECURITY_REPLAY_WINDOW

fl_replay_result_t fl_replay_check(const fl_replay_t *w, uint32_t value)
{
    if (value == 0) {
        return FL_REPLAY_STALE;
    }
    if (value > w->highest) {
        return FL_REPLAY_NEW;
    }
    uint32_t age = w->highest - value;
    if (age >= WINDOW) {
        return FL_REPLAY_STALE;
    }
    return ((w->seen >> age) & 1u) ? FL_REPLAY_DUPLICATE : FL_REPLAY_NEW;
}

void fl_replay_accept(fl_replay_t *w, uint32_t value)
{
    if (fl_replay_check(w, value) != FL_REPLAY_NEW) {
        return;
    }
    if (value > w->highest) {
        uint32_t shift = value - w->highest;
        w->seen = shift >= WINDOW ? 0u : w->seen << shift;
        w->seen |= 1u;
        w->highest = value;
    } else {
        w->seen |= (uint64_t)1u << (w->highest - value);
    }
}

const char *fl_replay_result_name(fl_replay_result_t result)
{
    switch (result) {
    case FL_REPLAY_NEW:
        return "new";
    case FL_REPLAY_DUPLICATE:
        return "duplicate";
    case FL_REPLAY_STALE:
        return "stale";
    }
    return "unknown";
}
