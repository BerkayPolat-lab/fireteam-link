/*
 * Anti-replay sliding window, RFC 4303 style (spec section 4.4, decision 0009).
 *
 * The highest accepted value and a 64-bit bitmap of the 64 values at and below it. `check` never
 * changes the window, so it runs before decryption; `accept` runs only after the tag verified.
 * The tracker uses the same window over accepted cmd_id values (spec section 4.6, decision 0011).
 * Mirrors commandpost/src/fireteam_link/protocol/replay.py and protocol/test-vectors/replay.json.
 */
#ifndef FL_REPLAY_H
#define FL_REPLAY_H

#include <stdint.h>

#include "fl/constants.h"

#ifdef __cplusplus
extern "C" {
#endif

_Static_assert(FL_SECURITY_REPLAY_WINDOW == 64u, "the window is one 64-bit bitmap");
_Static_assert(FL_SECURITY_COMMAND_ID_WINDOW == FL_SECURITY_REPLAY_WINDOW,
               "the cmd_id window reuses the replay window");

typedef struct {
    uint32_t highest; /* 0 before the first accepted value; values start at 1 */
    uint64_t seen;    /* bit i set: value (highest - i) was accepted */
} fl_replay_t;

typedef enum { FL_REPLAY_NEW = 0, FL_REPLAY_DUPLICATE, FL_REPLAY_STALE } fl_replay_result_t;

fl_replay_result_t fl_replay_check(const fl_replay_t *window, uint32_t value);

/* Marks a value that fl_replay_check reported as new; any other value is ignored. */
void fl_replay_accept(fl_replay_t *window, uint32_t value);

const char *fl_replay_result_name(fl_replay_result_t result);

#ifdef __cplusplus
}
#endif

#endif /* FL_REPLAY_H */
