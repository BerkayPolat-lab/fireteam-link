/* Relay eligibility (spec section 5). */
#include "fl/relay.h"

#include <string.h>

#include "fl/packet.h"

#define FULL_MILLI (FL_SECURITY_RELAY_BUCKET_TOKENS * 1000u)

void fl_relay_init(fl_relay_t *relay, uint8_t self_id, uint8_t net_id)
{
    memset(relay, 0, sizeof(*relay));
    relay->self_id = self_id;
    relay->net_id = net_id;
}

static void seen_remove(fl_relay_t *r, uint8_t index)
{
    memmove(&r->seen[index], &r->seen[index + 1],
            (size_t)(r->seen_count - index - 1u) * sizeof(r->seen[0]));
    r->seen_count--;
}

/* Returns false if the transmission is already in the cache. */
static bool seen_insert(fl_relay_t *r, uint8_t src, uint32_t counter, uint64_t now_ms)
{
    for (uint8_t i = 0; i < r->seen_count;) {
        if (now_ms - r->seen[i].inserted_ms >= FL_TIMING_SEEN_CACHE_TTL_MS) {
            seen_remove(r, i);
        } else {
            i++;
        }
    }
    for (uint8_t i = 0; i < r->seen_count; i++) {
        if (r->seen[i].src == src && r->seen[i].counter == counter) {
            return false;
        }
    }
    if (r->seen_count >= FL_TIMING_SEEN_CACHE_ENTRIES) {
        seen_remove(r, 0);
    }
    r->seen[r->seen_count++] = (fl_seen_entry_t){src, counter, now_ms};
    return true;
}

static void refill(fl_relay_bucket_t *b, uint64_t now_ms)
{
    uint64_t elapsed = now_ms > b->updated_ms ? now_ms - b->updated_ms : 0;
    uint64_t tokens = b->tokens_milli + elapsed * FL_SECURITY_RELAY_REFILL_PER_S;
    b->tokens_milli = tokens > FULL_MILLI ? FULL_MILLI : (uint32_t)tokens;
    b->updated_ms = now_ms;
}

static fl_relay_bucket_t *bucket_for(fl_relay_t *r, uint8_t src, uint8_t dst, uint64_t now_ms)
{
    fl_relay_bucket_t *free_slot = NULL;
    for (size_t i = 0; i < FL_RELAY_BUCKETS; i++) {
        fl_relay_bucket_t *b = &r->buckets[i];
        if (b->used && b->src == src && b->dst == dst) {
            return b;
        }
        if (!b->used && free_slot == NULL) {
            free_slot = b;
        }
    }
    if (free_slot == NULL) {
        /* Reuse a bucket that has refilled completely: it holds no state worth keeping. */
        for (size_t i = 0; i < FL_RELAY_BUCKETS && free_slot == NULL; i++) {
            fl_relay_bucket_t *b = &r->buckets[i];
            refill(b, now_ms);
            if (b->tokens_milli >= FULL_MILLI) {
                free_slot = b;
            }
        }
    }
    if (free_slot != NULL) {
        *free_slot = (fl_relay_bucket_t){true, src, dst, FULL_MILLI, now_ms};
    }
    return free_slot;
}

static bool take_token(fl_relay_t *r, uint8_t src, uint8_t dst, uint64_t now_ms)
{
    fl_relay_bucket_t *b = bucket_for(r, src, dst, now_ms);
    if (b == NULL) {
        return false;
    }
    refill(b, now_ms);
    if (b->tokens_milli < 1000u) {
        return false;
    }
    b->tokens_milli -= 1000u;
    return true;
}

fl_relay_verdict_t fl_relay_check(fl_relay_t *r, const uint8_t *packet, size_t len,
                                  uint64_t now_ms)
{
    fl_header_t h;
    if (fl_header_parse(packet, len, r->net_id, &h) != FL_RX_OK) {
        return FL_RELAY_HEADER_INVALID;
    }
    if (h.src == r->self_id || h.dst == r->self_id || h.dst == FL_PACKET_ADDR_BROADCAST) {
        return FL_RELAY_NOT_RELAYABLE;
    }
    if (h.hop_count >= h.hop_limit || h.hop_limit > FL_PACKET_HOP_LIMIT) {
        return FL_RELAY_HOP_LIMIT;
    }
    if (!seen_insert(r, h.src, h.counter, now_ms)) {
        return FL_RELAY_SEEN;
    }
    if (!take_token(r, h.src, h.dst, now_ms)) {
        return FL_RELAY_RATE_LIMITED;
    }
    return FL_RELAY_OK;
}

const char *fl_relay_verdict_name(fl_relay_verdict_t verdict)
{
    switch (verdict) {
    case FL_RELAY_OK:
        return "relay";
    case FL_RELAY_HEADER_INVALID:
        return "header_invalid";
    case FL_RELAY_NOT_RELAYABLE:
        return "not_relayable";
    case FL_RELAY_HOP_LIMIT:
        return "hop_limit";
    case FL_RELAY_SEEN:
        return "seen";
    case FL_RELAY_RATE_LIMITED:
        return "rate_limited";
    }
    return "unknown";
}
