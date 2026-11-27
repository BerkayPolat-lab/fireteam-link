/* UC6580 GNSS receiver (decision 0023). */
#ifndef GNSS_H
#define GNSS_H

#include <stdint.h>

#include "esp_err.h"
#include "fl/nmea.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

/* Needs Vext on. Resets the receiver and starts the reader task. */
esp_err_t gnss_start(void);
TaskHandle_t gnss_task_handle(void);

/* The current fix (no position unless valid and fresh) and, if `state` is not NULL, the
 * parser state with its counters. */
void gnss_get(fl_fix_t *fix, fl_gnss_state_t *state);

/* Emits one "gnss" record now. */
void gnss_emit(void);

/* Emits a "gnss_types" record counting every sentence address the receiver has sent, so the
 * bench can record the receiver's default output. */
void gnss_emit_sentence_types(void);

/* Removes power from the receiver for `power_off_s` seconds (0 only pulses reset), restarts it,
 * and emits a "gnss_ttff" record at the first valid fix. Blocks for the power-off time. */
void gnss_restart(uint32_t power_off_s);

/* Checksum errors, malformed sentences, and reader overflows, for the health record. */
uint32_t gnss_error_count(void);

#endif /* GNSS_H */
