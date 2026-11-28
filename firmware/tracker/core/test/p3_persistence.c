/*
 * P3-R09: counters, event IDs, and the downlink windows survive restarts and power cuts without
 * reusing a nonce or accepting a replay (spec sections 4.3 to 4.6; decisions 0008, 0009, 0011,
 * 0037).
 *
 * The power-cut sweep runs one scenario once per storage step (every set and commit), cutting
 * power at that step, rebooting, and continuing. The fake store loses whatever was staged but not
 * committed, as NVS does.
 */
#include <stdlib.h>
#include <string.h>

#include "fakes.h"
#include "fl_test.h"
#include "fl_tracker/store.h"

#define REQ "P3-R09"
#define DEC "0008,0009,0011,0037"

static sim_t sim;

#define MAX_DOWN 320 /* more uplinks than one 256-counter block, so the sweep cuts refills too */
#define MAX_UP 2048

typedef struct {
    uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
    size_t len;
    uint16_t cmd_id;
} down_t;

static down_t downs[MAX_DOWN];
static size_t down_count;

/* What phase A sent and acted on. */
typedef struct {
    uint32_t max_counter;
    uint16_t max_event_id;
    bool acked[MAX_DOWN + 1]; /* by cmd_id: acknowledged with result 0 */
    size_t uplinks;
} phase_t;

static void boot(void)
{
    fl_core_config_t cfg = fake_config(2, false);
    sim_init(&sim, &cfg);
    sim.imu_feed = false;
}

static void receive_command(uint16_t cmd_id, uint32_t counter)
{
    fl_body_t b = {.type = FL_MSG_COMMAND};
    b.u.command.cmd_id = cmd_id;
    b.u.command.attempt = 1;
    b.u.command.text_len = 2;
    memcpy(b.u.command.text, "OK", 2);
    down_t *d = &downs[down_count++];
    d->len = fake_downlink(2, counter, &b, d->raw);
    d->cmd_id = cmd_id;
    sim_rx(&sim, d->raw, d->len);
}

/* Scans what was sent from index `from`: highest counter and event ID, accepted commands. */
static void scan(size_t from, phase_t *p, uint32_t *min_counter)
{
    for (size_t i = from; i < sim.sent_count; i++) {
        fl_header_t h;
        fl_body_t b = sim_body(&sim, i, &h);
        TEST_ASSERT_NOT_EQUAL(0, b.type);
        if (h.counter > p->max_counter) {
            p->max_counter = h.counter;
        }
        if (min_counter != NULL && h.counter < *min_counter) {
            *min_counter = h.counter;
        }
        if ((b.type == FL_MSG_SOS || b.type == FL_MSG_MAN_DOWN) &&
            b.u.urgent.event_id > p->max_event_id) {
            p->max_event_id = b.u.urgent.event_id;
        }
        if (b.type == FL_MSG_COMMAND_ACK && b.u.command_ack.result == 0 &&
            b.u.command_ack.cmd_id <= MAX_DOWN) {
            p->acked[b.u.command_ack.cmd_id] = true;
        }
        p->uplinks++;
    }
}

/* Phase A: commands, SOS events, and reports, until done or the power is cut. */
static void phase_a(void)
{
    down_count = 0;
    for (uint16_t i = 1; i <= MAX_DOWN && !sim.world.kv.power_cut; i++) {
        receive_command(i, 10u + 2u * i);
        if (i % 8u == 0) {
            sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD); /* a new event every time */
            sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
        }
        sim_run_for(&sim, 300);
    }
}

/* Reboots, replays every phase A downlink, and starts new events. Checks the invariants. */
static void phase_b_and_check(const phase_t *a)
{
    fl_core_config_t cfg = fake_config(2, false);
    sim_reboot(&sim, &cfg);
    size_t from = sim.sent_count;
    for (size_t i = 0; i < down_count; i++) {
        sim_rx(&sim, downs[i].raw, downs[i].len);
        sim_run_for(&sim, 250);
    }
    for (int e = 0; e < 3; e++) {
        sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
        sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    }
    sim_run_for(&sim, 70000);
    phase_t b;
    memset(&b, 0, sizeof(b));
    uint32_t min_counter = UINT32_MAX;
    scan(from, &b, &min_counter);
    /* Never a reused counter: everything after the restart is above everything before. */
    TEST_ASSERT_TRUE(b.uplinks > 0);
    TEST_ASSERT_TRUE_MESSAGE(min_counter > a->max_counter, "counter reused after restart");
    /* Never a reused event ID. */
    TEST_ASSERT_TRUE(b.max_event_id > 0);
    if (a->max_event_id != 0) {
        for (size_t i = from; i < sim.sent_count; i++) {
            fl_body_t body = sim_body(&sim, i, NULL);
            if (body.type == FL_MSG_SOS) {
                TEST_ASSERT_TRUE_MESSAGE(body.u.urgent.event_id > a->max_event_id,
                                         "event ID reused after restart");
            }
        }
    }
    /* Never a replay accepted: a command acted on before the cut is not accepted again. */
    for (uint16_t id = 1; id <= MAX_DOWN; id++) {
        TEST_ASSERT_FALSE_MESSAGE(a->acked[id] && b.acked[id], "replayed command accepted");
    }
}

static uint32_t steps_of_a_full_run(void)
{
    boot();
    phase_a();
    return sim.world.kv.steps;
}

static void test_power_cut_at_every_storage_step(void)
{
    uint32_t steps = steps_of_a_full_run();
    TEST_ASSERT_TRUE(steps > 100);
    for (uint32_t k = 1; k <= steps + 1u; k++) {
        /* A fresh tracker whose storage loses power at step k; boot writes are steps 1 on. */
        boot();
        fl_core_config_t cfg = fake_config(2, false);
        memset(&sim.world.kv, 0, sizeof(sim.world.kv));
        sim.world.kv.cut_at_step = k;
        fl_ports_t ports = fake_ports(&sim.world);
        fl_core_init(&sim.core, &cfg, &ports, sim.now);
        phase_a();
        phase_t a;
        memset(&a, 0, sizeof(a));
        scan(0, &a, NULL);
        phase_b_and_check(&a);
    }
}

static void test_counter_blocks_are_committed_before_use(void)
{
    boot();
    sim_run_for(&sim, 1000);
    uint32_t mark = 0;
    TEST_ASSERT_TRUE(fake_kv_get_u32(&sim.world.kv, FL_KV_UP_MARK, &mark));
    /* 300 command acknowledgments: more than a block. */
    down_count = 0;
    for (uint16_t i = 1; i <= MAX_DOWN; i++) {
        receive_command(i, 10u + i);
        sim_run_for(&sim, 250);
        uint32_t now_mark = 0;
        TEST_ASSERT_TRUE(fake_kv_get_u32(&sim.world.kv, FL_KV_UP_MARK, &now_mark));
        fl_header_t h;
        sim_body(&sim, sim.sent_count - 1u, &h);
        TEST_ASSERT_TRUE(h.counter < now_mark || now_mark == 0);
    }
    TEST_ASSERT_TRUE(sim.world.kv.commits > 2);
}

static void test_new_key_version_resets_state(void)
{
    boot();
    down_count = 0;
    receive_command(1, 500);
    sim_run_for(&sim, 300);
    TEST_ASSERT_EQUAL_STRING("OK", fl_core_message(&sim.core, 0));
    /* Re-provisioned with key_ver 2: counters, event IDs, and windows start over. */
    fl_core_config_t cfg = fake_config(2, false);
    cfg.key_ver = 2;
    cfg.key[0] ^= 0x11u;
    sim_reboot(&sim, &cfg);
    size_t from = sim.sent_count;
    sim_run_for(&sim, 1000);
    fl_header_t h;
    uint8_t plain[FL_BODY_MAX];
    size_t plen;
    TEST_ASSERT_EQUAL_INT(FL_RX_OK, fl_header_parse(sim.sent[from].tx.data,
                                                    sim.sent[from].tx.len, 1, &h));
    TEST_ASSERT_EQUAL_UINT32(1, h.counter);
    TEST_ASSERT_EQUAL_INT(FL_RX_OK, fl_packet_open(cfg.key, sim.sent[from].tx.data,
                                                   sim.sent[from].tx.len, &h, plain, &plen));
    uint32_t kv = 0;
    TEST_ASSERT_TRUE(fake_kv_get_u32(&sim.world.kv, FL_KV_KEY_VER, &kv));
    TEST_ASSERT_EQUAL_UINT32(2, kv);
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    TEST_ASSERT_EQUAL_UINT16(1, sim.core.sos_event.event_id);
    /* A downlink counter below the old window is new under the new key. */
    fl_body_t b = {.type = FL_MSG_EVENT_ACK};
    b.u.event_ack.event_id = 1;
    b.u.event_ack.event_type = FL_MSG_SOS;
    fl_header_t dh = {.version = 1, .type = FL_MSG_EVENT_ACK, .net_id = 1, .src = 0, .dst = 2,
                      .counter = 3, .hop_limit = FL_PACKET_HOP_LIMIT};
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fl_packet_seal(cfg.key, &dh, &b, p);
    sim_rx(&sim, p, len);
    TEST_ASSERT_FALSE(sim.core.sos_event.retrying);
}

static void expect_state_error(const char *needle)
{
    TEST_ASSERT_FALSE(sim.core.can_transmit);
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    sim_run_for(&sim, 120000);
    TEST_ASSERT_EQUAL_size_t(0, sim.sent_count);
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_STATE_ERROR, sim.world.screen.kind);
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "state_error", needle));
}

static void test_newer_stored_key_version_stops_transmission(void)
{
    sim_t *s = &sim;
    memset(s, 0, sizeof(*s));
    fake_world_init(&s->world);
    fake_kv_put_u32(&s->world.kv, FL_KV_KEY_VER, 3);
    fl_core_config_t cfg = fake_config(2, false); /* provisioned key_ver 1 */
    fl_ports_t ports = fake_ports(&s->world);
    fl_core_init(&s->core, &cfg, &ports, 0);
    expect_state_error("newer_key");
}

static void test_unreadable_state_stops_transmission(void)
{
    memset(&sim, 0, sizeof(sim));
    fake_world_init(&sim.world);
    fake_kv_put_u32(&sim.world.kv, FL_KV_KEY_VER, 1);
    fake_kv_put_u32(&sim.world.kv, FL_KV_UP_MARK, 4096);
    sim.world.kv.fail_reads = true;
    fl_core_config_t cfg = fake_config(2, false);
    fl_ports_t ports = fake_ports(&sim.world);
    fl_core_init(&sim.core, &cfg, &ports, 0);
    expect_state_error("unreadable");
}

static void test_failed_block_commit_blocks_transmission_instead_of_reusing(void)
{
    boot();
    sim_run_for(&sim, 1000);
    sim.world.kv.fail_commits = true;
    /* About two uplinks per round, so 300 rounds run past the 256-counter block. */
    for (int i = 0; i < 300; i++) {
        sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
        sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
        sim_run_for(&sim, 100);
    }
    /* The block ran out with the refill failing: sending stops (tx_blocked) rather than using
     * an uncommitted counter. */
    TEST_ASSERT_TRUE(sim.core.stats.tx_blocked > 0);
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "tx_blocked", NULL));
    uint32_t mark = 0;
    TEST_ASSERT_TRUE(fake_kv_get_u32(&sim.world.kv, FL_KV_UP_MARK, &mark));
    for (size_t i = 0; i < sim.sent_count; i++) {
        fl_header_t h;
        sim_body(&sim, i, &h);
        TEST_ASSERT_TRUE(h.counter < mark);
    }
    /* Storage recovers: the background refill succeeds and sending resumes. */
    sim.world.kv.fail_commits = false;
    size_t before = sim.sent_count;
    sim_run_for(&sim, 120000);
    TEST_ASSERT_TRUE(sim.sent_count > before);
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_power_cut_at_every_storage_step, REQ, DEC);
    FL_TEST(test_counter_blocks_are_committed_before_use, REQ, "0008,0037");
    FL_TEST(test_new_key_version_resets_state, REQ, "0007,0008,0011,0037");
    FL_TEST(test_newer_stored_key_version_stops_transmission, REQ, "0007,0037");
    FL_TEST(test_unreadable_state_stops_transmission, REQ, "0037");
    FL_TEST(test_failed_block_commit_blocks_transmission_instead_of_reusing, REQ, "0008,0037");
    return FL_END();
}
