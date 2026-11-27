/*
 * P3-R08: a relay-enabled tracker rebroadcasts other trackers' packets by the spec section 5
 * rules, unchanged apart from hop_count and last_hop (decisions 0005, 0010, 0036, 0040).
 */
#include <string.h>

#include "fakes.h"
#include "fl_test.h"

#define REQ "P3-R08"
#define DEC "0010,0040"

#define SELF 2u

static sim_t sim;

/* Another node's key: a relay never needs it. */
static const uint8_t OTHER_KEY[FL_PACKET_KEY_LEN] = {0x5A, 0x5A, 0x5A, 0x5A, 0x5A, 0x5A,
                                                     0x5A, 0x5A, 0x5A, 0x5A, 0x5A, 0x5A,
                                                     0x5A, 0x5A, 0x5A, 0x5A};

static void boot(bool relay_enabled)
{
    fl_core_config_t cfg = fake_config(SELF, relay_enabled);
    sim_init(&sim, &cfg);
    sim.imu_feed = false;
    sim_upright(&sim, 100);
    sim_run_for(&sim, 2000); /* past the boot report */
}

typedef struct {
    uint8_t type, net_id, src, dst, hop_count, hop_limit, last_hop;
    uint32_t counter;
} pkt_t;

static pkt_t uplink(uint8_t src, uint32_t counter)
{
    pkt_t p = {.type = FL_MSG_STATUS, .net_id = 1, .src = src, .dst = 0, .hop_count = 0,
               .hop_limit = FL_PACKET_HOP_LIMIT, .last_hop = src, .counter = counter};
    return p;
}

static size_t build(const pkt_t *p, uint8_t *out)
{
    fl_header_t h = {.version = 1, .type = p->type, .net_id = p->net_id, .src = p->src,
                     .dst = p->dst, .counter = p->counter, .hop_count = p->hop_count,
                     .hop_limit = p->hop_limit, .last_hop = p->last_hop};
    fl_body_t b;
    memset(&b, 0, sizeof(b));
    b.type = p->type;
    if (p->type == FL_MSG_COMMAND) {
        b.u.command.cmd_id = 1;
        b.u.command.attempt = 1;
        b.u.command.text_len = 2;
        memcpy(b.u.command.text, "GO", 2);
    } else if (p->type == FL_MSG_EVENT_ACK) {
        b.u.event_ack.event_id = 1;
        b.u.event_ack.event_type = FL_MSG_SOS;
    } else if (p->type == FL_MSG_SOS) {
        b.u.urgent.event_id = 1;
        b.u.urgent.attempt = 1;
        b.u.urgent.flags = 1u << FL_STATUS_FLAGS_SOS_ACTIVE;
    }
    size_t len = fl_packet_seal(OTHER_KEY, &h, &b, out);
    TEST_ASSERT_TRUE(len > 0);
    return len;
}

/* Hears `p` and returns the number of relayed copies sent within the next 500 ms. */
static size_t hear(const pkt_t *p)
{
    uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
    size_t len = build(p, raw);
    size_t before = sim.sent_count;
    sim_rx(&sim, raw, len);
    sim_run_for(&sim, FL_TIMING_RELAY_DELAY_MAX_MS + 100u);
    size_t relays = 0;
    for (size_t i = before; i < sim.sent_count; i++) {
        relays += sim.sent[i].tx.cls == FL_TXC_RELAY;
    }
    return relays;
}

static void test_eligible_packet_is_relayed_once_with_only_hop_fields_changed(void)
{
    boot(true);
    const uint8_t types[] = {FL_MSG_STATUS, FL_MSG_SOS, FL_MSG_COMMAND, FL_MSG_EVENT_ACK};
    for (size_t t = 0; t < sizeof(types); t++) {
        pkt_t p = uplink(3, 100u + (uint32_t)t);
        p.type = types[t];
        if (types[t] == FL_MSG_COMMAND || types[t] == FL_MSG_EVENT_ACK) {
            p.src = 0; /* a downlink for tracker 3 */
            p.dst = 3;
            p.last_hop = 0;
        }
        uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
        size_t len = build(&p, raw);
        uint64_t heard = sim.now;
        size_t before = sim.sent_count;
        sim_rx(&sim, raw, len);
        sim_run_for(&sim, 1000);
        TEST_ASSERT_EQUAL_size_t(before + 1u, sim.sent_count);
        const fl_tx_t *tx = &sim.sent[before].tx;
        TEST_ASSERT_EQUAL_INT(FL_TXC_RELAY, tx->cls);
        TEST_ASSERT_EQUAL_size_t(len, tx->len);
        uint64_t wait = sim.sent[before].at_ms - heard;
        TEST_ASSERT_TRUE(wait >= FL_TIMING_RELAY_DELAY_MIN_MS &&
                         wait <= FL_TIMING_RELAY_DELAY_MAX_MS);
        /* Byte-identical apart from the hop byte and last_hop (spec 4.5). */
        for (size_t i = 0; i < len; i++) {
            if (i == 8 || i == 9) {
                continue;
            }
            TEST_ASSERT_EQUAL_HEX8(raw[i], tx->data[i]);
        }
        fl_header_t h;
        TEST_ASSERT_EQUAL_INT(FL_RX_OK, fl_header_parse(tx->data, tx->len, 1, &h));
        TEST_ASSERT_EQUAL_UINT8(1, h.hop_count);
        TEST_ASSERT_EQUAL_UINT8(FL_PACKET_HOP_LIMIT, h.hop_limit);
        TEST_ASSERT_EQUAL_UINT8(SELF, h.last_hop);
        /* The original receiver still authenticates the relayed copy. */
        uint8_t plain[FL_BODY_MAX];
        size_t plen;
        TEST_ASSERT_EQUAL_INT(FL_RX_OK, fl_packet_open(OTHER_KEY, tx->data, tx->len, &h, plain,
                                                       &plen));
    }
    /* The relay line records the copy as sent: hop_count 1. */
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "relay", "STATUS,3,0,100,1,ok"));
    TEST_ASSERT_EQUAL_UINT32(4, sim.core.stats.relayed);
}

static void test_relay_waits_spread_over_100_to_400_ms(void)
{
    boot(true);
    uint64_t lo = UINT64_MAX, hi = 0;
    for (uint32_t i = 0; i < 60; i++) {
        pkt_t p = uplink((uint8_t)(3u + i % 8u), 1000u + i);
        uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
        size_t len = build(&p, raw);
        uint64_t heard = sim.now;
        size_t before = sim.sent_count;
        sim_rx(&sim, raw, len);
        sim_run_for(&sim, 1500); /* the bucket refills between packets */
        long relay = -1;
        for (size_t k = before; k < sim.sent_count; k++) {
            if (sim.sent[k].tx.cls == FL_TXC_RELAY) {
                TEST_ASSERT_EQUAL_INT(-1, relay); /* exactly one copy */
                relay = (long)k;
            }
        }
        TEST_ASSERT_TRUE(relay >= 0);
        uint64_t wait = sim.sent[relay].at_ms - heard;
        lo = wait < lo ? wait : lo;
        hi = wait > hi ? wait : hi;
    }
    TEST_ASSERT_TRUE(lo >= FL_TIMING_RELAY_DELAY_MIN_MS && hi <= FL_TIMING_RELAY_DELAY_MAX_MS);
    TEST_ASSERT_TRUE(hi - lo > 200u);
}

static void test_each_rule_refuses_with_its_reason(void)
{
    boot(true);
    pkt_t p;

    p = uplink(3, 1);
    p.net_id = 2; /* rule 1: another network */
    TEST_ASSERT_EQUAL_size_t(0, hear(&p));

    p = uplink(SELF, 2); /* rule 2: our own packet, heard back through a relay */
    p.hop_count = 1;
    p.last_hop = 4;
    TEST_ASSERT_EQUAL_size_t(0, hear(&p));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "not_relayable"));

    p = uplink(0, 3); /* rule 2: a broadcast is never relayed */
    p.type = FL_MSG_COMMAND;
    p.dst = 0xFF;
    TEST_ASSERT_EQUAL_size_t(0, hear(&p));

    p = uplink(3, 4); /* rule 3: hop limit reached */
    p.hop_count = FL_PACKET_HOP_LIMIT;
    TEST_ASSERT_EQUAL_size_t(0, hear(&p));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "hop_limit"));

    p = uplink(3, 5); /* rule 3: a hop_limit above 2 */
    p.hop_limit = 3;
    TEST_ASSERT_EQUAL_size_t(0, hear(&p));

    p = uplink(3, 6); /* rule 4: the same (src, counter) twice, even through another relay */
    TEST_ASSERT_EQUAL_size_t(1, hear(&p));
    p.hop_count = 1;
    p.last_hop = 5;
    TEST_ASSERT_EQUAL_size_t(0, hear(&p));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "seen"));
}

static void test_one_hop_packets_are_relayed_once_more(void)
{
    boot(true);
    pkt_t p = uplink(3, 7);
    p.hop_count = 1;
    p.last_hop = 4;
    TEST_ASSERT_EQUAL_size_t(1, hear(&p));
    fl_header_t h;
    fl_header_parse(sim.sent[sim.sent_count - 1u].tx.data, sim.sent[sim.sent_count - 1u].tx.len,
                    1, &h);
    TEST_ASSERT_EQUAL_UINT8(2, h.hop_count);
}

static void test_rate_limit_is_6_tokens_refilling_1_per_second(void)
{
    boot(true);
    size_t relayed = 0;
    for (uint32_t i = 0; i < 10; i++) {
        pkt_t p = uplink(3, 200u + i);
        uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
        size_t len = build(&p, raw);
        sim_rx(&sim, raw, len); /* all at the same moment */
    }
    sim_run_for(&sim, 600);
    for (size_t i = 0; i < sim.sent_count; i++) {
        relayed += sim.sent[i].tx.cls == FL_TXC_RELAY;
    }
    TEST_ASSERT_EQUAL_size_t(FL_SECURITY_RELAY_BUCKET_TOKENS, relayed);
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "rate_limited"));
    /* Another (src, dst) pair has its own bucket. */
    pkt_t other = uplink(4, 300);
    TEST_ASSERT_EQUAL_size_t(1, hear(&other));
    /* 1,100 ms after the burst exactly one token is back: of two packets heard together, one
     * is relayed. */
    for (uint32_t i = 0; i < 2; i++) {
        pkt_t p = uplink(3, 400u + i);
        uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
        size_t len = build(&p, raw);
        sim_rx(&sim, raw, len);
    }
    size_t before = sim.sent_count;
    sim_run_for(&sim, 600);
    size_t later = 0;
    for (size_t i = before; i < sim.sent_count; i++) {
        later += sim.sent[i].tx.cls == FL_TXC_RELAY;
    }
    TEST_ASSERT_EQUAL_size_t(1, later);
}

/* Calls the relay rules directly, as the radio task would for each packet heard. */
static fl_relay_verdict_t check(fl_relay_t *r, uint8_t src, uint8_t dst, uint32_t counter,
                                uint64_t now)
{
    pkt_t p = uplink(src, counter);
    p.dst = dst;
    if (src == 0) {
        p.type = FL_MSG_COMMAND;
        p.last_hop = 0;
    }
    uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
    size_t len = build(&p, raw);
    return fl_relay_check(r, raw, len, now);
}

static void test_bucket_table_full_reuses_only_a_refilled_bucket(void)
{
    fl_relay_t r;
    fl_relay_init(&r, SELF, 1);
    /* 16 pairs each spend a token: the table is full and no bucket is full of tokens. */
    for (uint8_t i = 0; i < FL_RELAY_BUCKETS; i++) {
        TEST_ASSERT_EQUAL_INT(FL_RELAY_OK, check(&r, (uint8_t)(10u + i), 0, 1, 0));
    }
    /* A 17th pair is refused rather than resetting another pair's limit. */
    TEST_ASSERT_EQUAL_INT(FL_RELAY_RATE_LIMITED, check(&r, 40, 0, 1, 500));
    /* Once a bucket has refilled completely (one token back takes 1 s), its slot is reused. */
    TEST_ASSERT_EQUAL_INT(FL_RELAY_OK, check(&r, 41, 0, 1, 1000));
    TEST_ASSERT_EQUAL_STRING("rate_limited", fl_relay_verdict_name(FL_RELAY_RATE_LIMITED));
}

static void test_at_most_6_relays_wait_in_the_queue(void)
{
    boot(true);
    for (uint8_t src = 3; src < 13; src++) { /* ten pairs, so no bucket runs out */
        pkt_t p = uplink(src, 500);
        uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
        size_t len = build(&p, raw);
        sim_rx(&sim, raw, len);
    }
    TEST_ASSERT_EQUAL_UINT32(4, sim.core.stats.relay_dropped);
    TEST_ASSERT_EQUAL_size_t(4, fake_log_count(&sim.world, "rx", "relay_queue_full"));
    sim_run_for(&sim, 1000);
    size_t relayed = 0;
    for (size_t i = 0; i < sim.sent_count; i++) {
        relayed += sim.sent[i].tx.cls == FL_TXC_RELAY;
    }
    TEST_ASSERT_EQUAL_size_t(6, relayed);
}

static void test_own_urgent_traffic_goes_before_queued_relays(void)
{
    boot(true);
    pkt_t p = uplink(3, 600);
    uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
    size_t len = build(&p, raw);
    sim_rx(&sim, raw, len);
    /* The radio stays busy past the relay's wait, then the SOS button is held. */
    sim.core.inflight.busy = true;
    sim.core.inflight.id = 777;
    sim.now += FL_TIMING_RELAY_DELAY_MAX_MS + 1u;
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    size_t before = sim.sent_count;
    fl_core_tx_done(&sim.core, sim.now, 777, FL_TX_DONE_OK);
    sim_pump(&sim);
    TEST_ASSERT_TRUE(sim.sent_count >= before + 2u);
    TEST_ASSERT_EQUAL_UINT8(FL_MSG_SOS, sim.sent[before].tx.type);
    TEST_ASSERT_EQUAL_INT(FL_TXC_URGENT, sim.sent[before].tx.cls);
    TEST_ASSERT_EQUAL_INT(FL_TXC_RELAY, sim.sent[before + 1u].tx.cls);
}

static void test_relay_off_relays_nothing(void)
{
    boot(false);
    pkt_t p = uplink(3, 700);
    TEST_ASSERT_EQUAL_size_t(0, hear(&p));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "relay_off"));
    /* The relay flag in reports follows the provisioning. */
    long st = sim_find(&sim, FL_MSG_STATUS, 0);
    TEST_ASSERT_FALSE(sim_body(&sim, (size_t)st, NULL).u.status.flags & FL_FLAG_RELAY_ENABLED);
}

static void test_not_provisioned_relays_nothing(void)
{
    fl_core_config_t cfg = fake_config(SELF, true);
    cfg.provisioned = false;
    sim_init(&sim, &cfg);
    sim.imu_feed = false;
    pkt_t p = uplink(3, 800);
    TEST_ASSERT_EQUAL_size_t(0, hear(&p));
    TEST_ASSERT_EQUAL_size_t(0, sim.sent_count);
}

static void test_relay_only_mode_drops_direct_downlinks(void)
{
    /* Bench mode (decision 0042): direct command-post packets are ignored so a test can force
     * the path through a relay; relayed copies still arrive. */
    boot(false);
    fl_core_set_relay_only(&sim.core, true);
    fl_body_t b = {.type = FL_MSG_COMMAND};
    b.u.command.cmd_id = 1;
    b.u.command.attempt = 1;
    b.u.command.text_len = 2;
    memcpy(b.u.command.text, "HI", 2);
    uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fake_downlink(SELF, 50, &b, raw);
    sim_rx(&sim, raw, len);
    TEST_ASSERT_NULL(fl_core_message(&sim.core, 0));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "relay_only_drop"));
    uint8_t relayed[FL_PACKET_MAX_PACKET_LEN];
    fl_packet_relayed_copy(raw, len, 4, relayed);
    sim_rx(&sim, relayed, len);
    TEST_ASSERT_EQUAL_STRING("HI", fl_core_message(&sim.core, 0));
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_eligible_packet_is_relayed_once_with_only_hop_fields_changed, REQ, DEC);
    FL_TEST(test_relay_waits_spread_over_100_to_400_ms, REQ, "0005,0010");
    FL_TEST(test_each_rule_refuses_with_its_reason, REQ, DEC);
    FL_TEST(test_one_hop_packets_are_relayed_once_more, REQ, DEC);
    FL_TEST(test_rate_limit_is_6_tokens_refilling_1_per_second, REQ, DEC);
    FL_TEST(test_bucket_table_full_reuses_only_a_refilled_bucket, REQ, DEC);
    FL_TEST(test_at_most_6_relays_wait_in_the_queue, REQ, "0036,0040");
    FL_TEST(test_own_urgent_traffic_goes_before_queued_relays, REQ, "0005,0036");
    FL_TEST(test_relay_off_relays_nothing, REQ, DEC);
    FL_TEST(test_not_provisioned_relays_nothing, REQ, "0007,0040");
    FL_TEST(test_relay_only_mode_drops_direct_downlinks, REQ, "0042");
    return FL_END();
}
