/* Persistent security state (decision 0037). */
#include "fl_tracker/store.h"

#include <string.h>

#define WINDOW_BLOB_LEN 14u /* key_ver u16, highest u32, seen u64, little-endian */

typedef enum { READ_OK, READ_MISSING, READ_FAILED } read_t;

static read_t get_u32(const fl_store_t *s, const char *key, uint32_t *out)
{
    uint8_t b[4];
    fl_kv_result_t r = s->kv.get(s->kv.ctx, key, b, sizeof(b));
    if (r == FL_KV_NOT_FOUND) {
        return READ_MISSING;
    }
    if (r != FL_KV_OK) {
        return READ_FAILED;
    }
    *out = (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
    return READ_OK;
}

static bool set_u32(fl_store_t *s, const char *key, uint32_t v)
{
    const uint8_t b[4] = {(uint8_t)v, (uint8_t)(v >> 8), (uint8_t)(v >> 16), (uint8_t)(v >> 24)};
    return s->kv.set(s->kv.ctx, key, b, sizeof(b));
}

static bool commit(fl_store_t *s)
{
    if (s->kv.commit(s->kv.ctx)) {
        return true;
    }
    s->write_failures++;
    return false;
}

uint16_t fl_event_id_advance(uint16_t event_id, uint32_t n)
{
    return (uint16_t)(((uint32_t)event_id - 1u + n) % FL_EVENT_ID_MAX + 1u);
}

static uint32_t event_ids_between(uint16_t start, uint16_t end)
{
    return ((uint32_t)end + FL_EVENT_ID_MAX - start) % FL_EVENT_ID_MAX;
}

/* Values of the block are used only after this returns true. */
static bool reserve_counter_block(fl_store_t *s)
{
    uint64_t mark = s->up_reserved + FL_SECURITY_COUNTER_BLOCK;
    if (mark > (uint64_t)FL_COUNTER_MAX + 1u) {
        mark = (uint64_t)FL_COUNTER_MAX + 1u;
    }
    /* A mark of 2^32 (every value reserved) is stored as 0, which no live mark can be. */
    if (!set_u32(s, FL_KV_UP_MARK, (uint32_t)mark) || !commit(s)) {
        return false;
    }
    s->up_reserved = mark;
    s->up_refill = false;
    return true;
}

static bool reserve_event_block(fl_store_t *s)
{
    uint16_t mark = fl_event_id_advance(s->ev_reserved, FL_SECURITY_EVENT_ID_BLOCK);
    if (!set_u32(s, FL_KV_EV_MARK, mark) || !commit(s)) {
        return false; /* keep going from RAM; the refill is retried later */
    }
    s->ev_reserved = mark;
    s->ev_refill = false;
    return true;
}

static void window_encode(uint16_t key_ver, const fl_replay_t *w, uint8_t out[WINDOW_BLOB_LEN])
{
    out[0] = (uint8_t)key_ver;
    out[1] = (uint8_t)(key_ver >> 8);
    for (int i = 0; i < 4; i++) {
        out[2 + i] = (uint8_t)(w->highest >> (8 * i));
    }
    for (int i = 0; i < 8; i++) {
        out[6 + i] = (uint8_t)(w->seen >> (8 * i));
    }
}

static read_t window_load(fl_store_t *s, const char *key, fl_replay_t *w)
{
    uint8_t b[WINDOW_BLOB_LEN];
    memset(w, 0, sizeof(*w));
    fl_kv_result_t r = s->kv.get(s->kv.ctx, key, b, sizeof(b));
    if (r == FL_KV_NOT_FOUND) {
        return READ_MISSING;
    }
    if (r != FL_KV_OK) {
        return READ_FAILED;
    }
    uint16_t key_ver = (uint16_t)(b[0] | (b[1] << 8));
    if (key_ver != s->key_ver) {
        return READ_MISSING; /* a new key_ver restarts the window */
    }
    for (int i = 0; i < 4; i++) {
        w->highest |= (uint32_t)b[2 + i] << (8 * i);
    }
    for (int i = 0; i < 8; i++) {
        w->seen |= (uint64_t)b[6 + i] << (8 * i);
    }
    return READ_OK;
}

static fl_store_status_t open_counters(fl_store_t *s)
{
    uint32_t stored_ver = 0;
    uint32_t mark = 1;
    read_t r = get_u32(s, FL_KV_KEY_VER, &stored_ver);
    if (r == READ_FAILED) {
        return FL_STORE_UNREADABLE;
    }
    if (r == READ_OK && stored_ver > s->key_ver) {
        /* fl_keys was rolled back to an older key: its counters may already be used. */
        return FL_STORE_NEWER_KEY;
    }
    if (r == READ_OK && stored_ver == s->key_ver) {
        read_t m = get_u32(s, FL_KV_UP_MARK, &mark);
        if (m == READ_FAILED) {
            return FL_STORE_UNREADABLE;
        }
        if (m == READ_MISSING) {
            mark = 1;
        }
    } else {
        /* New key: reset the mark first, then record the version. A power cut between the two
         * only repeats this reset on the next boot, before anything is sent. */
        if (!set_u32(s, FL_KV_UP_MARK, 1) || !set_u32(s, FL_KV_KEY_VER, s->key_ver) ||
            !commit(s)) {
            return FL_STORE_WRITE_FAILED;
        }
    }
    /* A stored 0 means the whole counter space was reserved. */
    uint64_t next = mark == 0 ? (uint64_t)FL_COUNTER_MAX + 1u : mark;
    s->up_next = next;
    s->up_reserved = next;
    if (next <= FL_COUNTER_MAX && !reserve_counter_block(s)) {
        return FL_STORE_WRITE_FAILED;
    }
    return FL_STORE_OK;
}

static fl_store_status_t open_event_ids(fl_store_t *s)
{
    uint32_t stored_ver = 0;
    uint32_t mark = 1;
    read_t r = get_u32(s, FL_KV_EV_KEY_VER, &stored_ver);
    if (r == READ_FAILED) {
        return FL_STORE_UNREADABLE;
    }
    if (r == READ_OK && stored_ver > s->key_ver) {
        return FL_STORE_NEWER_KEY;
    }
    if (r == READ_OK && stored_ver == s->key_ver) {
        read_t m = get_u32(s, FL_KV_EV_MARK, &mark);
        if (m == READ_FAILED) {
            return FL_STORE_UNREADABLE;
        }
        if (m == READ_MISSING || mark == 0 || mark > FL_EVENT_ID_MAX) {
            mark = 1;
        }
    } else {
        if (!set_u32(s, FL_KV_EV_MARK, 1) || !set_u32(s, FL_KV_EV_KEY_VER, s->key_ver) ||
            !commit(s)) {
            return FL_STORE_WRITE_FAILED;
        }
    }
    s->ev_next = (uint16_t)mark;
    s->ev_reserved = (uint16_t)mark;
    if (!reserve_event_block(s)) {
        return FL_STORE_WRITE_FAILED;
    }
    return FL_STORE_OK;
}

fl_store_status_t fl_store_open(fl_store_t *s, const fl_kv_port_t *kv, uint16_t key_ver)
{
    memset(s, 0, sizeof(*s));
    s->kv = *kv;
    s->key_ver = key_ver;
    fl_store_status_t status = open_counters(s);
    if (status == FL_STORE_OK) {
        status = open_event_ids(s);
    }
    if (status == FL_STORE_OK && (window_load(s, FL_KV_DL_WINDOW, &s->downlink) == READ_FAILED ||
                                  window_load(s, FL_KV_CMD_WINDOW, &s->commands) == READ_FAILED)) {
        status = FL_STORE_UNREADABLE;
    }
    s->status = status;
    return status;
}

bool fl_store_take_counter(fl_store_t *s, uint32_t *out)
{
    if (s->status != FL_STORE_OK || s->up_next > FL_COUNTER_MAX) {
        return false;
    }
    if (s->up_next >= s->up_reserved && !reserve_counter_block(s)) {
        return false; /* rare: the background refill fell behind and the write failed */
    }
    *out = (uint32_t)s->up_next;
    s->up_next++;
    if (s->up_reserved - s->up_next < FL_SECURITY_COUNTER_REFILL_REMAINING &&
        s->up_reserved <= FL_COUNTER_MAX) {
        s->up_refill = true;
    }
    return true;
}

uint16_t fl_store_take_event_id(fl_store_t *s)
{
    uint16_t id = s->ev_next;
    s->ev_next = fl_event_id_advance(s->ev_next, 1);
    if (event_ids_between(s->ev_next, s->ev_reserved) < FL_SECURITY_EVENT_ID_REFILL_REMAINING) {
        s->ev_refill = true;
    }
    return id;
}

bool fl_store_refill_pending(const fl_store_t *s)
{
    return s->status == FL_STORE_OK && (s->up_refill || s->ev_refill);
}

void fl_store_background(fl_store_t *s)
{
    if (s->status != FL_STORE_OK) {
        return;
    }
    if (s->up_refill) {
        reserve_counter_block(s);
    }
    if (s->ev_refill) {
        reserve_event_block(s);
    }
}

bool fl_store_accept_downlink(fl_store_t *s, uint32_t counter, uint16_t cmd_id)
{
    if (s->status != FL_STORE_OK) {
        return false;
    }
    fl_replay_t downlink = s->downlink;
    fl_replay_t commands = s->commands;
    fl_replay_accept(&downlink, counter);
    if (cmd_id != 0) {
        fl_replay_accept(&commands, cmd_id);
    }
    uint8_t dl[WINDOW_BLOB_LEN];
    uint8_t cmd[WINDOW_BLOB_LEN];
    window_encode(s->key_ver, &downlink, dl);
    window_encode(s->key_ver, &commands, cmd);
    if (!s->kv.set(s->kv.ctx, FL_KV_DL_WINDOW, dl, sizeof(dl)) ||
        (cmd_id != 0 && !s->kv.set(s->kv.ctx, FL_KV_CMD_WINDOW, cmd, sizeof(cmd))) || !commit(s)) {
        return false;
    }
    s->downlink = downlink;
    s->commands = commands;
    return true;
}

const char *fl_store_status_name(fl_store_status_t status)
{
    switch (status) {
    case FL_STORE_OK:
        return "ok";
    case FL_STORE_UNREADABLE:
        return "unreadable";
    case FL_STORE_NEWER_KEY:
        return "newer_key";
    case FL_STORE_WRITE_FAILED:
        return "write_failed";
    }
    return "unknown";
}
