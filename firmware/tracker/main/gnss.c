/* UC6580 GNSS over UART1 (decision 0023). Parsing lives in firmware/common (fl/nmea.h). */
#include "gnss.h"

#include <stdio.h>
#include <string.h>

#include "board.h"
#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_log.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "pin_config.h"
#include "records.h"
#include "util.h"

#define GNSS_UART UART_NUM_1
#define MAX_TYPES 16

static const char *TAG = "gnss";

typedef struct {
    char address[6]; /* talker and sentence type, for example "GNRMC" */
    uint32_t count;
} sentence_count_t;

static SemaphoreHandle_t s_lock;
static fl_gnss_state_t s_state;
static fl_nmea_reader_t s_reader;
static sentence_count_t s_types[MAX_TYPES];
static int64_t s_restart_us;
static bool s_ttff_pending;
static TaskHandle_t s_task;

static uint32_t now_ms(void)
{
    return (uint32_t)(esp_timer_get_time() / 1000);
}

static void count_type(const char *sentence)
{
    char address[6] = {0};
    for (int i = 0; i < 5 && sentence[i + 1] != ',' && sentence[i + 1] != '*' &&
                    sentence[i + 1] != '\0';
         i++) {
        address[i] = sentence[i + 1];
    }
    for (int i = 0; i < MAX_TYPES; i++) {
        if (s_types[i].count == 0 || strcmp(s_types[i].address, address) == 0) {
            memcpy(s_types[i].address, address, sizeof(address));
            s_types[i].count++;
            return;
        }
    }
}

static void emit_fix(const fl_fix_t *fix, const fl_gnss_state_t *st)
{
    records_emit("\"t\":\"gnss\",\"fix\":%d,\"time\":%lu,\"lat\":%ld,\"lon\":%ld,\"speed\":%u,"
                 "\"hdop\":%u,\"sats\":%u,\"rmc_active\":%d,\"gga_q\":%u,\"cs_err\":%lu,"
                 "\"malformed\":%lu,\"ignored\":%lu",
                 fix->fix_valid, (unsigned long)fix->fix_time, (long)fix->lat_e7,
                 (long)fix->lon_e7, fix->speed_cms, fix->hdop_x10, fix->sats, st->rmc_active,
                 st->gga_quality, (unsigned long)st->checksum_errors,
                 (unsigned long)st->malformed, (unsigned long)st->ignored);
}

static void gnss_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    uint8_t buf[128];
    for (;;) {
        esp_task_wdt_reset();
        int n = uart_read_bytes(GNSS_UART, buf, sizeof(buf), pdMS_TO_TICKS(100));
        for (int i = 0; i < n; i++) {
            const char *sentence = fl_nmea_reader_push(&s_reader, (char)buf[i]);
            if (sentence == NULL) {
                continue;
            }
            xSemaphoreTake(s_lock, portMAX_DELAY);
            count_type(sentence);
            fl_nmea_result_t result = fl_nmea_parse(sentence, now_ms(), &s_state);
            bool epoch_end = result == FL_NMEA_OK && strstr(sentence, "GGA,") != NULL;
            fl_gnss_state_t copy = s_state;
            xSemaphoreGive(s_lock);
            if (!epoch_end) {
                continue;
            }
            fl_fix_t fix;
            fl_gnss_fix(&copy, now_ms(), &fix);
            if (s_ttff_pending && fix.fix_valid) {
                s_ttff_pending = false;
                records_emit("\"t\":\"gnss_ttff\",\"ms\":%lld",
                             (long long)((esp_timer_get_time() - s_restart_us) / 1000));
            }
            if (records_streaming(STREAM_GNSS)) {
                emit_fix(&fix, &copy);
            }
        }
    }
}

static void reset_receiver(void)
{
    gpio_set_level(FL_PIN_GNSS_RST, 0);
    vTaskDelay(pdMS_TO_TICKS(20));
    gpio_set_level(FL_PIN_GNSS_RST, 1);
    xSemaphoreTake(s_lock, portMAX_DELAY);
    fl_gnss_state_init(&s_state);
    fl_nmea_reader_init(&s_reader);
    xSemaphoreGive(s_lock);
    s_restart_us = esp_timer_get_time();
    s_ttff_pending = true;
}

esp_err_t gnss_start(void)
{
    s_lock = xSemaphoreCreateMutex();
    fl_gnss_state_init(&s_state);
    fl_nmea_reader_init(&s_reader);

    gpio_config_t rst = {.pin_bit_mask = 1ULL << FL_PIN_GNSS_RST, .mode = GPIO_MODE_OUTPUT};
    gpio_config(&rst);

    const uart_config_t cfg = {
        .baud_rate = FL_GNSS_BAUD,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    RETURN_ON_ERROR(uart_driver_install(GNSS_UART, 2048, 0, 0, NULL, 0));
    RETURN_ON_ERROR(uart_param_config(GNSS_UART, &cfg));
    RETURN_ON_ERROR(uart_set_pin(GNSS_UART, FL_PIN_GNSS_TX, FL_PIN_GNSS_RX,
                                           UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE));
    reset_receiver();
    if (xTaskCreate(gnss_task, "gnss", 4096, NULL, 5, &s_task) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    ESP_LOGI(TAG, "UC6580 on UART1 at %d baud", FL_GNSS_BAUD);
    return ESP_OK;
}

TaskHandle_t gnss_task_handle(void)
{
    return s_task;
}

void gnss_get(fl_fix_t *fix, fl_gnss_state_t *state)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    fl_gnss_state_t copy = s_state;
    xSemaphoreGive(s_lock);
    fl_gnss_fix(&copy, now_ms(), fix);
    if (state != NULL) {
        *state = copy;
    }
}

void gnss_emit(void)
{
    fl_gnss_state_t st;
    fl_fix_t fix;
    gnss_get(&fix, &st);
    emit_fix(&fix, &st);
}

void gnss_emit_sentence_types(void)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    sentence_count_t types[MAX_TYPES];
    memcpy(types, s_types, sizeof(types));
    uint32_t overflows = s_reader.overflows;
    uint32_t truncated = s_reader.truncated;
    xSemaphoreGive(s_lock);
    char list[384] = "";
    size_t len = 0;
    for (int i = 0; i < MAX_TYPES && types[i].count; i++) {
        int n = snprintf(list + len, sizeof(list) - len, "%s\"%s\":%lu", len ? "," : "",
                         types[i].address, (unsigned long)types[i].count);
        if (n < 0 || (size_t)n >= sizeof(list) - len) {
            break;
        }
        len += (size_t)n;
    }
    records_emit("\"t\":\"gnss_types\",\"types\":{%s},\"overflows\":%lu,\"truncated\":%lu", list,
                 (unsigned long)overflows, (unsigned long)truncated);
}

void gnss_restart(uint32_t power_off_s)
{
    if (power_off_s > 0) {
        board_vext(false);
        vTaskDelay(pdMS_TO_TICKS(power_off_s * 1000));
        board_vext(true);
        vTaskDelay(pdMS_TO_TICKS(100));
    }
    reset_receiver();
    ESP_LOGI(TAG, "receiver restarted after %lu s without power", (unsigned long)power_off_s);
}

uint32_t gnss_error_count(void)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    uint32_t errors = s_state.checksum_errors + s_state.malformed + s_reader.overflows;
    xSemaphoreGive(s_lock);
    return errors;
}
