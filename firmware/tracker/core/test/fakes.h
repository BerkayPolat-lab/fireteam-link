/*
 * Fakes for every port of the tracker core (decision 0032), shared by the p3_ host suites.
 *
 * - The key-value store keeps durable and staged values separately: `set` stages, `commit` makes
 *   staged values durable, and a power cut at a numbered step loses everything staged and fails
 *   every later operation, as the Python model in counters.py does.
 * - The random source returns scripted words, then a fixed-seed generator.
 * - The buzzer, display, and log record every call.
 */
#ifndef FAKES_H
#define FAKES_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "fl_tracker/core.h"

#define FAKE_KV_KEYS 16
#define FAKE_KV_VALUE 32
#define FAKE_LOG_LINES 4096
#define FAKE_LOG_LINE 200

typedef struct {
    char key[16];
    uint8_t value[FAKE_KV_VALUE];
    size_t len;
    bool used;
} fake_kv_entry_t;

typedef struct {
    fake_kv_entry_t durable[FAKE_KV_KEYS];
    fake_kv_entry_t staged[FAKE_KV_KEYS];
    uint32_t steps;        /* set and commit calls since the last reboot */
    uint32_t cut_at_step;  /* 0: never */
    bool power_cut;        /* every operation fails until fake_kv_reboot */
    bool fail_reads;       /* every get returns FL_KV_ERROR */
    bool fail_commits;     /* every commit returns false */
    uint32_t commits;
} fake_kv_t;

typedef struct {
    fake_kv_t kv;
    uint32_t script[64];
    size_t script_len;
    size_t script_pos;
    uint64_t lcg;
    uint32_t random_calls;
    /* buzzer */
    int last_pattern; /* -1 none, FL_BUZZ_COUNT for stop */
    uint8_t last_repeats;
    uint32_t buzz_calls;
    uint32_t buzz_count[FL_BUZZ_COUNT + 1];
    /* display */
    fl_screen_t screen;
    uint32_t display_calls;
    /* log */
    char lines[FAKE_LOG_LINES][FAKE_LOG_LINE];
    bool urgent[FAKE_LOG_LINES];
    size_t line_count;
} fake_world_t;

void fake_world_init(fake_world_t *w);
fl_ports_t fake_ports(fake_world_t *w);

void fake_kv_reboot(fake_kv_t *kv);
/* Writes a durable u32 value directly, as a test setup step. */
void fake_kv_put_u32(fake_kv_t *kv, const char *key, uint32_t value);
bool fake_kv_get_u32(const fake_kv_t *kv, const char *key, uint32_t *out);

/* Queues random words returned before the generator takes over. */
void fake_random_script(fake_world_t *w, const uint32_t *words, size_t n);

/* Number of log lines whose kind (fifth field) is `kind` and that contain `needle` (or any). */
size_t fake_log_count(const fake_world_t *w, const char *kind, const char *needle);
/* The last log line with this kind and containing `needle`, or NULL. */
const char *fake_log_last(const fake_world_t *w, const char *kind, const char *needle);
void fake_log_clear(fake_world_t *w);

/* A provisioned test tracker: net 1, the given ID, key_ver 1, a fixed test key. */
fl_core_config_t fake_config(uint8_t dev_id, bool relay_enabled);

/* The fixed test key of fake_config. */
extern const uint8_t FAKE_KEY[FL_PACKET_KEY_LEN];

/* Seals a downlink from the command post to `dst` with the test key. */
size_t fake_downlink(uint8_t dst, uint32_t counter, const fl_body_t *body, uint8_t *out);

/* Opens an uplink sealed with the test key; returns FL_RX_OK and the header and body. */
fl_rx_result_t fake_open_uplink(const uint8_t *packet, size_t len, fl_header_t *h, fl_body_t *b);

/* An IMU sample: acceleration in mg, no rotation. */
fl_imu_sample_t fake_sample(int32_t ax, int32_t ay, int32_t az);

/* ---- Simulator: the app task's loop with a fake clock and an instant radio ---- */

#define SIM_SENT_MAX 2048

typedef struct {
    uint64_t at_ms;
    fl_tx_t tx;
} sim_sent_t;

typedef struct {
    fake_world_t world;
    fl_core_t core;
    uint64_t now;
    sim_sent_t sent[SIM_SENT_MAX];
    size_t sent_count;
    fl_tx_done_t radio_result; /* what the fake radio reports for every packet */
    bool imu_feed;             /* deliver `imu_sample` every 20 ms while running */
    bool imu_fail;             /* deliver failed reads instead */
    fl_imu_sample_t imu_sample;
    bool imu_alternate;        /* alternate imu_sample and imu_alt, sample by sample */
    fl_imu_sample_t imu_alt;
    uint32_t imu_count;
    uint64_t next_imu_ms;
} sim_t;

/* Boots a core at time 0 with the IMU feeding a still sample (1 g on z). */
void sim_init(sim_t *s, const fl_core_config_t *cfg);
/* Re-creates the core at the current time on the same storage, as a reboot does. */
void sim_reboot(sim_t *s, const fl_core_config_t *cfg);
/* Ticks and lets the radio send everything that is due now. */
void sim_pump(sim_t *s);
/* Advances to `until_ms`, stopping at every deadline and IMU period. */
void sim_run_until(sim_t *s, uint64_t until_ms);
void sim_run_for(sim_t *s, uint64_t ms);
void sim_button(sim_t *s, fl_input_t input, fl_button_event_t event);
void sim_rx(sim_t *s, const uint8_t *packet, size_t len);
/* Number of sent packets of `type` (0: any) from `from_index` on. */
size_t sim_count(const sim_t *s, uint8_t type, size_t from_index);
/* Index of the n-th (0-based) sent packet of `type`, or -1. */
long sim_find(const sim_t *s, uint8_t type, size_t nth);
/* Decodes sent packet `index` (not relayed ones) with the test key. */
fl_body_t sim_body(const sim_t *s, size_t index, fl_header_t *h);

/* ---- IMU traces ---- */

/* Feeds `n` IMU periods of `sample` (NULL: failed reads), 20 ms apart, pumping after each. The
 * simulator's own IMU feed must be off. */
void sim_feed(sim_t *s, const fl_imu_sample_t *sample, uint32_t n);
/* Standing upright, 1 g on z. */
void sim_upright(sim_t *s, uint32_t n);
/* Lying on the side, 1 g on x. */
void sim_lying(sim_t *s, uint32_t n);
/* One sample of `mg` along x and z equally (an impact while tipping over). */
void sim_impact(sim_t *s, int32_t mg);
/* Impact, then lying still through the 2 s orientation window: ends in STILLNESS_CHECK (M3). */
void sim_fall(sim_t *s);

#endif /* FAKES_H */
