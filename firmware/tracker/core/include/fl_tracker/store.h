/*
 * Security state that must survive restarts, in the fl_state NVS partition (spec sections 4.3 to
 * 4.6, decisions 0008, 0009, 0011, 0037).
 *
 * - Uplink counters are reserved in blocks of 256: the mark (first unreserved value) is committed
 *   before any value of the block is used, and the next block is reserved in the background when
 *   fewer than 64 remain. A restart resumes at the stored mark.
 * - Event IDs are reserved the same way in blocks of 16, refilled when fewer than 4 remain, and
 *   wrap from 65535 to 1. Taking an ID never waits for flash.
 * - The downlink replay window and the cmd_id window are committed before the tracker acts on or
 *   acknowledges a downlink.
 * - A new key_ver resets all of them. A stored key_ver newer than the provisioned one, or state
 *   that cannot be read, stops the tracker from transmitting rather than risk a reused nonce.
 * Mirrors commandpost/src/fireteam_link/protocol/counters.py and protocol/test-vectors/ids.json.
 */
#ifndef FL_TRACKER_STORE_H
#define FL_TRACKER_STORE_H

#include <stdbool.h>
#include <stdint.h>

#include "fl/replay.h"
#include "fl_tracker/ports.h"

#ifdef __cplusplus
extern "C" {
#endif

#define FL_COUNTER_MAX 0xFFFFFFFFu
#define FL_EVENT_ID_MAX 0xFFFFu

/* NVS keys in the fl_state namespace. */
#define FL_KV_KEY_VER "key_ver"
#define FL_KV_UP_MARK "up_mark"
#define FL_KV_EV_KEY_VER "ev_key_ver"
#define FL_KV_EV_MARK "ev_mark"
#define FL_KV_DL_WINDOW "dl_win"
#define FL_KV_CMD_WINDOW "cmd_win"

typedef enum {
    FL_STORE_OK = 0,
    FL_STORE_UNREADABLE,   /* a value exists but cannot be read */
    FL_STORE_NEWER_KEY,    /* fl_state belongs to a newer key_ver than fl_keys */
    FL_STORE_WRITE_FAILED, /* the first block could not be committed */
} fl_store_status_t;

typedef struct {
    fl_kv_port_t kv;
    uint16_t key_ver;
    fl_store_status_t status;
    /* Uplink counter: values below `up_reserved` are committed; `up_next` is the next to use. */
    uint64_t up_next;
    uint64_t up_reserved;
    bool up_refill;
    /* Event IDs, 1 to 65535. */
    uint16_t ev_next;
    uint16_t ev_reserved;
    bool ev_refill;
    /* Downlink windows, as last committed. */
    fl_replay_t downlink;
    fl_replay_t commands;
    uint32_t write_failures;
} fl_store_t;

/* Loads the state for `key_ver` and reserves the first blocks. */
fl_store_status_t fl_store_open(fl_store_t *store, const fl_kv_port_t *kv, uint16_t key_ver);

/* Takes the next uplink counter. False when the counter space is used up (the tracker needs a
 * new key) or when an overdue block could not be committed; nothing may be sent then. */
bool fl_store_take_counter(fl_store_t *store, uint32_t *out);

/* Takes the next event ID; never waits for flash. */
uint16_t fl_store_take_event_id(fl_store_t *store);

/* Reserves the next counter or event ID block if one was requested. Runs on the app task between
 * events, never between taking a counter and transmitting it. */
void fl_store_background(fl_store_t *store);

/* True when a refill is pending. */
bool fl_store_refill_pending(const fl_store_t *store);

/* Marks an authenticated downlink counter, and for a COMMAND its cmd_id (0 for none), and
 * commits both windows. False if the commit failed: the tracker must not act or acknowledge. */
bool fl_store_accept_downlink(fl_store_t *store, uint32_t counter, uint16_t cmd_id);

/* Event ID arithmetic in the 1 to 65535 cycle. */
uint16_t fl_event_id_advance(uint16_t event_id, uint32_t n);

const char *fl_store_status_name(fl_store_status_t status);

#ifdef __cplusplus
}
#endif

#endif /* FL_TRACKER_STORE_H */
