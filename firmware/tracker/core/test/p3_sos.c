/*
 * P3-R04: SOS sends immediately and retries with backoff until acknowledged (spec sections 4.6,
 * 8, and 9.3 rows S1 to S6; decisions 0005, 0009, 0011, 0036, 0039).
 */
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "fakes.h"
#include "fl_test.h"
#include "fl_tracker/store.h"

#define REQ "P3-R04"
#define DEC "0005,0011,0036,0039"

static sim_t sim;
static cJSON *packets;
static uint32_t downlink_counter;

static const uint32_t WAITS[] = FL_TIMING_URGENT_WAITS_MS_INIT;

static void boot(void)
{
    fl_core_config_t cfg = fake_config(2, false);
    sim_init(&sim, &cfg);
    sim_run_for(&sim, 2000); /* past the boot report */
    downlink_counter = 100;
}

static void hold_sos(void)
{
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
}

static void send_ack(uint8_t dst, uint16_t event_id, uint8_t event_type, const uint8_t *key,
                     uint32_t counter)
{
    fl_body_t b = {.type = FL_MSG_EVENT_ACK};
    b.u.event_ack.event_id = event_id;
    b.u.event_ack.event_type = event_type;
    fl_header_t h = {.version = 1, .type = FL_MSG_EVENT_ACK, .net_id = 1, .src = 0, .dst = dst,
                     .counter = counter, .hop_limit = FL_PACKET_HOP_LIMIT};
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fl_packet_seal(key, &h, &b, p);
    TEST_ASSERT_TRUE(len > 0);
    sim_rx(&sim, p, len);
}

static void ack(uint16_t event_id, uint8_t event_type)
{
    send_ack(2, event_id, event_type, FAKE_KEY, ++downlink_counter);
}

/* Event ID and attempt of every SOS sent from index `from`. */
static size_t sos_attempts(size_t from, uint64_t *at, uint16_t *ids, uint8_t *attempts,
                           uint32_t *counters, size_t cap)
{
    size_t n = 0;
    for (size_t i = from; i < sim.sent_count && n < cap; i++) {
        if (sim.sent[i].tx.type != FL_MSG_SOS) {
            continue;
        }
        fl_header_t h;
        fl_body_t b = sim_body(&sim, i, &h);
        TEST_ASSERT_EQUAL_UINT8(FL_MSG_SOS, b.type);
        at[n] = sim.sent[i].at_ms;
        ids[n] = b.u.urgent.event_id;
        attempts[n] = b.u.urgent.attempt;
        counters[n] = h.counter;
        n++;
    }
    return n;
}

static void test_sos_transmits_on_the_first_pass_after_the_hold(void)
{
    boot();
    uint64_t pressed = sim.now;
    size_t before = sim.sent_count;
    hold_sos();
    TEST_ASSERT_TRUE(sim.sent_count > before);
    TEST_ASSERT_EQUAL_UINT8(FL_MSG_SOS, sim.sent[before].tx.type);
    TEST_ASSERT_EQUAL_UINT64(pressed, sim.sent[before].at_ms);
    TEST_ASSERT_EQUAL_INT(FL_BUZZ_SOS_CONFIRM, sim.world.last_pattern); /* long tone */
    /* Row S1 also sends a STATUS with SOS_ACTIVE within 500 ms. */
    sim_run_for(&sim, 600);
    long st = -1;
    for (size_t i = before; i < sim.sent_count; i++) {
        if (sim.sent[i].tx.type == FL_MSG_STATUS) {
            st = (long)i;
            break;
        }
    }
    TEST_ASSERT_TRUE(st >= 0);
    TEST_ASSERT_TRUE(sim_body(&sim, (size_t)st, NULL).u.status.flags & FL_FLAG_SOS_ACTIVE);
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "state", "S1,sos,SOS_IDLE,SOS_ACTIVE"));
}

static const cJSON *vector(const char *name)
{
    const cJSON *v;
    cJSON_ArrayForEach(v, cJSON_GetObjectItemCaseSensitive(packets, "positive"))
    {
        if (strcmp(cJSON_GetObjectItemCaseSensitive(v, "name")->valuestring, name) == 0) {
            return v;
        }
    }
    TEST_FAIL_MESSAGE(name);
    return NULL;
}

static int64_t field(const cJSON *o, const char *n)
{
    return (int64_t)cJSON_GetObjectItemCaseSensitive(o, n)->valuedouble;
}

/* The first SOS of a tracker in the vector's state is byte-identical to the vector. */
static void check_sos_vector(const char *name, bool with_fix)
{
    const cJSON *v = vector(name);
    const cJSON *h = cJSON_GetObjectItemCaseSensitive(v, "header");
    const cJSON *body = cJSON_GetObjectItemCaseSensitive(v, "body");
    fl_core_config_t cfg = fake_config((uint8_t)field(h, "src"), false);
    fl_test_unhex(cJSON_GetObjectItemCaseSensitive(v, "key_hex")->valuestring, cfg.key, 16);
    memset(&sim, 0, sizeof(sim));
    fake_world_init(&sim.world);
    fake_kv_put_u32(&sim.world.kv, FL_KV_KEY_VER, 1);
    fake_kv_put_u32(&sim.world.kv, FL_KV_UP_MARK, (uint32_t)field(h, "counter"));
    fake_kv_put_u32(&sim.world.kv, FL_KV_EV_KEY_VER, 1);
    fake_kv_put_u32(&sim.world.kv, FL_KV_EV_MARK, (uint32_t)field(body, "event_id"));
    sim.imu_feed = true;
    sim.imu_sample = fake_sample(0, 0, 1000);
    fl_ports_t ports = fake_ports(&sim.world);
    fl_core_init(&sim.core, &cfg, &ports, 0);
    if (with_fix) {
        fl_core_fix_t fix = {.valid = true, .fix_time = (uint32_t)field(body, "fix_time"),
                             .lat_e7 = (int32_t)field(body, "lat_e7"),
                             .lon_e7 = (int32_t)field(body, "lon_e7"), .hdop_x10 = 9, .sats = 8};
        fl_core_fix(&sim.core, 0, &fix);
    }
    hold_sos(); /* before the boot report, so the SOS takes the first counter */
    uint8_t expected[FL_PACKET_MAX_PACKET_LEN];
    int len = fl_test_unhex(cJSON_GetObjectItemCaseSensitive(v, "packet_hex")->valuestring,
                            expected, (int)sizeof(expected));
    TEST_ASSERT_EQUAL_UINT8(FL_MSG_SOS, sim.sent[0].tx.type);
    TEST_ASSERT_EQUAL_size_t((size_t)len, sim.sent[0].tx.len);
    TEST_ASSERT_EQUAL_HEX8_ARRAY(expected, sim.sent[0].tx.data, (size_t)len);
}

static void test_sos_packets_match_the_vectors(void)
{
    check_sos_vector("sos_typical", true);
    check_sos_vector("sos_min_never_fixed", false);
}

static void test_retry_waits_follow_the_backoff_with_25_percent_jitter(void)
{
    uint64_t low_half = 0, high_half = 0;
    for (int round = 0; round < 10; round++) {
        boot();
        size_t before = sim.sent_count;
        hold_sos();
        sim_run_for(&sim, 120000);
        uint64_t at[32];
        uint16_t ids[32];
        uint8_t attempts[32];
        uint32_t counters[32];
        size_t n = sos_attempts(before, at, ids, attempts, counters, 32);
        TEST_ASSERT_TRUE(n >= 8);
        for (size_t i = 0; i < n; i++) {
            TEST_ASSERT_EQUAL_UINT16(ids[0], ids[i]); /* the same event_id on every attempt */
            TEST_ASSERT_EQUAL_UINT8(i + 1u, attempts[i]);
            if (i == 0) {
                continue;
            }
            TEST_ASSERT_TRUE(counters[i] > counters[i - 1]); /* a new counter every time */
            size_t w = i - 1 < 4 ? i - 1 : 3;
            uint64_t wait = at[i] - at[i - 1];
            TEST_ASSERT_TRUE(wait >= WAITS[w] * 75u / 100u && wait <= WAITS[w] * 125u / 100u);
            if (wait < WAITS[w]) {
                low_half++;
            } else {
                high_half++;
            }
        }
    }
    TEST_ASSERT_TRUE(low_half > 10 && high_half > 10); /* jitter is drawn, not constant */
}

static void test_only_a_matching_event_ack_stops_retries(void)
{
    boot();
    hold_sos();
    uint16_t id = sim.core.sos_event.event_id;
    sim_run_for(&sim, 1000);
    uint8_t wrong_key[16];
    memcpy(wrong_key, FAKE_KEY, 16);
    wrong_key[0] ^= 1u;

    ack((uint16_t)(id + 1u), FL_MSG_SOS);           /* another event_id */
    ack(id, FL_MSG_MAN_DOWN);                       /* another event type */
    send_ack(3, id, FL_MSG_SOS, FAKE_KEY, 500);     /* for another tracker */
    send_ack(2, id, FL_MSG_SOS, wrong_key, 501);    /* bad tag */
    TEST_ASSERT_TRUE(sim.core.sos_event.retrying);
    TEST_ASSERT_EQUAL_UINT32(1, sim.core.stats.rx_rejected[FL_REJECT_AUTH_FAILED]);

    /* A replayed counter: the window already holds counter 101. */
    send_ack(2, id, FL_MSG_SOS, FAKE_KEY, 101);
    TEST_ASSERT_TRUE(sim.core.sos_event.retrying);
    TEST_ASSERT_EQUAL_UINT32(1, sim.core.stats.rx_rejected[FL_REJECT_DUPLICATE]);
    size_t before = sim.sent_count;
    sim_run_for(&sim, 20000);
    TEST_ASSERT_TRUE(sim_count(&sim, FL_MSG_SOS, before) >= 2);

    ack(id, FL_MSG_SOS);
    TEST_ASSERT_FALSE(sim.core.sos_event.retrying);
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "state", "S4,sos"));
    before = sim.sent_count;
    sim_run_for(&sim, 120000);
    TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_SOS, before));
    /* Row S4: the flag stays set. */
    TEST_ASSERT_TRUE(fl_core_flags(&sim.core, sim.now) & FL_FLAG_SOS_ACTIVE);
}

static void test_a_queued_attempt_is_dropped_when_its_ack_arrives_first(void)
{
    boot();
    hold_sos();
    uint16_t id = sim.core.sos_event.event_id;
    /* Attempt 2 is due; the radio is busy with another packet when it is queued. */
    fl_core_tick(&sim.core, sim.core.sos_event.next_attempt_ms);
    sim.now = sim.core.sos_event.next_attempt_ms;
    fl_tx_t busy;
    sim.core.inflight.busy = true; /* the radio holds a packet */
    sim.core.inflight.id = 999;
    TEST_ASSERT_FALSE(fl_core_next_tx(&sim.core, sim.now, &busy));
    fl_core_radio_rx(&sim.core, sim.now, NULL, 0, 0, 0); /* noise: rejected, nothing changes */
    fl_body_t b = {.type = FL_MSG_EVENT_ACK};
    b.u.event_ack.event_id = id;
    b.u.event_ack.event_type = FL_MSG_SOS;
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fake_downlink(2, 200, &b, p);
    fl_core_radio_rx(&sim.core, sim.now, p, len, -700, 20);
    fl_core_tx_done(&sim.core, sim.now, 999, FL_TX_DONE_OK);
    size_t before = sim.sent_count;
    sim_run_for(&sim, 60000);
    TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_SOS, before));
}

static void test_busy_channel_skips_an_attempt_without_shifting_the_schedule(void)
{
    boot();
    sim.radio_result = FL_TX_DONE_BUSY;
    size_t before = sim.sent_count;
    hold_sos();
    sim_run_for(&sim, 40000);
    uint64_t at[16];
    uint16_t ids[16];
    uint8_t attempts[16];
    uint32_t counters[16];
    size_t n = sos_attempts(before, at, ids, attempts, counters, 16);
    TEST_ASSERT_TRUE(n >= 4);
    for (size_t i = 1; i < n; i++) {
        size_t w = i - 1 < 4 ? i - 1 : 3;
        uint64_t wait = at[i] - at[i - 1];
        TEST_ASSERT_TRUE(wait >= WAITS[w] * 75u / 100u && wait <= WAITS[w] * 125u / 100u);
        TEST_ASSERT_EQUAL_UINT8(i + 1u, attempts[i]); /* a skipped attempt still counts */
    }
}

static void test_user_hold_clears_sos_and_reports_at_once(void)
{
    boot();
    hold_sos();
    sim_run_for(&sim, 5000);
    size_t before = sim.sent_count;
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    TEST_ASSERT_EQUAL_INT(FL_SOS_IDLE, sim.core.sos);
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "state", "S6,sos,SOS_ACTIVE,SOS_IDLE"));
    sim_run_for(&sim, 600);
    long st = sim_find(&sim, FL_MSG_STATUS, sim_count(&sim, FL_MSG_STATUS, 0) - 1u);
    TEST_ASSERT_TRUE(st >= (long)before);
    TEST_ASSERT_FALSE(sim_body(&sim, (size_t)st, NULL).u.status.flags & FL_FLAG_SOS_ACTIVE);
    before = sim.sent_count;
    sim_run_for(&sim, 60000);
    TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_SOS, before)); /* retries stopped */
}

static void test_second_hold_continues_the_active_event(void)
{
    boot();
    hold_sos();
    uint16_t id = sim.core.sos_event.event_id;
    sim_run_for(&sim, 3000);
    hold_sos(); /* row S5 */
    TEST_ASSERT_EQUAL_UINT16(id, sim.core.sos_event.event_id);
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "state", "S5,sos"));
    /* After a clear, a new hold is a new event with the next ID. */
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    hold_sos();
    TEST_ASSERT_EQUAL_UINT16(id + 1u, sim.core.sos_event.event_id);
}

static void test_short_press_does_nothing(void)
{
    boot();
    size_t before = sim.sent_count;
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_SHORT); /* row S2 */
    sim_run_for(&sim, 1000);
    TEST_ASSERT_EQUAL_INT(FL_SOS_IDLE, sim.core.sos);
    TEST_ASSERT_EQUAL_size_t(0, sim_count(&sim, FL_MSG_SOS, before));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "state", "S2,sos,SOS_IDLE,SOS_IDLE"));
}

static void test_attempt_saturates_at_255(void)
{
    boot();
    sim.imu_feed = false; /* an hour of retries; the IMU is not needed */
    hold_sos();
    sim_run_for(&sim, 75u * 60u * 1000u);
    size_t n = sim_count(&sim, FL_MSG_SOS, 0);
    TEST_ASSERT_TRUE(n > 260);
    long last = sim_find(&sim, FL_MSG_SOS, n - 1u);
    TEST_ASSERT_EQUAL_UINT8(255, sim_body(&sim, (size_t)last, NULL).u.urgent.attempt);
}

int main(void)
{
    char *text = fl_test_read_file("protocol/test-vectors/packets.json");
    packets = cJSON_Parse(text);
    free(text);
    FL_BEGIN();
    FL_TEST(test_sos_transmits_on_the_first_pass_after_the_hold, REQ, DEC);
    FL_TEST(test_sos_packets_match_the_vectors, REQ, "0002,0008,0011,0035");
    FL_TEST(test_retry_waits_follow_the_backoff_with_25_percent_jitter, REQ, DEC);
    FL_TEST(test_only_a_matching_event_ack_stops_retries, REQ, "0009,0011,0039");
    FL_TEST(test_a_queued_attempt_is_dropped_when_its_ack_arrives_first, REQ, "0005,0036");
    FL_TEST(test_busy_channel_skips_an_attempt_without_shifting_the_schedule, REQ, "0005,0036");
    FL_TEST(test_user_hold_clears_sos_and_reports_at_once, REQ, "0039");
    FL_TEST(test_second_hold_continues_the_active_event, REQ, "0011,0039");
    FL_TEST(test_short_press_does_nothing, REQ, "0039");
    FL_TEST(test_attempt_saturates_at_255, REQ, "0002,0011");
    cJSON_Delete(packets);
    return FL_END();
}
