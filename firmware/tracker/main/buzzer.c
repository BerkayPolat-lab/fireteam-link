#include "buzzer.h"

#include "driver/ledc.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "pin_config.h"
#include "records.h"
#include "sdkconfig.h"
#include "util.h"

/* Timer 1 and channel 1: RadioLib's unused tone() helper owns LEDC channel 0. */
#define BUZZ_TIMER LEDC_TIMER_1
#define BUZZ_CHANNEL LEDC_CHANNEL_1
#define BUZZ_MODE LEDC_LOW_SPEED_MODE
#define BUZZ_RESOLUTION LEDC_TIMER_10_BIT
#define BUZZ_DUTY_ON 512u /* 50% square wave: the loudest drive for a piezo */

static const char *TAG = "buzzer";

typedef struct {
    fl_buzz_pattern_t pattern;
    uint8_t repeats;
} request_t;

static QueueHandle_t s_queue;

static void tone(uint16_t freq_hz)
{
    if (freq_hz == 0) {
        ledc_set_duty(BUZZ_MODE, BUZZ_CHANNEL, 0);
    } else {
        ledc_set_freq(BUZZ_MODE, BUZZ_TIMER, freq_hz);
        ledc_set_duty(BUZZ_MODE, BUZZ_CHANNEL, BUZZ_DUTY_ON);
    }
    ledc_update_duty(BUZZ_MODE, BUZZ_CHANNEL);
}

/* Plays one request until it ends or a newer request arrives; returns true with the newer one
 * in `next` if it was interrupted. */
static bool play(const request_t *req, request_t *next)
{
    const fl_buzz_def_t *def = req->pattern < FL_BUZZ_COUNT ? fl_buzz_pattern(req->pattern) : NULL;
    if (def == NULL) {
        return false; /* FL_BUZZ_COUNT: stop */
    }
    bool forever = def->repeat && req->repeats == 0;
    unsigned plays = def->repeat && req->repeats > 0 ? req->repeats : 1u;
    records_emit("\"t\":\"buzz\",\"pattern\":\"%s\",\"plays\":%u", def->name, forever ? 0u : plays);
    for (unsigned p = 0; forever || p < plays; p++) {
        for (uint8_t i = 0; i < def->step_count; i++) {
            tone(def->steps[i].freq_hz);
            /* Waiting on the queue instead of sleeping lets a stop or a new pattern cut in. */
            if (xQueueReceive(s_queue, next, pdMS_TO_TICKS(def->steps[i].duration_ms)) == pdTRUE) {
                return true;
            }
        }
    }
    return false;
}

static void buzzer_task(void *arg)
{
    (void)arg;
    request_t req;
    for (;;) {
        if (xQueueReceive(s_queue, &req, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        while (play(&req, &req)) {
        }
        tone(0);
    }
}

esp_err_t buzzer_start(void)
{
#ifdef CONFIG_FL_BUZZER_ON_GPIO47
    const int buzzer_pin = FL_BUZZER_ALT_GPIO;
#else
    const int buzzer_pin = FL_PIN_BUZZER;
#endif
    const ledc_timer_config_t timer = {
        .speed_mode = BUZZ_MODE,
        .duty_resolution = BUZZ_RESOLUTION,
        .timer_num = BUZZ_TIMER,
        .freq_hz = 2700,
        .clk_cfg = LEDC_AUTO_CLK,
    };
    RETURN_ON_ERROR(ledc_timer_config(&timer));
    const ledc_channel_config_t channel = {
        .gpio_num = buzzer_pin,
        .speed_mode = BUZZ_MODE,
        .channel = BUZZ_CHANNEL,
        .timer_sel = BUZZ_TIMER,
        .duty = 0,
    };
    RETURN_ON_ERROR(ledc_channel_config(&channel));
    s_queue = xQueueCreate(4, sizeof(request_t));
    if (s_queue == NULL || xTaskCreate(buzzer_task, "buzzer", 3072, NULL, 4, NULL) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    ESP_LOGI(TAG, "buzzer on GPIO%d", buzzer_pin);
    return ESP_OK;
}

void buzzer_play(fl_buzz_pattern_t pattern, uint8_t repeats)
{
    const request_t req = {pattern, repeats};
    if (s_queue != NULL && xQueueSend(s_queue, &req, 0) != pdTRUE) {
        /* Full: the newest request wins, so a stop is never lost behind older patterns. */
        xQueueReset(s_queue);
        xQueueSend(s_queue, &req, 0);
    }
}
