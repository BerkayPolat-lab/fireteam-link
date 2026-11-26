/*
 * Wireless Tracker V2 bring-up firmware (Phase 2, docs/phase2-hardware-bringup-plan.md).
 *
 * Runs every peripheral at once, as the Phase 2 gate run needs, and exposes them through the
 * bench console (console.c). The radio sends plain bench packets (fl/bench_packet.h); the
 * encrypted protocol arrives in Phase 3.
 */
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

#include "app.h"
#include "battery.h"
#include "board.h"
#include "buzzer.h"
#include "console.h"
#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "fl/bench_packet.h"
#include "fl/constants.h"
#include "fl_health.h"
#include "fl_radio.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "gnss.h"
#include "imu.h"
#include "inputs.h"
#include "nvs_flash.h"
#include "pin_config.h"
#include "records.h"
#include "sdkconfig.h"

static const char *TAG = "tracker";

/* The field load of the battery-life milestone: a packet every 10 s, continuous receive, GNSS
 * on, and the display backlight on for 30 s every 10 minutes (decision 0026). */
#define LOAD_PERIOD_MS FL_TIMING_STATUS_MOVING_MS
#define BACKLIGHT_ON_MS FL_INPUTS_MESSAGE_DISPLAY_MS
#define BACKLIGHT_EVERY_MS (10u * 60u * 1000u)

typedef struct {
    uint8_t data[FL_RADIO_MAX_PACKET];
    size_t len;
    uint8_t kind; /* FL_BENCH_KIND_*, or 0 for an echo */
    uint32_t seq;
} tx_request_t;

static QueueHandle_t s_tx_queue;
static volatile app_mode_t s_mode = APP_MODE_LOAD;
static uint32_t s_seq;
static uint8_t s_sender;
static TaskHandle_t s_radio_task;
static TaskHandle_t s_health_task;
static bool s_radio_ok;
static volatile bool s_dump_requested;

static uint32_t now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

static const char *const MODE_NAMES[] = {"load", "echo", "idle"};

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
        board_backlight(false);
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
        .sender = s_sender,
        .kind = kind,
        .seq = ++s_seq,
        .uptime_ms = now_ms(),
        .battery_mv = bat.mv,
        .flags = (uint8_t)((fix.fix_valid ? FL_BENCH_FLAG_FIX_VALID : 0) |
                           (bat.low ? FL_BENCH_FLAG_LOW_BATTERY : 0) |
                           (imu.fault ? FL_BENCH_FLAG_IMU_FAULT : 0)),
        .sats = fix.sats,
        .lat_e7 = fix.lat_e7,
        .lon_e7 = fix.lon_e7,
    };
    tx_request_t req = {.len = FL_BENCH_PACKET_LEN, .kind = kind, .seq = p.seq};
    fl_bench_packet_encode(&p, req.data);
    return xQueueSend(s_tx_queue, &req, 0) == pdTRUE;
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

static void transmit(const tx_request_t *req)
{
    uint16_t airtime = 0;
    fl_radio_tx_status_t status = fl_radio_send(req->data, req->len, &airtime);
    if (records_streaming(STREAM_RADIO)) {
        records_emit("\"t\":\"tx\",\"status\":%d,\"kind\":%u,\"seq\":%lu,\"len\":%u,"
                     "\"airtime_ms\":%u,\"measured_ms\":%u,\"ms\":%lu",
                     status, req->kind, (unsigned long)req->seq, (unsigned)req->len, airtime,
                     status == FL_RADIO_TX_OK ? fl_radio_last_measured_ms() : 0,
                     (unsigned long)now_ms());
    }
}

void app_request_radio_dump(void)
{
    s_dump_requested = true;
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

static void radio_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    static fl_radio_rx_t rx;
    static char rx_hex[2 * FL_RADIO_MAX_PACKET + 1];
    uint32_t next_load = now_ms() + LOAD_PERIOD_MS;
    uint32_t next_backlight = now_ms() + BACKLIGHT_EVERY_MS;
    bool backlight_on = false;
    uint32_t backlight_off_at = 0;
    for (;;) {
        esp_task_wdt_reset();
        tx_request_t req;
        while (xQueueReceive(s_tx_queue, &req, 0) == pdTRUE) {
            transmit(&req);
        }
        if (s_dump_requested) {
            s_dump_requested = false;
            emit_radio_dump();
        }
        if (fl_radio_receive(&rx, 20)) {
            if (records_streaming(STREAM_RADIO)) {
                hex(rx.data, rx.len, rx_hex);
                records_emit("\"t\":\"rx\",\"len\":%u,\"rssi_x10\":%d,\"snr_x4\":%d,"
                             "\"ferr_hz\":%ld,\"crc_error\":%d,\"ms\":%lu,\"data\":\"%s\"",
                             (unsigned)rx.len, rx.rssi_dbm_x10, rx.snr_db_x4,
                             (long)rx.freq_err_hz, rx.crc_error, (unsigned long)now_ms(), rx_hex);
            }
            if (s_mode == APP_MODE_ECHO && !rx.crc_error && rx.len > 0) {
                tx_request_t echo = {.len = rx.len, .kind = 0};
                memcpy(echo.data, rx.data, rx.len);
                transmit(&echo);
            }
        }
        uint32_t now = now_ms();
        if (s_mode == APP_MODE_LOAD) {
            if ((int32_t)(now - next_load) >= 0) {
                next_load += LOAD_PERIOD_MS;
                app_send_bench_packet(FL_BENCH_KIND_PERIODIC);
            }
            if (!backlight_on && (int32_t)(now - next_backlight) >= 0) {
                next_backlight += BACKLIGHT_EVERY_MS;
                backlight_on = true;
                backlight_off_at = now + BACKLIGHT_ON_MS;
                board_backlight(true);
            }
        } else {
            next_load = now + LOAD_PERIOD_MS;
        }
        if (backlight_on && ((int32_t)(now - backlight_off_at) >= 0 || s_mode != APP_MODE_LOAD)) {
            backlight_on = false;
            board_backlight(false);
        }
    }
}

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
    char extra[320];
    snprintf(extra, sizeof(extra),
             "\"board\":\"tracker\",\"mode\":\"%s\",\"i2c_err\":%lu,\"imu_fault\":%d,"
             "\"gnss_err\":%lu,\"fix\":%d,\"bat_mv\":%u,\"adc_err\":%lu,\"radio_ok\":%d,"
             "\"rx_ok\":%lu,\"rx_crc_err\":%lu,\"tx_ok\":%lu,\"tx_failed\":%lu,\"cad_busy\":%lu,"
             "\"radio_err\":%lu",
             app_mode_name(s_mode), (unsigned long)imu.i2c_errors, imu.fault,
             (unsigned long)gnss_error_count(), fix.fix_valid, bat.mv,
             (unsigned long)bat.adc_errors, s_radio_ok, (unsigned long)rs.rx_ok,
             (unsigned long)rs.rx_crc_errors, (unsigned long)rs.tx_ok,
             (unsigned long)rs.tx_failed, (unsigned long)rs.cad_busy,
             (unsigned long)rs.radio_errors);
    char line[768];
    fl_health_format(line, sizeof(line), extra);
    /* fl_health_format writes a whole JSON object; records_emit adds the braces itself. */
    size_t len = strlen(line);
    if (len >= 2) {
        line[len - 1] = '\0';
        records_emit("%s", line + 1);
    }
}

static void health_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    TickType_t last = xTaskGetTickCount();
    for (;;) {
        /* The battery is measured on the health period so its record lines up with it. */
        for (int i = 0; i < 10; i++) {
            esp_task_wdt_reset();
            vTaskDelayUntil(&last, pdMS_TO_TICKS(FL_HEALTH_PERIOD_MS / 10));
        }
        battery_reading_t bat;
        battery_measure(&bat);
        if (records_streaming(STREAM_BATTERY)) {
            battery_emit(&bat);
        }
        if (records_streaming(STREAM_HEALTH)) {
            app_emit_health();
        }
    }
}

static void on_button(button_id_t button, fl_button_event_t event)
{
    /* Audible confirmation so a bench operator can check inputs and buzzer together. */
    if (button == BUTTON_SOS && event == FL_BUTTON_HOLD) {
        buzzer_play(FL_BUZZ_SOS_CONFIRM, 1);
    } else if (button == BUTTON_USER && event == FL_BUTTON_SHORT) {
        buzzer_play(FL_BUZZ_MESSAGE, 1);
    } else if (button == BUTTON_USER && event == FL_BUTTON_HOLD) {
        buzzer_play(FL_BUZZ_ERROR, 1);
    }
}

static void check(esp_err_t err, const char *what)
{
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "%s failed: %s", what, esp_err_to_name(err));
        records_emit("\"t\":\"error\",\"what\":\"%s\",\"err\":\"%s\"", what, esp_err_to_name(err));
    }
}

void app_main(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        err = nvs_flash_init();
    }
    records_init();
    check(err, "nvs");
    board_init();
    s_sender = board_sender_id();
    const esp_app_desc_t *app = esp_app_get_description();
    records_emit("\"t\":\"boot\",\"board\":\"tracker\",\"fw\":\"%s\",\"idf\":\"%s\",\"reset\":\"%s\","
                 "\"sender\":%u,\"chip_power_dbm\":%d",
                 app->version, app->idf_ver, fl_health_reset_reason(), s_sender,
                 CONFIG_FL_RADIO_CHIP_POWER_DBM);

    s_tx_queue = xQueueCreate(8, sizeof(tx_request_t));
    const fl_radio_config_t radio = {
        .sck = FL_PIN_LORA_SCK, .miso = FL_PIN_LORA_MISO, .mosi = FL_PIN_LORA_MOSI,
        .nss = FL_PIN_LORA_NSS, .rst = FL_PIN_LORA_RST, .busy = FL_PIN_LORA_BUSY,
        .dio1 = FL_PIN_LORA_DIO1, .tcxo_mv = FL_LORA_TCXO_MV, .fem = FL_FEM_KCT8103L,
        .fem_power = FL_PIN_FEM_POWER, .fem_enable = FL_PIN_FEM_CSD, .fem_tx = FL_PIN_FEM_CTX,
        .chip_power_dbm = CONFIG_FL_RADIO_CHIP_POWER_DBM,
    };
    err = fl_radio_init(&radio);
    check(err, "radio");
    s_radio_ok = err == ESP_OK;
    if (s_radio_ok) {
        xTaskCreate(radio_task, "radio", 6144, NULL, 8, &s_radio_task);
        fl_health_watch(s_radio_task);
    }

    check(buzzer_start(), "buzzer");
    check(battery_init(), "battery");
    check(gnss_start(), "gnss");
    check(imu_start(), "imu");
    check(inputs_start(on_button), "inputs");
    xTaskCreate(health_task, "health", 4096, NULL, 3, &s_health_task);
    fl_health_watch(gnss_task_handle());
    fl_health_watch(imu_task_handle());
    fl_health_watch(inputs_task_handle());
    fl_health_watch(s_health_task);
    check(console_start(), "console");
    ESP_LOGI(TAG, "bring-up firmware running in %s mode", app_mode_name(s_mode));
}
