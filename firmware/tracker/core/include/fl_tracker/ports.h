/*
 * The ports through which the tracker core reaches the outside world (decision 0032).
 *
 * The core is plain C11: no ESP-IDF, FreeRTOS, or RadioLib headers. On the board,
 * firmware/tracker/main/ implements these ports with NVS, the buzzer, the display, LittleFS, and
 * esp_random(); in the host tests every port is a fake, so timing and randomness are exact.
 * Time is never read by the core: every call carries the monotonic time in milliseconds.
 * The radio is not a port the core calls: the app task asks the core for the next packet when
 * the radio is free (fl_core_next_tx) and reports the outcome (fl_core_tx_done).
 */
#ifndef FL_TRACKER_PORTS_H
#define FL_TRACKER_PORTS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "fl/buzzer_patterns.h"
#include "fl/constants.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum { FL_KV_OK = 0, FL_KV_NOT_FOUND, FL_KV_ERROR } fl_kv_result_t;

/* The fl_state NVS partition (decision 0037). `set` stages a value and `commit` makes every
 * staged value durable; a value is used only after its commit returned true. */
typedef struct {
    void *ctx;
    fl_kv_result_t (*get)(void *ctx, const char *key, void *out, size_t len);
    bool (*set)(void *ctx, const char *key, const void *data, size_t len);
    bool (*commit)(void *ctx);
} fl_kv_port_t;

typedef enum {
    FL_SCREEN_IDLE = 0,
    FL_SCREEN_MESSAGE,         /* a received message, for FL_INPUTS_MESSAGE_DISPLAY_MS */
    FL_SCREEN_ALARM,           /* SOS or man-down active */
    FL_SCREEN_COUNTDOWN,       /* the man-down countdown */
    FL_SCREEN_NOT_PROVISIONED, /* fl_keys missing or invalid: nothing is ever sent */
    FL_SCREEN_STATE_ERROR,     /* fl_state unreadable or from a newer key: nothing is sent */
} fl_screen_kind_t;

typedef struct {
    fl_screen_kind_t kind;
    bool lit;                  /* backlight on: everything except an idle screen */
    uint8_t flags;             /* current STATUS flags */
    uint8_t dev_id;
    uint8_t sats;
    uint16_t battery_mv;
    uint8_t seconds_left;      /* COUNTDOWN */
    bool sos_active;           /* ALARM */
    bool man_down_active;      /* ALARM */
    char text[FL_PACKET_MAX_COMMAND_TEXT + 1]; /* MESSAGE, printable ASCII with '?' */
} fl_screen_t;

typedef struct {
    void *ctx;
    /* A 32-bit word from the hardware RNG (esp_random() on the board). */
    uint32_t (*random)(void *ctx);
    fl_kv_port_t kv;
    /* Plays a pattern `repeats` times; FL_BUZZ_COUNT stops whatever is playing. A repeating
     * pattern with `repeats` 0 plays until stopped. */
    void (*buzzer)(void *ctx, fl_buzz_pattern_t pattern, uint8_t repeats);
    /* Called whenever the screen to show changes. */
    void (*display)(void *ctx, const fl_screen_t *screen);
    /* One evaluation log line without its newline (protocol/tracker-log.md). `urgent` asks for
     * the buffer to be flushed now (decision 0041). */
    void (*log)(void *ctx, const char *line, bool urgent);
} fl_ports_t;

#ifdef __cplusplus
}
#endif

#endif /* FL_TRACKER_PORTS_H */
