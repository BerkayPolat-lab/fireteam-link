/*
 * WiFi LoRa 32 V4 gateway: a transparent framed radio modem on native USB (spec section 6,
 * decisions 0003 and 0029).
 *
 * Frames from the Pi arrive on the USB Serial/JTAG port, RADIO_TX packets go out over the radio
 * and are answered with TX_RESULT, and every received packet goes back as RADIO_RX. Nothing else
 * ever writes to the USB port: the console is on UART0 and every log line goes out as a LOG frame.
 */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/usb_serial_jtag.h"
#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "fl/constants.h"
#include "fl/framing.h"
#include "fl_health.h"
#include "fl_radio.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "pin_config.h"
#include "sdkconfig.h"

static const char *TAG = "gateway";

#define FW_MAJOR 0
#define FW_MINOR 2
#define FW_PATCH 0
#define OUT_QUEUE_LEN 24
#define USB_WRITE_TIMEOUT pdMS_TO_TICKS(50)

#if CONFIG_FL_GATEWAY_V4_2
#define GATEWAY_REVISION "V4.2"
#else
#define GATEWAY_REVISION "V4.3"
#endif

typedef struct {
    uint8_t type;
    uint16_t len;
    uint8_t payload[FL_FRAMING_MAX_PAYLOAD];
} out_frame_t;

typedef struct {
    uint16_t tx_ref;
    uint16_t len;
    uint8_t packet[FL_PACKET_MAX_PACKET_LEN];
} tx_job_t;

static QueueHandle_t s_out;    /* frames to the Pi, written only by the writer task */
static QueueHandle_t s_tx;     /* RADIO_TX jobs, at most FL_FRAMING_TX_QUEUE_LEN */
static uint32_t s_boot_id;
static volatile uint32_t s_serial_errors; /* dropped or failed USB writes, bad frames from the Pi */
static volatile uint32_t s_tx_not_sent;   /* TX_RESULT other than OK */
static volatile bool s_dump_requested;
static fl_frame_decoder_t s_decoder;
static TaskHandle_t s_tasks[4];

static void put16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v)
{
    for (int i = 0; i < 4; i++) {
        p[i] = (uint8_t)(v >> (8 * i));
    }
}

/* Queues a frame for the Pi; never blocks, so it is safe from the log hook. */
static bool send_frame(uint8_t type, const uint8_t *payload, size_t len)
{
    if (len > FL_FRAMING_MAX_PAYLOAD) {
        return false;
    }
    out_frame_t f = {.type = type, .len = (uint16_t)len};
    if (len > 0) {
        memcpy(f.payload, payload, len);
    }
    if (xQueueSend(s_out, &f, 0) != pdTRUE) {
        s_serial_errors++;
        return false;
    }
    return true;
}

static void send_hello(void)
{
    uint8_t p[8];
    put32(p, s_boot_id);
    p[4] = FW_MAJOR;
    p[5] = FW_MINOR;
    p[6] = FW_PATCH;
    p[7] = FL_RADIO_PROFILE_ID;
    send_frame(FL_FRAME_TYPES_HELLO, p, sizeof(p));
}

static void send_tx_result(uint16_t tx_ref, uint8_t status, uint16_t airtime_ms)
{
    uint8_t p[5];
    put16(p, tx_ref);
    p[2] = status;
    put16(&p[3], airtime_ms);
    send_frame(FL_FRAME_TYPES_TX_RESULT, p, sizeof(p));
    if (status != FL_TX_STATUS_OK) {
        s_tx_not_sent++;
    }
}

/* Every ESP_LOGx line becomes a LOG frame (spec section 6.3). */
static int log_to_frame(const char *fmt, va_list args)
{
    char text[FL_FRAMING_MAX_PAYLOAD + 1];
    int n = vsnprintf(text, sizeof(text), fmt, args);
    if (n <= 0) {
        return n;
    }
    size_t len = strnlen(text, FL_FRAMING_MAX_PAYLOAD);
    while (len > 0 && (text[len - 1] == '\n' || text[len - 1] == '\r')) {
        len--;
    }
    if (len > 0) {
        send_frame(FL_FRAME_TYPES_LOG, (const uint8_t *)text, len);
    }
    return n;
}

/* Machine-readable records for the bench scripts travel inside LOG frames, as "@{...}". */
static void send_record(const char *fmt, ...)
{
    char text[FL_FRAMING_MAX_PAYLOAD + 1];
    text[0] = '@';
    text[1] = '{';
    va_list args;
    va_start(args, fmt);
    int n = vsnprintf(text + 2, sizeof(text) - 3, fmt, args);
    va_end(args);
    if (n < 0 || (size_t)n >= sizeof(text) - 3) {
        s_serial_errors++;
        return;
    }
    size_t len = strnlen(text, sizeof(text) - 2);
    text[len++] = '}';
    send_frame(FL_FRAME_TYPES_LOG, (const uint8_t *)text, len);
}

static void writer_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    static uint8_t encoded[FL_FRAMING_MAX_ENCODED];
    uint8_t seq = 0;
    bool was_connected = usb_serial_jtag_is_connected();
    out_frame_t f;
    for (;;) {
        esp_task_wdt_reset();
        bool connected = usb_serial_jtag_is_connected();
        if (connected && !was_connected) {
            send_hello(); /* the Pi may have missed everything while unplugged */
        }
        was_connected = connected;
        if (xQueueReceive(s_out, &f, pdMS_TO_TICKS(100)) != pdTRUE) {
            continue;
        }
        if (!connected) {
            s_serial_errors++; /* dropped while unplugged; the radio keeps working */
            continue;
        }
        size_t n = fl_frame_encode(f.type, seq++, f.payload, f.len, encoded);
        int written = usb_serial_jtag_write_bytes(encoded, n, USB_WRITE_TIMEOUT);
        if (written != (int)n) {
            s_serial_errors++;
        }
    }
}

static void handle_frame(const fl_frame_t *frame)
{
    switch (frame->type) {
    case FL_FRAME_TYPES_RADIO_TX: {
        if (frame->len < 3) {
            s_serial_errors++;
            return;
        }
        uint16_t tx_ref = (uint16_t)(frame->payload[0] | (frame->payload[1] << 8));
        size_t packet_len = frame->len - 2u;
        if (packet_len > FL_PACKET_MAX_PACKET_LEN) {
            send_tx_result(tx_ref, FL_TX_STATUS_TOO_LONG, 0);
            return;
        }
        tx_job_t job = {.tx_ref = tx_ref, .len = (uint16_t)packet_len};
        memcpy(job.packet, &frame->payload[2], packet_len);
        if (xQueueSend(s_tx, &job, 0) != pdTRUE) {
            send_tx_result(tx_ref, FL_TX_STATUS_QUEUE_FULL, 0);
        }
        return;
    }
    case FL_FRAME_TYPES_HELLO_REQ:
        send_hello();
        s_dump_requested = true;
        return;
    default:
        s_serial_errors++; /* a gateway-to-Pi frame type sent the wrong way */
        return;
    }
}

static void reader_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    static uint8_t buf[256];
    static fl_frame_t frame;
    fl_frame_decoder_init(&s_decoder);
    for (;;) {
        esp_task_wdt_reset();
        int n = usb_serial_jtag_read_bytes(buf, sizeof(buf), pdMS_TO_TICKS(100));
        for (int i = 0; i < n; i++) {
            if (fl_frame_decoder_push(&s_decoder, buf[i], &frame)) {
                handle_frame(&frame);
            }
        }
    }
}

static uint32_t decoder_errors(void)
{
    const fl_frame_stats_t *s = &s_decoder.stats;
    return s->crc_errors + s->cobs_errors + s->short_frames + s->overflows + s->unknown_types;
}

static void emit_radio_dump(void)
{
    static uint32_t dump_id;
    dump_id++;
    fl_radio_dump_t d;
    fl_radio_dump(&d);
    send_record("\"t\":\"radio_part\",\"id\":%lu,\"part\":1,"
                "\"frequency_hz\":%lu,\"bandwidth_hz\":%lu,\"spreading_factor\":%u,"
                "\"coding_rate_denominator\":%u,\"preamble_symbols\":%u,\"sync_word\":%u,"
                "\"explicit_header\":%d,\"phy_crc\":%d,\"low_data_rate_optimize\":%d",
                (unsigned long)dump_id, (unsigned long)d.frequency_hz,
                (unsigned long)d.bandwidth_hz, d.spreading_factor,
                d.coding_rate_denominator, d.preamble_symbols, d.sync_word,
                d.explicit_header, d.phy_crc, d.low_data_rate_optimize);
    send_record("\"t\":\"radio_part\",\"id\":%lu,\"part\":2,"
                "\"chip_power_dbm\":%d,\"tcxo_mv\":%u,\"fem\":%u,\"sync_regs\":[%u,%u],"
                "\"measured_airtime_ms\":%u,\"last_tx_len\":%u",
                (unsigned long)dump_id, d.chip_power_dbm, d.tcxo_mv, d.fem,
                d.sync_word_regs[0], d.sync_word_regs[1], d.measured_airtime_ms, d.last_tx_len);
}

static void radio_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    static fl_radio_rx_t rx;
    static uint8_t payload[FL_FRAMING_MAX_PAYLOAD];
    tx_job_t job;
    for (;;) {
        esp_task_wdt_reset();
        if (s_dump_requested) {
            s_dump_requested = false;
            emit_radio_dump();
        }
        if (xQueueReceive(s_tx, &job, 0) == pdTRUE) {
            uint16_t airtime = 0;
            fl_radio_tx_status_t status = fl_radio_send(job.packet, job.len, &airtime);
            send_tx_result(job.tx_ref, (uint8_t)status, airtime);
        }
        if (!fl_radio_receive(&rx, 10) || rx.crc_error) {
            continue; /* CRC failures are counted in HEARTBEAT, never forwarded */
        }
        size_t len = rx.len;
        if (len + 11u > sizeof(payload)) {
            len = sizeof(payload) - 11u;
        }
        put16(payload, (uint16_t)rx.rssi_dbm_x10);
        payload[2] = (uint8_t)rx.snr_db_x4;
        put32(&payload[3], (uint32_t)rx.freq_err_hz);
        put32(&payload[7], (uint32_t)(esp_timer_get_time() / 1000));
        memcpy(&payload[11], rx.data, len);
        send_frame(FL_FRAME_TYPES_RADIO_RX, payload, 11u + len);
    }
}

static void heartbeat_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    TickType_t last = xTaskGetTickCount();
    uint32_t beats = 0;
    for (;;) {
        /* Fed every second: the heartbeat period equals the 5 s watchdog timeout. */
        for (int i = 0; i < FL_FRAMING_HEARTBEAT_INTERVAL_MS / 1000; i++) {
            esp_task_wdt_reset();
            vTaskDelayUntil(&last, pdMS_TO_TICKS(1000));
        }
        esp_task_wdt_reset();
        fl_radio_stats_t rs;
        fl_radio_stats(&rs);
        uint32_t serial_errors = s_serial_errors + decoder_errors();
        uint8_t p[21];
        put32(p, rs.rx_ok);
        put32(&p[4], rs.rx_crc_errors);
        put32(&p[8], rs.tx_ok);
        put32(&p[12], s_tx_not_sent);
        put32(&p[16], serial_errors);
        p[20] = (uint8_t)uxQueueMessagesWaiting(s_tx);
        send_frame(FL_FRAME_TYPES_HEARTBEAT, p, sizeof(p));

        /* Every second heartbeat, a health record for the bench scripts (decision 0030). */
        if (++beats % 2 == 0) {
            char extra[200];
            snprintf(extra, sizeof(extra),
                     "\"board\":\"gateway\",\"serial_err\":%lu,\"radio_err\":%lu,\"cad_busy\":%lu,"
                     "\"usb\":%d",
                     (unsigned long)serial_errors, (unsigned long)rs.radio_errors,
                     (unsigned long)rs.cad_busy, usb_serial_jtag_is_connected());
            char line[FL_FRAMING_MAX_PAYLOAD + 1];
            fl_health_format(line, sizeof(line), extra);
            size_t len = strlen(line);
            if (len >= 2) {
                line[len - 1] = '\0';
                send_record("%s", line + 1);
            }
        }
    }
}

static void fem_rails(void)
{
    gpio_config_t io = {.pin_bit_mask = 1ULL << FL_PIN_VEXT, .mode = GPIO_MODE_OUTPUT};
    gpio_config(&io);
    gpio_set_level(FL_PIN_VEXT, 0); /* Vext is active low on the V4 */
}

void app_main(void)
{
    s_boot_id = esp_random();
    s_out = xQueueCreate(OUT_QUEUE_LEN, sizeof(out_frame_t));
    s_tx = xQueueCreate(FL_FRAMING_TX_QUEUE_LEN, sizeof(tx_job_t));
    usb_serial_jtag_driver_config_t usb = {.rx_buffer_size = 1024, .tx_buffer_size = 2048};
    ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb));
    esp_log_set_vprintf(log_to_frame);
    xTaskCreate(writer_task, "usb_tx", 4096, NULL, 9, &s_tasks[0]);
    send_hello();

    fem_rails();
#if CONFIG_FL_GATEWAY_V4_2
    const fl_fem_t fem = FL_FEM_GC1109;
    const int fem_tx = FL_PIN_FEM_CPS_V4_2;
#else
    const fl_fem_t fem = FL_FEM_KCT8103L;
    const int fem_tx = FL_PIN_FEM_CTX_V4_3;
#endif
    const fl_radio_config_t radio = {
        .sck = FL_PIN_LORA_SCK, .miso = FL_PIN_LORA_MISO, .mosi = FL_PIN_LORA_MOSI,
        .nss = FL_PIN_LORA_NSS, .rst = FL_PIN_LORA_RST, .busy = FL_PIN_LORA_BUSY,
        .dio1 = FL_PIN_LORA_DIO1, .tcxo_mv = FL_LORA_TCXO_MV, .fem = fem,
        .fem_power = FL_PIN_FEM_POWER, .fem_enable = FL_PIN_FEM_ENABLE, .fem_tx = fem_tx,
        .chip_power_dbm = CONFIG_FL_RADIO_CHIP_POWER_DBM,
    };
    const esp_app_desc_t *app = esp_app_get_description();
    send_record("\"t\":\"boot\",\"board\":\"gateway\",\"fw\":\"%s\",\"idf\":\"%s\",\"reset\":\"%s\","
                "\"revision\":\"%s\",\"chip_power_dbm\":%d",
                app->version, app->idf_ver, fl_health_reset_reason(),
                GATEWAY_REVISION, CONFIG_FL_RADIO_CHIP_POWER_DBM);
    if (fl_radio_init(&radio) != ESP_OK) {
        ESP_LOGE(TAG, "radio did not start; frames are still answered, every TX fails");
    }
    xTaskCreate(reader_task, "usb_rx", 4096, NULL, 8, &s_tasks[1]);
    xTaskCreate(radio_task, "radio", 6144, NULL, 10, &s_tasks[2]);
    xTaskCreate(heartbeat_task, "heartbeat", 4096, NULL, 5, &s_tasks[3]);
    for (int i = 0; i < 4; i++) {
        fl_health_watch(s_tasks[i]);
    }
    s_dump_requested = true;
    ESP_LOGI(TAG, "gateway ready, boot_id %08lx", (unsigned long)s_boot_id);
}
