/*
 * App task and radio task (decisions 0032 and 0036).
 *
 * The app task owns the core. It sleeps on its event queue until the next event or the core's
 * next deadline, hands each event to the core with the monotonic time, ticks it, and offers the
 * radio the next packet whenever the radio is free. The radio task is the only code that calls
 * fl_radio: it sends one packet at a time (channel activity detection included), reports the
 * outcome, and otherwise listens.
 */
#include "app.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "battery.h"
#include "board.h"
#include "buzzer.h"
#include "display.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "evlog.h"
#include "fl/bench_packet.h"
#include "fl_health.h"
#include "fl_radio.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "gnss.h"
#include "imu.h"
#include "inputs.h"
#include "pin_config.h"
#include "records.h"
#include "sdkconfig.h"
#include "state_kv.h"

static const char *TAG = "app";

#define GNSS_POLL_MS 1000u
#define EVENT_QUEUE_LEN 32
/* Longest sleep, so the task watchdog is fed even when nothing is due. */
#define MAX_WAIT_MS 1000u
#define BENCH_LOAD_PERIOD_MS FL_TIMING_STATUS_MOVING_MS

typedef enum { EV_BUTTON, EV_IMU, EV_RX, EV_TX_DONE, EV_BATTERY, EV_CALL } ev_kind_t;

typedef void (*app_call_t)(void *arg, uint64_t now);

typedef struct {
    ev_kind_t kind;
    bool injected;
    union {
        struct {
            fl_input_t input;
            fl_button_event_t event;
        } button;
        struct {
            bool ok;
            fl_imu_sample_t sample;
        } imu;
        struct {
            uint8_t len;
            int16_t rssi;
            int8_t snr;
            /* One byte more than the largest packet, so an oversized one still fails the
             * length check in the core and is logged. */
            uint8_t data[FL_PACKET_MAX_PACKET_LEN + 1];
        } rx;
        struct {
            uint32_t id;
            fl_tx_done_t result;
        } tx;
        struct {
            uint16_t mv;
            bool low;
        } battery;
        struct {
            app_call_t fn;
            void *arg;
            SemaphoreHandle_t done;
        } call;
    } u;
} app_event_t;

typedef struct {
    uint8_t data[FL_RADIO_MAX_PACKET];
    size_t len;
    uint8_t kind;
    uint32_t seq;
} bench_tx_t;

static fl_core_t s_core;
static QueueHandle_t s_events;
static QueueHandle_t s_radio_tx;  /* one fl_tx_t: the core never has two in flight */
static QueueHandle_t s_bench_tx;  /* Phase 2 bench packets, sent only when the radio is idle */
static TaskHandle_t s_app_task;
static TaskHandle_t s_radio_task;
static TaskHandle_t s_health_task;
static bool s_radio_ok;
static volatile bool s_dump_requested;
static volatile app_mode_t s_mode = APP_MODE_IDLE;
static uint32_t s_bench_seq;
static uint32_t s_events_dropped;
static uint32_t s_rx_crc_errors;

/* IMU injection (bench) */
static bool s_injecting;
static bool s_inject_fail;
static fl_imu_sample_t s_inject_sample;
static uint64_t s_inject_next_ms;

static uint64_t now_ms(void)
{
    return (uint64_t)(esp_timer_get_time() / 1000);
}

static void post(const app_event_t *ev)
{
    if (s_events == NULL || xQueueSend(s_events, ev, 0) != pdTRUE) {
        s_events_dropped++;
    }
}

/* ---- Ports ---- */

static uint32_t port_random(void *ctx)
{
    (void)ctx;
    return esp_random();
}

static void port_buzzer(void *ctx, fl_buzz_pattern_t pattern, uint8_t repeats)
{
    (void)ctx;
    buzzer_play(pattern, repeats);
}

static void port_display(void *ctx, const fl_screen_t *screen)
{
    (void)ctx;
    display_show(screen);
}

static void port_log(void *ctx, const char *line, bool urgent)
{
    (void)ctx;
    evlog_write(line, urgent);
}

/* ---- Event sources ---- */

static void on_button(button_id_t button, fl_button_event_t event)
{
    if (event != FL_BUTTON_SHORT && event != FL_BUTTON_HOLD) {
        return; /* press and release edges only matter to the debouncer */
    }
    app_event_t ev = {.kind = EV_BUTTON};
    ev.u.button.input = button == BUTTON_SOS ? FL_INPUT_SOS : FL_INPUT_USER;
    ev.u.button.event = event;
    post(&ev);
}

static void on_imu(const fl_imu_sample_t *sample)
{
    app_event_t ev = {.kind = EV_IMU};
    ev.u.imu.ok = sample != NULL;
    if (sample != NULL) {
        ev.u.imu.sample = *sample;
    }
    post(&ev);
}

/* ---- App task ---- */

static void handle(const app_event_t *ev, uint64_t now)
{
    switch (ev->kind) {
    case EV_BUTTON:
        fl_core_button(&s_core, now, ev->u.button.input, ev->u.button.event);
        break;
    case EV_IMU:
        if (s_injecting && !ev->injected) {
            break; /* the bench is replacing the IMU */
        }
        fl_core_imu(&s_core, now, ev->u.imu.ok ? &ev->u.imu.sample : NULL);
        break;
    case EV_RX:
        fl_core_radio_rx(&s_core, now, ev->u.rx.data, ev->u.rx.len, ev->u.rx.rssi, ev->u.rx.snr);
        break;
    case EV_TX_DONE:
        fl_core_tx_done(&s_core, now, ev->u.tx.id, ev->u.tx.result);
        break;
    case EV_BATTERY:
        fl_core_battery(&s_core, now, ev->u.battery.mv, ev->u.battery.low);
        break;
    case EV_CALL:
        ev->u.call.fn(ev->u.call.arg, now);
        if (ev->u.call.done != NULL) {
            xSemaphoreGive(ev->u.call.done);
        }
        break;
    }
}

static void poll_gnss(uint64_t now)
{
    fl_fix_t fix;
    gnss_get(&fix, NULL);
    const fl_core_fix_t f = {
        .valid = fix.fix_valid && fix.fix_time != 0,
        .fix_time = fix.fix_time,
        .lat_e7 = fix.lat_e7,
        .lon_e7 = fix.lon_e7,
        .speed_cms = fix.speed_cms,
        .hdop_x10 = fix.hdop_x10,
        .sats = fix.sats,
    };
    fl_core_fix(&s_core, now, &f);
}

static void app_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    uint64_t next_gnss = now_ms() + GNSS_POLL_MS;
    app_event_t ev;
    for (;;) {
        esp_task_wdt_reset();
        uint64_t now = now_ms();
        uint64_t due = fl_core_next_deadline(&s_core);
        if (next_gnss < due) {
            due = next_gnss;
        }
        if (s_injecting && s_inject_next_ms < due) {
            due = s_inject_next_ms;
        }
        uint64_t wait = due <= now ? 0 : due - now;
        if (wait > MAX_WAIT_MS) {
            wait = MAX_WAIT_MS;
        }
        if (xQueueReceive(s_events, &ev, pdMS_TO_TICKS(wait)) == pdTRUE) {
            handle(&ev, now_ms());
            /* Drain what else is waiting before ticking, so a burst costs one tick. */
            while (xQueueReceive(s_events, &ev, 0) == pdTRUE) {
                handle(&ev, now_ms());
            }
        }
        now = now_ms();
        if (now >= next_gnss) {
            poll_gnss(now);
            next_gnss = now + GNSS_POLL_MS;
        }
        if (s_injecting && now >= s_inject_next_ms) {
            fl_core_imu(&s_core, now, s_inject_fail ? NULL : &s_inject_sample);
            s_inject_next_ms += FL_INPUTS_IMU_PERIOD_MS;
            if (s_inject_next_ms < now) {
                s_inject_next_ms = now + FL_INPUTS_IMU_PERIOD_MS;
            }
        }
        fl_core_tick(&s_core, now);
        fl_tx_t tx;
        if (s_radio_ok && fl_core_next_tx(&s_core, now, &tx)) {
            if (xQueueSend(s_radio_tx, &tx, 0) != pdTRUE) {
                /* Cannot happen while the core keeps one packet in flight; report it busy. */
                fl_core_tx_done(&s_core, now, tx.id, FL_TX_DONE_ERROR);
            }
        }
    }
}

/* ---- Radio task ---- */

static fl_tx_done_t map_status(fl_radio_tx_status_t st)
{
    switch (st) {
    case FL_RADIO_TX_OK:
        return FL_TX_DONE_OK;
    case FL_RADIO_TX_CHANNEL_BUSY:
        return FL_TX_DONE_BUSY;
    default:
        return FL_TX_DONE_ERROR;
    }
}

static void emit_radio_dump(void)
{
    fl_radio_dump_t d;
    fl_radio_dump(&d);
    records_emit("\"t\":\"radio\",\"frequency_hz\":%lu,\"bandwidth_hz\":%lu,\"spreading_factor\":%u,"
                 "\"coding_rate_denominator\":%u,\"preamble_symbols\":%u,\"sync_word\":%u,"
                 "\"explicit_header\":%d,\"phy_crc\":%d,\"low_data_rate_optimize\":%d,"
                 "\"chip_power_dbm\":%d,\"tcxo_mv\":%u,\"fem\":%u,\"sync_regs\":[%u,%u],"
                 "\"last_tx_len\":%u,\"expected_airtime_ms\":%u,\"measured_airtime_ms\":%u",
                 (unsigned long)d.frequency_hz, (unsigned long)d.bandwidth_hz, d.spreading_factor,
                 d.coding_rate_denominator, d.preamble_symbols, d.sync_word, d.explicit_header,
                 d.phy_crc, d.low_data_rate_optimize, d.chip_power_dbm, d.tcxo_mv, d.fem,
                 d.sync_word_regs[0], d.sync_word_regs[1], d.last_tx_len, d.expected_airtime_ms,
                 d.measured_airtime_ms);
}

static void hex(const uint8_t *data, size_t len, char *out)
{
    static const char DIGITS[] = "0123456789abcdef";
    for (size_t i = 0; i < len; i++) {
        out[2 * i] = DIGITS[data[i] >> 4];
        out[2 * i + 1] = DIGITS[data[i] & 0x0F];
    }
    out[2 * len] = '\0';
}

static void send_bench(const bench_tx_t *b)
{
    uint16_t airtime = 0;
    fl_radio_tx_status_t st = fl_radio_send(b->data, b->len, &airtime);
    if (records_streaming(STREAM_RADIO)) {
        records_emit("\"t\":\"tx\",\"status\":%d,\"kind\":%u,\"seq\":%lu,\"len\":%u,"
                     "\"airtime_ms\":%u,\"measured_ms\":%u,\"ms\":%lu",
                     st, b->kind, (unsigned long)b->seq, (unsigned)b->len, airtime,
                     st == FL_RADIO_TX_OK ? fl_radio_last_measured_ms() : 0,
                     (unsigned long)now_ms());
    }
}

static void radio_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    static fl_radio_rx_t rx;
    static fl_tx_t tx;
    static char rx_hex[2 * FL_RADIO_MAX_PACKET + 1];
    uint64_t next_load = now_ms() + BENCH_LOAD_PERIOD_MS;
    for (;;) {
        esp_task_wdt_reset();
        if (xQueueReceive(s_radio_tx, &tx, 0) == pdTRUE) {
            uint16_t airtime = 0;
            fl_radio_tx_status_t st = fl_radio_send(tx.data, tx.len, &airtime);
            app_event_t ev = {.kind = EV_TX_DONE};
            ev.u.tx.id = tx.id;
            ev.u.tx.result = map_status(st);
            post(&ev);
            continue; /* look for the next protocol packet before anything else */
        }
        bench_tx_t bench;
        if (xQueueReceive(s_bench_tx, &bench, 0) == pdTRUE) {
            send_bench(&bench);
        }
        if (s_dump_requested) {
            s_dump_requested = false;
            emit_radio_dump();
        }
        if (s_mode == APP_MODE_LOAD && now_ms() >= next_load) {
            next_load += BENCH_LOAD_PERIOD_MS;
            app_send_bench_packet(FL_BENCH_KIND_PERIODIC);
        } else if (s_mode != APP_MODE_LOAD) {
            next_load = now_ms() + BENCH_LOAD_PERIOD_MS;
        }
        if (!fl_radio_receive(&rx, 10)) {
            continue;
        }
        if (records_streaming(STREAM_RADIO)) {
            hex(rx.data, rx.len, rx_hex);
            records_emit("\"t\":\"rx\",\"len\":%u,\"rssi_x10\":%d,\"snr_x4\":%d,\"ferr_hz\":%ld,"
                         "\"crc_error\":%d,\"ms\":%lu,\"data\":\"%s\"",
                         (unsigned)rx.len, rx.rssi_dbm_x10, rx.snr_db_x4, (long)rx.freq_err_hz,
                         rx.crc_error, (unsigned long)now_ms(), rx_hex);
        }
        if (rx.crc_error || rx.len == 0) {
            s_rx_crc_errors++;
            continue;
        }
        fl_bench_packet_t bp;
        if (fl_bench_packet_decode(rx.data, rx.len, &bp)) {
            if (s_mode == APP_MODE_ECHO) {
                bench_tx_t echo = {.len = rx.len, .kind = 0};
                memcpy(echo.data, rx.data, rx.len);
                send_bench(&echo);
            }
            continue; /* bench packets are not protocol packets */
        }
        app_event_t ev = {.kind = EV_RX};
        size_t n = rx.len < sizeof(ev.u.rx.data) ? rx.len : sizeof(ev.u.rx.data);
        memcpy(ev.u.rx.data, rx.data, n);
        ev.u.rx.len = (uint8_t)n;
        ev.u.rx.rssi = rx.rssi_dbm_x10;
        ev.u.rx.snr = rx.snr_db_x4;
        post(&ev);
    }
}

/* ---- Health ---- */

void app_emit_health(void)
{
    imu_status_t imu;
    imu_get(&imu);
    battery_reading_t bat;
    battery_last(&bat);
    fl_fix_t fix;
    gnss_get(&fix, NULL);
    fl_radio_stats_t rs = {0};
    if (s_radio_ok) {
        fl_radio_stats(&rs);
    }
    const fl_core_stats_t *cs = &s_core.stats; /* read without a lock: counters only */
    char extra[512];
    snprintf(extra, sizeof(extra),
             "\"board\":\"tracker\",\"mode\":\"%s\",\"i2c_err\":%lu,\"imu_fault\":%d,"
             "\"gnss_err\":%lu,\"fix\":%d,\"bat_mv\":%u,\"adc_err\":%lu,\"radio_ok\":%d,"
             "\"rx_ok\":%lu,\"rx_crc_err\":%lu,\"tx_ok\":%lu,\"tx_failed\":%lu,\"cad_busy\":%lu,"
             "\"radio_err\":%lu,\"core_tx\":%lu,\"core_tx_busy\":%lu,\"core_rx_ok\":%lu,"
             "\"relayed\":%lu,\"tx_blocked\":%lu,\"events_dropped\":%lu,\"log_dropped\":%lu",
             app_mode_name(s_mode), (unsigned long)imu.i2c_errors, imu.fault,
             (unsigned long)gnss_error_count(), fix.fix_valid, bat.mv,
             (unsigned long)bat.adc_errors, s_radio_ok, (unsigned long)rs.rx_ok,
             (unsigned long)rs.rx_crc_errors, (unsigned long)rs.tx_ok,
             (unsigned long)rs.tx_failed, (unsigned long)rs.cad_busy,
             (unsigned long)rs.radio_errors, (unsigned long)cs->tx_packets,
             (unsigned long)cs->tx_busy, (unsigned long)cs->rx_accepted,
             (unsigned long)cs->relayed, (unsigned long)cs->tx_blocked,
             (unsigned long)s_events_dropped, (unsigned long)evlog_dropped());
    char line[1024];
    fl_health_format(line, sizeof(line), extra);
    size_t len = strlen(line);
    if (len >= 2) {
        line[len - 1] = '\0'; /* records_emit adds the braces itself */
        records_emit("%s", line + 1);
    }
}

static void health_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    TickType_t last = xTaskGetTickCount();
    for (;;) {
        for (int i = 0; i < 10; i++) {
            esp_task_wdt_reset();
            vTaskDelayUntil(&last, pdMS_TO_TICKS(FL_HEALTH_PERIOD_MS / 10));
        }
        battery_reading_t bat;
        battery_measure(&bat);
        app_event_t ev = {.kind = EV_BATTERY};
        ev.u.battery.mv = bat.mv;
        ev.u.battery.low = bat.low;
        post(&ev);
        if (records_streaming(STREAM_BATTERY)) {
            battery_emit(&bat);
        }
        if (records_streaming(STREAM_HEALTH)) {
            app_emit_health();
        }
    }
}

/* ---- Start ---- */

esp_err_t app_start(const fl_core_config_t *cfg)
{
    s_events = xQueueCreate(EVENT_QUEUE_LEN, sizeof(app_event_t));
    s_radio_tx = xQueueCreate(1, sizeof(fl_tx_t));
    s_bench_tx = xQueueCreate(8, sizeof(bench_tx_t));
    if (s_events == NULL || s_radio_tx == NULL || s_bench_tx == NULL) {
        return ESP_ERR_NO_MEM;
    }
    fl_ports_t ports = {
        .ctx = NULL,
        .random = port_random,
        .buzzer = port_buzzer,
        .display = port_display,
        .log = port_log,
    };
    esp_err_t kv_err = state_kv_open(&ports.kv); /* a failure makes the core refuse to send */
    fl_core_init(&s_core, cfg, &ports, now_ms());

    const fl_radio_config_t radio = {
        .sck = FL_PIN_LORA_SCK, .miso = FL_PIN_LORA_MISO, .mosi = FL_PIN_LORA_MOSI,
        .nss = FL_PIN_LORA_NSS, .rst = FL_PIN_LORA_RST, .busy = FL_PIN_LORA_BUSY,
        .dio1 = FL_PIN_LORA_DIO1, .tcxo_mv = FL_LORA_TCXO_MV, .fem = FL_FEM_KCT8103L,
        .fem_power = FL_PIN_FEM_POWER, .fem_enable = FL_PIN_FEM_CSD, .fem_tx = FL_PIN_FEM_CTX,
        .chip_power_dbm = CONFIG_FL_RADIO_CHIP_POWER_DBM,
    };
    esp_err_t err = fl_radio_init(&radio);
    s_radio_ok = err == ESP_OK;
    if (!s_radio_ok) {
        records_emit("\"t\":\"error\",\"what\":\"radio\",\"err\":\"%s\"", esp_err_to_name(err));
    }
    if (xTaskCreate(app_task, "app", 6144, NULL, 7, &s_app_task) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    fl_health_watch(s_app_task);
    if (s_radio_ok) {
        if (xTaskCreate(radio_task, "radio", 6144, NULL, 8, &s_radio_task) != pdPASS) {
            return ESP_ERR_NO_MEM;
        }
        fl_health_watch(s_radio_task);
    }
    if (xTaskCreate(health_task, "health", 4096, NULL, 3, &s_health_task) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    fl_health_watch(s_health_task);
    imu_set_listener(on_imu);
    err = inputs_start(on_button);
    if (err != ESP_OK) {
        return err;
    }
    fl_health_watch(inputs_task_handle());
    ESP_LOGI(TAG, "tracker %u running, relay %s, state %s", cfg->dev_id,
             cfg->relay_enabled ? "on" : "off", esp_err_to_name(kv_err));
    return ESP_OK;
}

/* ---- Bench console ---- */

/* Runs `fn` on the app task and waits for it, so the console never races the core. */
static void call(app_call_t fn, void *arg)
{
    app_event_t ev = {.kind = EV_CALL};
    ev.u.call.fn = fn;
    ev.u.call.arg = arg;
    ev.u.call.done = xSemaphoreCreateBinary();
    if (ev.u.call.done == NULL) {
        return;
    }
    if (xQueueSend(s_events, &ev, pdMS_TO_TICKS(1000)) == pdTRUE) {
        xSemaphoreTake(ev.u.call.done, pdMS_TO_TICKS(5000));
    }
    vSemaphoreDelete(ev.u.call.done);
}

void app_button(fl_input_t input, fl_button_event_t event)
{
    app_event_t ev = {.kind = EV_BUTTON, .injected = true};
    ev.u.button.input = input;
    ev.u.button.event = event;
    post(&ev);
}

typedef struct {
    bool on;
    bool fail;
    fl_imu_sample_t sample;
} inject_args_t;

static void do_inject(void *arg, uint64_t now)
{
    const inject_args_t *a = arg;
    if (a->on && !s_injecting) {
        s_inject_next_ms = now + FL_INPUTS_IMU_PERIOD_MS;
    }
    s_injecting = a->on;
    s_inject_fail = a->fail;
    s_inject_sample = a->sample;
}

void app_imu_inject(const fl_imu_sample_t *sample)
{
    inject_args_t a = {.on = true, .fail = sample == NULL};
    if (sample != NULL) {
        a.sample = *sample;
    }
    call(do_inject, &a);
}

void app_imu_inject_once(const fl_imu_sample_t *sample)
{
    app_event_t ev = {.kind = EV_IMU, .injected = true};
    ev.u.imu.ok = true;
    ev.u.imu.sample = *sample;
    post(&ev);
}

void app_imu_live(void)
{
    inject_args_t a = {.on = false};
    call(do_inject, &a);
}

static void do_relay_only(void *arg, uint64_t now)
{
    (void)now;
    fl_core_set_relay_only(&s_core, *(const bool *)arg);
}

void app_set_relay_only(bool on)
{
    call(do_relay_only, &on);
    records_emit("\"t\":\"ok\",\"cmd\":\"relay_only\",\"on\":%d", on);
}

static void do_state(void *arg, uint64_t now)
{
    (void)arg;
    const fl_core_t *c = &s_core;
    size_t queued = 0;
    for (size_t i = 0; i < FL_TXQ_LEN; i++) {
        queued += c->txq[i].used;
    }
    char rejects[160];
    size_t off = 0;
    for (int r = 1; r < FL_REJECT_COUNT && off < sizeof(rejects); r++) {
        off += (size_t)snprintf(&rejects[off], sizeof(rejects) - off, "%s%lu", r > 1 ? "," : "",
                                (unsigned long)c->stats.rx_rejected[r]);
    }
    records_emit(
        "\"t\":\"state\",\"ms\":%llu,\"dev_id\":%u,\"can_transmit\":%d,\"store\":\"%s\","
        "\"sos\":\"%s\",\"man_down\":\"%s\",\"flags\":%u,\"moving\":%d,\"relay_only\":%d,"
        "\"up_next\":%llu,\"up_reserved\":%llu,\"ev_next\":%u,\"ev_reserved\":%u,"
        "\"dl_highest\":%lu,\"cmd_highest\":%lu,\"sos_event\":%u,\"sos_attempt\":%u,"
        "\"sos_retrying\":%d,\"md_event\":%u,\"md_attempt\":%u,\"md_retrying\":%d,"
        "\"queued\":%u,\"inflight\":%d,\"next_status_ms\":%llu,\"injecting\":%d,"
        "\"tx\":%lu,\"tx_busy\":%lu,\"rx_ok\":%lu,\"rx_rejected\":[%s],\"relayed\":%lu,"
        "\"relay_dropped\":%lu,\"tx_blocked\":%lu",
        (unsigned long long)now, c->cfg.dev_id, c->can_transmit,
        fl_store_status_name(c->store.status), c->sos == FL_SOS_ACTIVE ? "SOS_ACTIVE" : "SOS_IDLE",
        fl_md_state_name(c->md), fl_core_flags(c, now), c->moving, c->relay_only,
        (unsigned long long)c->store.up_next, (unsigned long long)c->store.up_reserved,
        c->store.ev_next, c->store.ev_reserved, (unsigned long)c->store.downlink.highest,
        (unsigned long)c->store.commands.highest, c->sos_event.event_id, c->sos_event.attempt,
        c->sos_event.retrying, c->md_event.event_id, c->md_event.attempt, c->md_event.retrying,
        (unsigned)queued, c->inflight.busy,
        (unsigned long long)(c->status_due_ms == UINT64_MAX ? 0 : c->status_due_ms), s_injecting,
        (unsigned long)c->stats.tx_packets, (unsigned long)c->stats.tx_busy,
        (unsigned long)c->stats.rx_accepted, rejects, (unsigned long)c->stats.relayed,
        (unsigned long)c->stats.relay_dropped, (unsigned long)c->stats.tx_blocked);
}

void app_emit_state(void)
{
    call(do_state, NULL);
}

static const char *const MODE_NAMES[] = {"idle", "load", "echo"};

const char *app_mode_name(app_mode_t mode)
{
    return (unsigned)mode < APP_MODE_COUNT ? MODE_NAMES[mode] : "unknown";
}

app_mode_t app_mode_by_name(const char *name)
{
    for (int i = 0; i < APP_MODE_COUNT; i++) {
        if (strcmp(MODE_NAMES[i], name) == 0) {
            return (app_mode_t)i;
        }
    }
    return APP_MODE_COUNT;
}

void app_set_mode(app_mode_t mode)
{
    if (mode < APP_MODE_COUNT) {
        s_mode = mode;
        records_emit("\"t\":\"mode\",\"mode\":\"%s\"", app_mode_name(mode));
    }
}

app_mode_t app_mode(void)
{
    return s_mode;
}

bool app_send_bench_packet(uint8_t kind)
{
    fl_fix_t fix;
    gnss_get(&fix, NULL);
    battery_reading_t bat;
    battery_last(&bat);
    imu_status_t imu;
    imu_get(&imu);
    fl_bench_packet_t p = {
        .sender = s_core.cfg.provisioned ? s_core.cfg.dev_id : board_sender_id(),
        .kind = kind,
        .seq = ++s_bench_seq,
        .uptime_ms = (uint32_t)now_ms(),
        .battery_mv = bat.mv,
        .flags = (uint8_t)((fix.fix_valid ? FL_BENCH_FLAG_FIX_VALID : 0) |
                           (bat.low ? FL_BENCH_FLAG_LOW_BATTERY : 0) |
                           (imu.fault ? FL_BENCH_FLAG_IMU_FAULT : 0)),
        .sats = fix.sats,
        .lat_e7 = fix.lat_e7,
        .lon_e7 = fix.lon_e7,
    };
    bench_tx_t b = {.len = FL_BENCH_PACKET_LEN, .kind = kind, .seq = p.seq};
    fl_bench_packet_encode(&p, b.data);
    return s_bench_tx != NULL && xQueueSend(s_bench_tx, &b, 0) == pdTRUE;
}

void app_request_radio_dump(void)
{
    s_dump_requested = true;
}
