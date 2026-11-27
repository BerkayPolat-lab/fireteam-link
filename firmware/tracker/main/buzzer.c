#include "buzzer.h"

#include "driver/ledc.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "pin_config.h"
#include "records.h"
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

static void buzzer_task(void *arg)
{
    (void)arg;
    request_t req;
    for (;;) {
        if (xQueueReceive(s_queue, &req, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        const fl_buzz_def_t *def = fl_buzz_pattern(req.pattern);
        if (def == NULL) {
            continue;
        }
        uint8_t plays = def->repeat && req.repeats > 0 ? req.repeats : 1;
        records_emit("\"t\":\"buzz\",\"pattern\":\"%s\",\"plays\":%u", def->name, plays);
        for (uint8_t p = 0; p < plays; p++) {
            for (uint8_t i = 0; i < def->step_count; i++) {
                tone(def->steps[i].freq_hz);
                vTaskDelay(pdMS_TO_TICKS(def->steps[i].duration_ms));
            }
        }
        tone(0);
    }
}

esp_err_t buzzer_start(void)
{
    const ledc_timer_config_t timer = {
        .speed_mode = BUZZ_MODE,
        .duty_resolution = BUZZ_RESOLUTION,
        .timer_num = BUZZ_TIMER,
        .freq_hz = 2700,
        .clk_cfg = LEDC_AUTO_CLK,
    };
    RETURN_ON_ERROR(ledc_timer_config(&timer));
    const ledc_channel_config_t channel = {
        .gpio_num = FL_PIN_BUZZER,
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
    ESP_LOGI(TAG, "buzzer on GPIO%d", FL_PIN_BUZZER);
    return ESP_OK;
}

void buzzer_play(fl_buzz_pattern_t pattern, uint8_t repeats)
{
    const request_t req = {pattern, repeats};
    if (s_queue != NULL) {
        xQueueSend(s_queue, &req, 0);
    }
}
