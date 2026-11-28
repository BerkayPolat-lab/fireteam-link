#include "inputs.h"

#include "driver/gpio.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "fl/constants.h"
#include "pin_config.h"
#include "records.h"
#include "util.h"

static const int PINS[BUTTON_COUNT] = {FL_PIN_SOS_BUTTON, FL_PIN_USER_BUTTON};
static const char *const NAMES[BUTTON_COUNT] = {"sos", "user"};
static const char *const EVENTS[] = {"none", "press", "hold", "short", "release"};

static TaskHandle_t s_task;
static inputs_handler_t s_handler;
static fl_button_t s_buttons[BUTTON_COUNT];
static uint32_t s_counts[BUTTON_COUNT][5];

/* The falling-edge interrupt only wakes the task (spec section 9.1). */
static void IRAM_ATTR on_edge(void *arg)
{
    (void)arg;
    BaseType_t woken = pdFALSE;
    vTaskNotifyGiveFromISR(s_task, &woken);
    portYIELD_FROM_ISR(woken);
}

static bool pressed(button_id_t b)
{
    return gpio_get_level(PINS[b]) == 0; /* pull-up: pressed reads low */
}

static void inputs_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    for (;;) {
        esp_task_wdt_reset();
        /* Idle until an edge; the timeout only keeps the watchdog fed. */
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(1000));
        bool busy = true;
        while (busy) {
            esp_task_wdt_reset();
            uint32_t now = (uint32_t)(esp_timer_get_time() / 1000);
            busy = false;
            for (int b = 0; b < BUTTON_COUNT; b++) {
                bool level = pressed((button_id_t)b);
                fl_button_event_t e = fl_button_step(&s_buttons[b], level, now);
                if (e != FL_BUTTON_NONE) {
                    s_counts[b][e]++;
                    if (records_streaming(STREAM_INPUTS)) {
                        records_emit("\"t\":\"btn\",\"button\":\"%s\",\"event\":\"%s\",\"ms\":%lu,"
                                     "\"count\":%lu",
                                     NAMES[b], EVENTS[e], (unsigned long)now,
                                     (unsigned long)s_counts[b][e]);
                    }
                    if (s_handler != NULL) {
                        s_handler((button_id_t)b, e);
                    }
                }
                busy = busy || fl_button_busy(&s_buttons[b]) || level;
            }
            if (busy) {
                vTaskDelay(pdMS_TO_TICKS(FL_INPUTS_BUTTON_POLL_MS));
            }
        }
    }
}

esp_err_t inputs_start(inputs_handler_t handler)
{
    s_handler = handler;
    fl_button_init(&s_buttons[BUTTON_SOS], FL_INPUTS_SOS_HOLD_MS);
    fl_button_init(&s_buttons[BUTTON_USER], FL_INPUTS_CANCEL_HOLD_MS);
    if (xTaskCreate(inputs_task, "inputs", 3072, NULL, 7, &s_task) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    const gpio_config_t io = {
        .pin_bit_mask = (1ULL << FL_PIN_SOS_BUTTON) | (1ULL << FL_PIN_USER_BUTTON),
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .intr_type = GPIO_INTR_NEGEDGE,
    };
    RETURN_ON_ERROR(gpio_config(&io));
    esp_err_t err = gpio_install_isr_service(0);
    if (err != ESP_OK && err != ESP_ERR_INVALID_STATE) { /* already installed by RadioLib */
        return err;
    }
    RETURN_ON_ERROR(gpio_isr_handler_add(FL_PIN_SOS_BUTTON, on_edge, NULL));
    RETURN_ON_ERROR(gpio_isr_handler_add(FL_PIN_USER_BUTTON, on_edge, NULL));
    return ESP_OK;
}

TaskHandle_t inputs_task_handle(void)
{
    return s_task;
}

uint32_t inputs_count(button_id_t button, fl_button_event_t event)
{
    if (button >= BUTTON_COUNT || (unsigned)event > FL_BUTTON_RELEASE) {
        return 0;
    }
    return s_counts[button][event];
}
