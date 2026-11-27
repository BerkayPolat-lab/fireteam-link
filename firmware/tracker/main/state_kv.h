/* The fl_state NVS partition as the core's key-value port (decision 0037). */
#ifndef STATE_KV_H
#define STATE_KV_H

#include "esp_err.h"
#include "fl_tracker/ports.h"

/* Opens fl_state and fills `port`. On failure every read reports an error, so the core shows
 * "State error" and transmits nothing; the partition is never erased to recover, because that
 * would reuse counters (spec 4.3). */
esp_err_t state_kv_open(fl_kv_port_t *port);

#endif /* STATE_KV_H */
