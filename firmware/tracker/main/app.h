/*
 * The tracker application (decisions 0032 and 0036): the app task owns the core and every
 * decision; the radio task owns the SX1262. Other tasks only post events.
 */
#ifndef APP_H
#define APP_H

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "fl/imu_convert.h"
#include "fl_tracker/core.h"

/* Starts the app and radio tasks with this identity; the drivers must already be running. */
esp_err_t app_start(const fl_core_config_t *cfg);

/* ---- Bench console (decision 0042); the field build never calls these ---- */

/* Injects a button event as if the inputs task had seen it. */
void app_button(fl_input_t input, fl_button_event_t event);

/* Replaces the IMU with this sample every 20 ms until app_imu_live (NULL injects failed reads). */
void app_imu_inject(const fl_imu_sample_t *sample);
/* One injected sample now, for an impact, while injection is on. */
void app_imu_inject_once(const fl_imu_sample_t *sample);
/* Back to the real IMU. */
void app_imu_live(void);

/* Relay-only mode: ignore downlinks heard directly from the command post. */
void app_set_relay_only(bool on);

/* Emits a "state" record: machines, counters, queue, and statistics. */
void app_emit_state(void);

/* Phase 2 bench modes, kept so the Phase 2 smoke test runs on this firmware (P3-G2): plain
 * bench packets on top of the protocol traffic, at the lowest priority. */
typedef enum {
    APP_MODE_IDLE = 0, /* protocol traffic only (the default) */
    APP_MODE_LOAD,     /* plus a bench packet every 10 s */
    APP_MODE_ECHO,     /* plus a retransmission of every bench packet received */
    APP_MODE_COUNT
} app_mode_t;

void app_set_mode(app_mode_t mode);
app_mode_t app_mode(void);
const char *app_mode_name(app_mode_t mode);
app_mode_t app_mode_by_name(const char *name);

/* Queues one bench packet of this kind; false if the bench queue is full. */
bool app_send_bench_packet(uint8_t kind);

/* Asks the radio task to emit a "radio" dump record. */
void app_request_radio_dump(void);

/* Emits a health record now. */
void app_emit_health(void);

#endif /* APP_H */
