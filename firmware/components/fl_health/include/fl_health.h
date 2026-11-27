/*
 * Health telemetry (decision 0030): one JSON record every 10 s with uptime, reset reason, heap,
 * each registered task's lowest free stack, and the board's own error counters.
 * The bench scripts read these records to judge the Phase 2 gate run and the smoke test.
 */
#ifndef FL_HEALTH_H
#define FL_HEALTH_H

#include <stddef.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#ifdef __cplusplus
extern "C" {
#endif

#define FL_HEALTH_PERIOD_MS 10000u
#define FL_HEALTH_MAX_TASKS 10u

/* Adds a task to the stack report. */
void fl_health_watch(TaskHandle_t task);

/* Name of the reset reason reported at boot, for example "poweron" or "task_wdt". */
const char *fl_health_reset_reason(void);

/* Writes one JSON object: {"t":"health", ...common fields..., <extra>} where `extra` is a
 * comma-separated list of "key":value pairs supplied by the board (may be empty).
 * Returns the length written, without the NUL. */
size_t fl_health_format(char *buf, size_t cap, const char *extra);

#ifdef __cplusplus
}
#endif

#endif /* FL_HEALTH_H */
