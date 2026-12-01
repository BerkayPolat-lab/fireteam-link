/*
 * Relay eligibility on the header only (spec section 5, decisions 0005, 0010, 0040).
 *
 * Rules in order, the first failing rule naming the verdict: the header is valid for the
 * network; the packet is not the relay's own, not addressed to it, and not broadcast; hop_count
 * is below hop_limit; (src, counter) is not in the seen cache (32 entries, 30 s, oldest evicted);
 * the (src, dst) token bucket (6 tokens, 1 per second) has a token.
 * Mirrors commandpost/src/fireteam_link/protocol/relay.py and protocol/test-vectors/relay.json.
 */
#ifndef FL_RELAY_H
#define FL_RELAY_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "fl/constants.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    FL_RELAY_OK = 0,           /* "relay" */
    FL_RELAY_HEADER_INVALID,   /* rule 1 */
    FL_RELAY_NOT_RELAYABLE,    /* rule 2 */
    FL_RELAY_HOP_LIMIT,        /* rule 3 */
    FL_RELAY_SEEN,             /* rule 4 */
    FL_RELAY_RATE_LIMITED,     /* rule 5 */
} fl_relay_verdict_t;

/* Token buckets kept at once. Three trackers need six (src, dst) pairs; when the table is full
 * and no bucket has refilled completely, a new pair is refused rather than given a fresh bucket,
 * so a flood from many addresses cannot bypass the limit. */
#define FL_RELAY_BUCKETS 16u

typedef struct {
    uint8_t src;
    uint32_t counter;
    uint64_t inserted_ms;
} fl_seen_entry_t;

typedef struct {
    bool used;
    uint8_t src;
    uint8_t dst;
    uint32_t tokens_milli;
    uint64_t updated_ms;
} fl_relay_bucket_t;

typedef struct {
    uint8_t self_id;
    uint8_t net_id;
    fl_seen_entry_t seen[FL_TIMING_SEEN_CACHE_ENTRIES]; /* oldest first */
    uint8_t seen_count;
    fl_relay_bucket_t buckets[FL_RELAY_BUCKETS];
} fl_relay_t;

void fl_relay_init(fl_relay_t *relay, uint8_t self_id, uint8_t net_id);

/* Applies the rules to a packet heard at `now_ms`; inserts into the seen cache and takes a token
 * as the rules do. */
fl_relay_verdict_t fl_relay_check(fl_relay_t *relay, const uint8_t *packet, size_t len,
                                  uint64_t now_ms);

const char *fl_relay_verdict_name(fl_relay_verdict_t verdict);

#ifdef __cplusplus
}
#endif

#endif /* FL_RELAY_H */
