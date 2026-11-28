#include "battery.h"

#include "driver/gpio.h"
#include "esp_adc/adc_cali.h"
#include "esp_adc/adc_cali_scheme.h"
#include "esp_adc/adc_oneshot.h"
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "nvs.h"
#include "nvs_flash.h"
#include "pin_config.h"
#include "records.h"
#include "util.h"

/* GPIO1 is ADC1 channel 0. 2.5 dB attenuation spans about 0 to 1.05 V, which covers a full
 * cell (4.2 V / 5.12 = 0.82 V) with the most resolution. */
#define BAT_UNIT ADC_UNIT_1
#define BAT_CHANNEL ADC_CHANNEL_0
#define BAT_ATTEN ADC_ATTEN_DB_2_5
#define SETTLE_MS 10

static const char *TAG = "battery";

/* The V2 switches its divider with weak pulls on ADC_CTRL, never by driving the pin, as Meshtastic
 * does for this board (ADC_USE_PULLUP); decision 0021 records why and how to check it. */
static void divider(bool on)
{
    gpio_set_pull_mode(FL_PIN_BAT_ADC_CTRL, on ? GPIO_PULLUP_ONLY : GPIO_PULLDOWN_ONLY);
}

static adc_oneshot_unit_handle_t s_adc;
static adc_cali_handle_t s_cali;
static fl_battery_cal_t s_cal = FL_BATTERY_CAL_IDENTITY;
static bool s_calibrated;
static SemaphoreHandle_t s_lock;
static battery_reading_t s_last;

/* Optional per-board correction, written at provisioning next to the identity data. */
static void load_correction(void)
{
    if (nvs_flash_init_partition("fl_keys") != ESP_OK) {
        ESP_LOGW(TAG, "no fl_keys partition; battery readings are uncorrected");
        return;
    }
    nvs_handle_t h;
    if (nvs_open_from_partition("fl_keys", "fl_cal", NVS_READONLY, &h) != ESP_OK) {
        ESP_LOGW(TAG, "no fl_cal namespace in fl_keys; battery readings are uncorrected");
        return;
    }
    int32_t gain = 0;
    int32_t offset = 0;
    if (nvs_get_i32(h, "bat_gain_ppm", &gain) == ESP_OK &&
        nvs_get_i32(h, "bat_off_mv", &offset) == ESP_OK && gain >= 500000 && gain <= 1500000 &&
        offset >= -1000 && offset <= 1000) {
        s_cal.gain_ppm = gain;
        s_cal.offset_mv = offset;
        s_calibrated = true;
        ESP_LOGI(TAG, "battery correction gain %ld ppm, offset %ld mV", (long)gain, (long)offset);
    } else {
        ESP_LOGW(TAG, "fl_cal holds no valid battery correction");
    }
    nvs_close(h);
}

esp_err_t battery_init(void)
{
    s_lock = xSemaphoreCreateMutex();
    const gpio_config_t ctrl = {.pin_bit_mask = 1ULL << FL_PIN_BAT_ADC_CTRL,
                                .mode = GPIO_MODE_INPUT,
                                .pull_down_en = GPIO_PULLDOWN_ENABLE};
    RETURN_ON_ERROR(gpio_config(&ctrl));

    const adc_oneshot_unit_init_cfg_t unit = {.unit_id = BAT_UNIT};
    RETURN_ON_ERROR(adc_oneshot_new_unit(&unit, &s_adc));
    const adc_oneshot_chan_cfg_t chan = {.atten = BAT_ATTEN, .bitwidth = ADC_BITWIDTH_DEFAULT};
    RETURN_ON_ERROR(adc_oneshot_config_channel(s_adc, BAT_CHANNEL, &chan));
    const adc_cali_curve_fitting_config_t cali = {
        .unit_id = BAT_UNIT, .chan = BAT_CHANNEL, .atten = BAT_ATTEN,
        .bitwidth = ADC_BITWIDTH_DEFAULT,
    };
    RETURN_ON_ERROR(adc_cali_create_scheme_curve_fitting(&cali, &s_cali));
    load_correction();
    return ESP_OK;
}

void battery_measure(battery_reading_t *out)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    divider(true);
    vTaskDelay(pdMS_TO_TICKS(SETTLE_MS));
    uint32_t sum = 0;
    uint32_t good = 0;
    for (uint32_t i = 0; i < FL_BATTERY_SAMPLES; i++) {
        int raw = 0;
        int mv = 0;
        if (adc_oneshot_read(s_adc, BAT_CHANNEL, &raw) == ESP_OK &&
            adc_cali_raw_to_voltage(s_cali, raw, &mv) == ESP_OK) {
            sum += (uint32_t)mv;
            good++;
        } else {
            s_last.adc_errors++;
        }
    }
    divider(false); /* the divider draws nothing between readings */

    battery_reading_t r = {.calibrated = s_calibrated, .adc_errors = s_last.adc_errors};
    if (good == FL_BATTERY_SAMPLES) {
        r.pin_mv = (sum + good / 2) / good;
        const fl_battery_cal_t identity = FL_BATTERY_CAL_IDENTITY;
        r.raw_mv = fl_battery_mv(r.pin_mv, &identity);
        r.mv = fl_battery_mv(r.pin_mv, &s_cal);
        r.percent = fl_battery_percent(r.mv);
        r.low = fl_battery_low(r.mv);
    }
    s_last = r;
    xSemaphoreGive(s_lock);
    *out = r;
}

void battery_last(battery_reading_t *out)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    *out = s_last;
    xSemaphoreGive(s_lock);
}

void battery_emit(const battery_reading_t *r)
{
    records_emit("\"t\":\"bat\",\"pin_mv\":%lu,\"raw_mv\":%u,\"mv\":%u,\"pct\":%u,\"low\":%d,"
                 "\"calibrated\":%d,\"adc_err\":%lu",
                 (unsigned long)r->pin_mv, r->raw_mv, r->mv, r->percent, r->low, r->calibrated,
                 (unsigned long)r->adc_errors);
}
