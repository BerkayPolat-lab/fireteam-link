/*
 * P3-R02: the tracker sends encrypted status reports with identity, fix, position, speed,
 * battery, motion mode, and status flags (spec section 3.3; decisions 0002, 0008, 0032, 0035).
 *
 * Each case builds the tracker state through the core's own events (GNSS, battery, IMU, inputs)
 * and checks that the STATUS it sends is byte-identical to a Phase 1 vector: the stored counter
 * mark makes the report use the vector's counter.
 */
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "fakes.h"
#include "fl_test.h"
#include "fl_tracker/store.h"

#define REQ "P3-R02"
#define DEC "0002,0008,0032,0035"

static cJSON *packets;
static sim_t sim;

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

static int64_t field(const cJSON *obj, const char *name)
{
    return (int64_t)cJSON_GetObjectItemCaseSensitive(obj, name)->valuedouble;
}

/* Boots a tracker whose next counter is the vector's, then lets `setup` shape its state. */
static void boot_for(const cJSON *v, bool relay_enabled)
{
    const cJSON *h = cJSON_GetObjectItemCaseSensitive(v, "header");
    fl_core_config_t cfg = fake_config((uint8_t)field(h, "src"), relay_enabled);
    TEST_ASSERT_EQUAL_INT(16, fl_test_unhex(cJSON_GetObjectItemCaseSensitive(v, "key_hex")
                                                ->valuestring, cfg.key, 16));
    memset(&sim, 0, sizeof(sim));
    fake_world_init(&sim.world);
    fake_kv_put_u32(&sim.world.kv, FL_KV_KEY_VER, cfg.key_ver);
    fake_kv_put_u32(&sim.world.kv, FL_KV_UP_MARK, (uint32_t)field(h, "counter"));
    sim.imu_feed = true;
    sim.imu_sample = fake_sample(0, 0, 1000);
    sim.radio_result = FL_TX_DONE_OK;
    fl_ports_t ports = fake_ports(&sim.world);
    fl_core_init(&sim.core, &cfg, &ports, 0);
    sim.next_imu_ms = FL_INPUTS_IMU_PERIOD_MS;
}

static void fix_from(const cJSON *body, bool valid)
{
    fl_core_fix_t fix = {
        .valid = valid,
        .fix_time = (uint32_t)field(body, "fix_time"),
        .lat_e7 = (int32_t)field(body, "lat_e7"),
        .lon_e7 = (int32_t)field(body, "lon_e7"),
        .speed_cms = (uint16_t)field(body, "speed_cms"),
        .hdop_x10 = (uint8_t)field(body, "hdop_x10"),
        .sats = (uint8_t)field(body, "sats"),
    };
    fl_core_fix(&sim.core, sim.now, &fix);
}

/* Runs until the first STATUS and compares it with the vector's bytes. */
static void expect_first_status_is(const cJSON *v)
{
    sim_run_for(&sim, 1000);
    long i = sim_find(&sim, FL_MSG_STATUS, 0);
    TEST_ASSERT_TRUE(i >= 0);
    uint8_t expected[FL_PACKET_MAX_PACKET_LEN];
    int len = fl_test_unhex(cJSON_GetObjectItemCaseSensitive(v, "packet_hex")->valuestring,
                            expected, (int)sizeof(expected));
    TEST_ASSERT_EQUAL_size_t((size_t)len, sim.sent[i].tx.len);
    TEST_ASSERT_EQUAL_HEX8_ARRAY(expected, sim.sent[i].tx.data, (size_t)len);
}

static void test_moving_with_valid_fix_and_relay_enabled(void)
{
    const cJSON *v = vector("status_moving_valid_fix");
    const cJSON *body = cJSON_GetObjectItemCaseSensitive(v, "body");
    boot_for(v, true);
    fix_from(body, true); /* 140 cm/s is above the 70 cm/s moving threshold */
    fl_core_battery(&sim.core, 0, (uint16_t)field(body, "battery_mv"), false);
    expect_first_status_is(v);
}

static void test_no_fix_nothing_set_battery_unavailable(void)
{
    const cJSON *v = vector("status_min_no_fix");
    const cJSON *body = cJSON_GetObjectItemCaseSensitive(v, "body");
    boot_for(v, false);
    fix_from(body, false); /* the receiver reports no fix, HDOP 0, no satellites */
    fl_core_battery(&sim.core, 0, 0, false);
    expect_first_status_is(v);
}

static void test_negative_coordinates_and_low_battery(void)
{
    const cJSON *v = vector("status_negative_coordinates_low_battery");
    const cJSON *body = cJSON_GetObjectItemCaseSensitive(v, "body");
    boot_for(v, false);
    fix_from(body, true);
    fl_core_battery(&sim.core, 0, (uint16_t)field(body, "battery_mv"), true);
    expect_first_status_is(v);
}

static void test_imu_fault_and_unknown_hdop(void)
{
    const cJSON *v = vector("status_imu_fault_unknown_hdop");
    const cJSON *body = cJSON_GetObjectItemCaseSensitive(v, "body");
    boot_for(v, false);
    sim.imu_fail = true;
    for (uint32_t i = 0; i < FL_INPUTS_IMU_FAULT_AFTER_READS; i++) {
        fl_core_imu(&sim.core, 0, NULL);
    }
    TEST_ASSERT_TRUE(fl_core_flags(&sim.core, 0) & FL_FLAG_IMU_FAULT);
    fix_from(body, true);
    fl_core_battery(&sim.core, 0, (uint16_t)field(body, "battery_mv"), false);
    expect_first_status_is(v);
}

/* FIX_VALID is set exactly when fix_time is not 0, through a fix that comes, goes stale, and
 * comes back, and through a receiver that reports no fix. */
static void test_fix_valid_exactly_when_fix_time_set(void)
{
    fl_core_config_t cfg = fake_config(2, true);
    sim_init(&sim, &cfg);
    fl_core_fix_t fix = {.valid = true, .fix_time = 1794787200, .lat_e7 = 1, .lon_e7 = 2,
                         .hdop_x10 = 9, .sats = 7};
    for (int minute = 0; minute < 10; minute++) {
        /* Valid for 2 minutes, then silent (stale), then reported invalid, in turn. */
        for (int s = 0; s < 60; s++) {
            int phase = minute % 3;
            if (phase == 0) {
                fix.valid = true;
                fix.fix_time++;
                fl_core_fix(&sim.core, sim.now, &fix);
            } else if (phase == 2) {
                fl_core_fix_t none = {.valid = false, .hdop_x10 = FL_HDOP_UNKNOWN};
                fl_core_fix(&sim.core, sim.now, &none);
            }
            sim_run_for(&sim, 1000);
        }
    }
    size_t statuses = 0;
    for (size_t i = 0; i < sim.sent_count; i++) {
        if (sim.sent[i].tx.type != FL_MSG_STATUS) {
            continue;
        }
        fl_body_t b = sim_body(&sim, i, NULL);
        TEST_ASSERT_EQUAL_UINT8(FL_MSG_STATUS, b.type);
        bool flag = (b.u.status.flags & FL_FLAG_FIX_VALID) != 0;
        TEST_ASSERT_EQUAL(flag, b.u.status.fix_time != 0);
        if (!flag) {
            TEST_ASSERT_EQUAL_INT32(0, b.u.status.lat_e7);
        }
        statuses++;
    }
    TEST_ASSERT_TRUE(statuses >= 10);
}

static void test_identity_counter_and_hop_fields(void)
{
    fl_core_config_t cfg = fake_config(7, true);
    sim_init(&sim, &cfg);
    sim_run_for(&sim, 5 * 60 * 1000);
    uint32_t last_counter = 0;
    for (size_t i = 0; i < sim.sent_count; i++) {
        fl_header_t h;
        fl_body_t b = sim_body(&sim, i, &h);
        TEST_ASSERT_EQUAL_UINT8(FL_MSG_STATUS, b.type);
        TEST_ASSERT_EQUAL_UINT8(7, h.src);
        TEST_ASSERT_EQUAL_UINT8(FL_PACKET_ADDR_COMMAND_POST, h.dst);
        TEST_ASSERT_EQUAL_UINT8(1, h.net_id);
        TEST_ASSERT_EQUAL_UINT8(0, h.hop_count);
        TEST_ASSERT_EQUAL_UINT8(FL_PACKET_HOP_LIMIT, h.hop_limit);
        TEST_ASSERT_EQUAL_UINT8(7, h.last_hop);
        TEST_ASSERT_TRUE(h.counter > last_counter); /* a new counter for every packet */
        last_counter = h.counter;
        TEST_ASSERT_TRUE(b.u.status.flags & FL_FLAG_RELAY_ENABLED);
    }
}

static void test_not_provisioned_never_transmits(void)
{
    fl_core_config_t cfg = fake_config(2, true);
    cfg.provisioned = false;
    sim_init(&sim, &cfg);
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    sim_run_for(&sim, 120000);
    TEST_ASSERT_EQUAL_size_t(0, sim.sent_count);
    TEST_ASSERT_EQUAL_INT(FL_SCREEN_NOT_PROVISIONED, sim.world.screen.kind);
    cfg = fake_config(254, true); /* outside 1 to 253 */
    sim_init(&sim, &cfg);
    sim_run_for(&sim, 120000);
    TEST_ASSERT_EQUAL_size_t(0, sim.sent_count);
}

int main(void)
{
    char *text = fl_test_read_file("protocol/test-vectors/packets.json");
    packets = cJSON_Parse(text);
    free(text);
    FL_BEGIN();
    FL_TEST(test_moving_with_valid_fix_and_relay_enabled, REQ, DEC);
    FL_TEST(test_no_fix_nothing_set_battery_unavailable, REQ, DEC);
    FL_TEST(test_negative_coordinates_and_low_battery, REQ, DEC);
    FL_TEST(test_imu_fault_and_unknown_hdop, REQ, DEC);
    FL_TEST(test_fix_valid_exactly_when_fix_time_set, REQ, DEC);
    FL_TEST(test_identity_counter_and_hop_fields, REQ, "0002,0008,0010");
    FL_TEST(test_not_provisioned_never_transmits, REQ, "0007");
    cJSON_Delete(packets);
    return FL_END();
}
