/* Port fakes for the p3_ host suites. */
#include "fakes.h"

#include <stdio.h>
#include <string.h>

const uint8_t FAKE_KEY[FL_PACKET_KEY_LEN] = {0x00, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77,
                                             0x88, 0x99, 0xaa, 0xbb, 0xcc, 0xdd, 0xee, 0xff};

static fake_kv_entry_t *find(fake_kv_entry_t *table, const char *key)
{
    for (int i = 0; i < FAKE_KV_KEYS; i++) {
        if (table[i].used && strcmp(table[i].key, key) == 0) {
            return &table[i];
        }
    }
    return NULL;
}

static fake_kv_entry_t *find_or_add(fake_kv_entry_t *table, const char *key)
{
    fake_kv_entry_t *e = find(table, key);
    for (int i = 0; e == NULL && i < FAKE_KV_KEYS; i++) {
        if (!table[i].used) {
            e = &table[i];
            memset(e, 0, sizeof(*e));
            e->used = true;
            snprintf(e->key, sizeof(e->key), "%s", key);
        }
    }
    return e;
}

/* One storage step: returns false when power is (or now goes) off. */
static bool step(fake_kv_t *kv)
{
    if (kv->power_cut) {
        return false;
    }
    kv->steps++;
    if (kv->cut_at_step != 0 && kv->steps == kv->cut_at_step) {
        kv->power_cut = true;
        memset(kv->staged, 0, sizeof(kv->staged));
        return false;
    }
    return true;
}

static fl_kv_result_t kv_get(void *ctx, const char *key, void *out, size_t len)
{
    fake_kv_t *kv = &((fake_world_t *)ctx)->kv;
    if (kv->power_cut || kv->fail_reads) {
        return FL_KV_ERROR;
    }
    fake_kv_entry_t *e = find(kv->staged, key);
    if (e == NULL) {
        e = find(kv->durable, key);
    }
    if (e == NULL) {
        return FL_KV_NOT_FOUND;
    }
    if (e->len != len) {
        return FL_KV_ERROR;
    }
    memcpy(out, e->value, len);
    return FL_KV_OK;
}

static bool kv_set(void *ctx, const char *key, const void *data, size_t len)
{
    fake_kv_t *kv = &((fake_world_t *)ctx)->kv;
    if (len > FAKE_KV_VALUE || !step(kv)) {
        return false;
    }
    fake_kv_entry_t *e = find_or_add(kv->staged, key);
    if (e == NULL) {
        return false;
    }
    memcpy(e->value, data, len);
    e->len = len;
    return true;
}

static bool kv_commit(void *ctx)
{
    fake_kv_t *kv = &((fake_world_t *)ctx)->kv;
    if (!step(kv) || kv->fail_commits) {
        return false;
    }
    for (int i = 0; i < FAKE_KV_KEYS; i++) {
        if (kv->staged[i].used) {
            fake_kv_entry_t *e = find_or_add(kv->durable, kv->staged[i].key);
            memcpy(e->value, kv->staged[i].value, kv->staged[i].len);
            e->len = kv->staged[i].len;
        }
    }
    memset(kv->staged, 0, sizeof(kv->staged));
    kv->commits++;
    return true;
}

void fake_kv_reboot(fake_kv_t *kv)
{
    memset(kv->staged, 0, sizeof(kv->staged));
    kv->power_cut = false;
    kv->cut_at_step = 0;
    kv->steps = 0;
}

void fake_kv_put_u32(fake_kv_t *kv, const char *key, uint32_t v)
{
    fake_kv_entry_t *e = find_or_add(kv->durable, key);
    const uint8_t b[4] = {(uint8_t)v, (uint8_t)(v >> 8), (uint8_t)(v >> 16), (uint8_t)(v >> 24)};
    memcpy(e->value, b, 4);
    e->len = 4;
}

bool fake_kv_get_u32(const fake_kv_t *kv, const char *key, uint32_t *out)
{
    for (int i = 0; i < FAKE_KV_KEYS; i++) {
        const fake_kv_entry_t *e = &kv->durable[i];
        if (e->used && strcmp(e->key, key) == 0 && e->len == 4) {
            *out = (uint32_t)e->value[0] | ((uint32_t)e->value[1] << 8) |
                   ((uint32_t)e->value[2] << 16) | ((uint32_t)e->value[3] << 24);
            return true;
        }
    }
    return false;
}

static uint32_t fake_random(void *ctx)
{
    fake_world_t *w = ctx;
    w->random_calls++;
    if (w->script_pos < w->script_len) {
        return w->script[w->script_pos++];
    }
    w->lcg = w->lcg * 6364136223846793005ull + 1442695040888963407ull;
    return (uint32_t)(w->lcg >> 32);
}

void fake_random_script(fake_world_t *w, const uint32_t *words, size_t n)
{
    w->script_len = 0;
    w->script_pos = 0;
    for (size_t i = 0; i < n && i < 64; i++) {
        w->script[w->script_len++] = words[i];
    }
}

static void fake_buzzer(void *ctx, fl_buzz_pattern_t pattern, uint8_t repeats)
{
    fake_world_t *w = ctx;
    w->last_pattern = (int)pattern;
    w->last_repeats = repeats;
    w->buzz_calls++;
    if ((unsigned)pattern <= FL_BUZZ_COUNT) {
        w->buzz_count[pattern]++;
    }
}

static void fake_display(void *ctx, const fl_screen_t *screen)
{
    fake_world_t *w = ctx;
    w->screen = *screen;
    w->display_calls++;
}

static void fake_log(void *ctx, const char *line, bool urgent)
{
    fake_world_t *w = ctx;
    if (w->line_count < FAKE_LOG_LINES) {
        snprintf(w->lines[w->line_count], FAKE_LOG_LINE, "%s", line);
        w->urgent[w->line_count] = urgent;
        w->line_count++;
    }
}

void fake_world_init(fake_world_t *w)
{
    memset(w, 0, sizeof(*w));
    w->lcg = 0x243F6A8885A308D3ull;
    w->last_pattern = -1;
}

fl_ports_t fake_ports(fake_world_t *w)
{
    fl_ports_t p = {
        .ctx = w,
        .random = fake_random,
        .kv = {.ctx = w, .get = kv_get, .set = kv_set, .commit = kv_commit},
        .buzzer = fake_buzzer,
        .display = fake_display,
        .log = fake_log,
    };
    return p;
}

/* The fifth comma-separated field of a log line. */
static bool kind_is(const char *line, const char *kind)
{
    const char *p = line;
    for (int i = 0; i < 4 && p != NULL; i++) {
        p = strchr(p, ',');
        if (p != NULL) {
            p++;
        }
    }
    if (p == NULL) {
        return false;
    }
    size_t n = strlen(kind);
    return strncmp(p, kind, n) == 0 && (p[n] == ',' || p[n] == '\0');
}

size_t fake_log_count(const fake_world_t *w, const char *kind, const char *needle)
{
    size_t n = 0;
    for (size_t i = 0; i < w->line_count; i++) {
        if (kind_is(w->lines[i], kind) && (needle == NULL || strstr(w->lines[i], needle))) {
            n++;
        }
    }
    return n;
}

const char *fake_log_last(const fake_world_t *w, const char *kind, const char *needle)
{
    for (size_t i = w->line_count; i > 0; i--) {
        if (kind_is(w->lines[i - 1], kind) &&
            (needle == NULL || strstr(w->lines[i - 1], needle))) {
            return w->lines[i - 1];
        }
    }
    return NULL;
}

void fake_log_clear(fake_world_t *w)
{
    w->line_count = 0;
}

fl_core_config_t fake_config(uint8_t dev_id, bool relay_enabled)
{
    fl_core_config_t cfg = {
        .provisioned = true,
        .net_id = 1,
        .dev_id = dev_id,
        .key_ver = 1,
        .relay_enabled = relay_enabled,
        .boot_id = 0xB0071D00u,
        .fw_version = "0.3.0",
        .reset_reason = "poweron",
    };
    memcpy(cfg.key, FAKE_KEY, sizeof(cfg.key));
    return cfg;
}

size_t fake_downlink(uint8_t dst, uint32_t counter, const fl_body_t *body, uint8_t *out)
{
    fl_header_t h = {
        .version = FL_PACKET_PROTOCOL_VERSION,
        .type = body->type,
        .net_id = 1,
        .src = FL_PACKET_ADDR_COMMAND_POST,
        .dst = dst,
        .counter = counter,
        .hop_count = 0,
        .hop_limit = FL_PACKET_HOP_LIMIT,
        .last_hop = FL_PACKET_ADDR_COMMAND_POST,
    };
    return fl_packet_seal(FAKE_KEY, &h, body, out);
}

fl_rx_result_t fake_open_uplink(const uint8_t *packet, size_t len, fl_header_t *h, fl_body_t *b)
{
    fl_rx_result_t r = fl_header_parse(packet, len, 1, h);
    if (r != FL_RX_OK) {
        return r;
    }
    uint8_t pt[FL_BODY_MAX];
    size_t plen = 0;
    r = fl_packet_open(FAKE_KEY, packet, len, h, pt, &plen);
    if (r != FL_RX_OK) {
        return r;
    }
    return fl_body_decode(h->type, pt, plen, b);
}

fl_imu_sample_t fake_sample(int32_t ax, int32_t ay, int32_t az)
{
    fl_imu_sample_t s;
    memset(&s, 0, sizeof(s));
    s.accel_mg[0] = ax;
    s.accel_mg[1] = ay;
    s.accel_mg[2] = az;
    return s;
}

/* ---- Simulator ---- */

void sim_init(sim_t *s, const fl_core_config_t *cfg)
{
    memset(s, 0, sizeof(*s));
    fake_world_init(&s->world);
    s->imu_feed = true;
    s->imu_sample = fake_sample(0, 0, 1000);
    s->radio_result = FL_TX_DONE_OK;
    fl_ports_t ports = fake_ports(&s->world);
    fl_core_init(&s->core, cfg, &ports, 0);
    s->next_imu_ms = FL_INPUTS_IMU_PERIOD_MS;
}

void sim_reboot(sim_t *s, const fl_core_config_t *cfg)
{
    fake_kv_reboot(&s->world.kv);
    fl_ports_t ports = fake_ports(&s->world);
    fl_core_init(&s->core, cfg, &ports, s->now);
    s->next_imu_ms = s->now + FL_INPUTS_IMU_PERIOD_MS;
}

void sim_pump(sim_t *s)
{
    fl_core_tick(&s->core, s->now);
    fl_tx_t tx;
    while (fl_core_next_tx(&s->core, s->now, &tx)) {
        if (s->sent_count < SIM_SENT_MAX) {
            s->sent[s->sent_count].at_ms = s->now;
            s->sent[s->sent_count].tx = tx;
            s->sent_count++;
        }
        fl_core_tx_done(&s->core, s->now, tx.id, s->radio_result);
        fl_core_tick(&s->core, s->now);
    }
}

void sim_run_until(sim_t *s, uint64_t until)
{
    sim_pump(s);
    while (s->now < until) {
        uint64_t next = fl_core_next_deadline(&s->core);
        if (next <= s->now) {
            next = s->now + 1u;
        }
        if (s->imu_feed && s->next_imu_ms < next) {
            next = s->next_imu_ms;
        }
        if (next > until) {
            next = until;
        }
        s->now = next;
        if (s->imu_feed && s->now == s->next_imu_ms) {
            const fl_imu_sample_t *sample = &s->imu_sample;
            if (s->imu_alternate && (s->imu_count & 1u)) {
                sample = &s->imu_alt;
            }
            s->imu_count++;
            fl_core_imu(&s->core, s->now, s->imu_fail ? NULL : sample);
            s->next_imu_ms += FL_INPUTS_IMU_PERIOD_MS;
        }
        sim_pump(s);
    }
}

void sim_run_for(sim_t *s, uint64_t ms)
{
    sim_run_until(s, s->now + ms);
}

void sim_button(sim_t *s, fl_input_t input, fl_button_event_t event)
{
    fl_core_button(&s->core, s->now, input, event);
    sim_pump(s);
}

void sim_rx(sim_t *s, const uint8_t *packet, size_t len)
{
    fl_core_radio_rx(&s->core, s->now, packet, len, -700, 20);
    sim_pump(s);
}

size_t sim_count(const sim_t *s, uint8_t type, size_t from)
{
    size_t n = 0;
    for (size_t i = from; i < s->sent_count; i++) {
        n += type == 0 || s->sent[i].tx.type == type;
    }
    return n;
}

long sim_find(const sim_t *s, uint8_t type, size_t nth)
{
    for (size_t i = 0; i < s->sent_count; i++) {
        if (s->sent[i].tx.type == type && s->sent[i].tx.cls != FL_TXC_RELAY) {
            if (nth == 0) {
                return (long)i;
            }
            nth--;
        }
    }
    return -1;
}

fl_body_t sim_body(const sim_t *s, size_t index, fl_header_t *h)
{
    fl_body_t b;
    memset(&b, 0, sizeof(b));
    fl_header_t local;
    fl_rx_result_t r = fake_open_uplink(s->sent[index].tx.data, s->sent[index].tx.len,
                                        h != NULL ? h : &local, &b);
    if (r != FL_RX_OK) {
        b.type = 0;
    }
    return b;
}

/* ---- IMU traces ---- */

void sim_feed(sim_t *s, const fl_imu_sample_t *sample, uint32_t n)
{
    for (uint32_t i = 0; i < n; i++) {
        s->now += FL_INPUTS_IMU_PERIOD_MS;
        fl_core_imu(&s->core, s->now, sample);
        sim_pump(s);
    }
}

void sim_upright(sim_t *s, uint32_t n)
{
    fl_imu_sample_t up = fake_sample(0, 0, 1000);
    sim_feed(s, &up, n);
}

void sim_lying(sim_t *s, uint32_t n)
{
    fl_imu_sample_t side = fake_sample(1000, 0, 0);
    sim_feed(s, &side, n);
}

void sim_impact(sim_t *s, int32_t mg)
{
    /* Equal parts on x and z: magnitude mg, about 45 degrees between the two postures. */
    int32_t part = (int32_t)((int64_t)mg * 7072 / 10000) + 1;
    fl_imu_sample_t hit = fake_sample(part, 0, part);
    sim_feed(s, &hit, 1);
}

void sim_fall(sim_t *s)
{
    sim_impact(s, 3200);
    sim_lying(s, FL_MD_ORIENTATION_SAMPLES);
}
