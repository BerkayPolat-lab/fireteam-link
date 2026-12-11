#include "imu.h"

#include "driver/i2c.h"
#include "esp_log.h"
#include "esp_task_wdt.h"
#include "esp_timer.h"
#include "fl/constants.h"
#include "freertos/semphr.h"
#include "mpu6050.h"
#include "pin_config.h"
#include "records.h"
#include "sdkconfig.h"
#include "util.h"

#define IMU_PORT I2C_NUM_0
#define REG_SMPLRT_DIV 0x19
#define REG_CONFIG 0x1A
#define REG_GYRO_CONFIG 0x1B
#define REG_ACCEL_XOUT_H 0x3B
/* Every transaction must finish well inside one 20 ms read period (decision 0024). */
#define I2C_TIMEOUT pdMS_TO_TICKS(5)

static const char *TAG = "imu";

static mpu6050_handle_t s_sensor;
static bool s_configured;
static SemaphoreHandle_t s_lock;
static imu_status_t s_status;
static TaskHandle_t s_task;
static imu_listener_t s_listener;

static esp_err_t write_reg(uint8_t reg, uint8_t value)
{
    const uint8_t buf[2] = {reg, value};
    return i2c_master_write_to_device(IMU_PORT, FL_IMU_I2C_ADDR, buf, sizeof(buf), I2C_TIMEOUT);
}

/* The component's configuration calls, then the filter and sample rate it does not cover. */
static esp_err_t configure(void)
{
    uint8_t id = 0;
    RETURN_ON_ERROR(mpu6050_get_deviceid(s_sensor, &id));
    if (id != MPU6050_WHO_AM_I_VAL) {
        ESP_LOGW(TAG, "WHO_AM_I is 0x%02x, expected 0x%02x", id, MPU6050_WHO_AM_I_VAL);
        return ESP_ERR_INVALID_RESPONSE;
    }
    RETURN_ON_ERROR(mpu6050_wake_up(s_sensor));
    RETURN_ON_ERROR(mpu6050_config(s_sensor, ACCE_FS_8G, GYRO_FS_500DPS));
    const uint8_t range_reg = REG_GYRO_CONFIG;
    uint8_t ranges[2];
    RETURN_ON_ERROR(i2c_master_write_read_device(IMU_PORT, FL_IMU_I2C_ADDR, &range_reg, 1,
                                               ranges, sizeof(ranges), I2C_TIMEOUT));
    if (((ranges[0] >> 3) & 3u) != GYRO_FS_500DPS ||
        ((ranges[1] >> 3) & 3u) != ACCE_FS_8G) {
        return ESP_ERR_INVALID_RESPONSE;
    }
    RETURN_ON_ERROR(write_reg(REG_CONFIG, FL_IMU_DLPF_CFG));
    /* 1 kHz internal rate with the filter on, divided by 20: 50 Hz. */
    RETURN_ON_ERROR(write_reg(REG_SMPLRT_DIV, 19));
    return ESP_OK;
}

static void emit_status(const imu_status_t *st, bool ok, int64_t read_us)
{
    const fl_imu_sample_t *s = &st->sample;
    records_emit("\"t\":\"imu\",\"ok\":%d,\"ax\":%ld,\"ay\":%ld,\"az\":%ld,\"gx\":%ld,\"gy\":%ld,"
                 "\"gz\":%ld,\"temp\":%ld,\"fault\":%d,\"fails\":%lu,\"i2c_err\":%lu,"
                 "\"read_us\":%lld",
                 ok, (long)s->accel_mg[0], (long)s->accel_mg[1], (long)s->accel_mg[2],
                 (long)s->gyro_mdps[0], (long)s->gyro_mdps[1], (long)s->gyro_mdps[2],
                 (long)s->temp_cdeg, st->fault, (unsigned long)st->consecutive_failures,
                 (unsigned long)st->i2c_errors, (long long)read_us);
}

static void imu_task(void *arg)
{
    (void)arg;
    esp_task_wdt_add(NULL);
    TickType_t last = xTaskGetTickCount();
    for (;;) {
        vTaskDelayUntil(&last, pdMS_TO_TICKS(FL_INPUTS_IMU_PERIOD_MS));
        esp_task_wdt_reset();
        int64_t start = esp_timer_get_time();
        esp_err_t err = ESP_OK;
        if (!s_configured) {
            err = configure();
            s_configured = err == ESP_OK;
        }
        uint8_t raw[FL_IMU_BURST_LEN];
        if (err == ESP_OK) {
            const uint8_t reg = REG_ACCEL_XOUT_H;
            err = i2c_master_write_read_device(IMU_PORT, FL_IMU_I2C_ADDR, &reg, 1, raw,
                                               sizeof(raw), I2C_TIMEOUT);
        }
        int64_t read_us = esp_timer_get_time() - start;

        xSemaphoreTake(s_lock, portMAX_DELAY);
        s_status.reads++;
        if (err == ESP_OK) {
            fl_imu_decode_burst(raw, FL_IMU_ACCEL_RANGE, FL_IMU_GYRO_RANGE, &s_status.sample);
            s_status.consecutive_failures = 0;
            s_status.fault = false;
        } else {
            /* Vext can reset the sensor before the fault threshold is reached. */
            s_configured = false;
            s_status.i2c_errors++;
            s_status.consecutive_failures++;
            if (s_status.consecutive_failures >= FL_INPUTS_IMU_FAULT_AFTER_READS) {
                s_status.fault = true;
            }
        }
        imu_status_t copy = s_status;
        imu_listener_t listener = s_listener;
        xSemaphoreGive(s_lock);
        if (listener != NULL) {
            listener(err == ESP_OK ? &copy.sample : NULL);
        }

        /* Failures are always reported, so the bench sees the error within one period. */
        if (records_streaming(STREAM_IMU) || (err != ESP_OK && copy.consecutive_failures <= 30)) {
            emit_status(&copy, err == ESP_OK, read_us);
        }
    }
}

esp_err_t imu_start(void)
{
    s_lock = xSemaphoreCreateMutex();
    const i2c_config_t cfg = {
        .mode = I2C_MODE_MASTER,
#ifdef CONFIG_FL_IMU_SWAP_I2C_PINS
        .sda_io_num = FL_PIN_IMU_SCL,
        .scl_io_num = FL_PIN_IMU_SDA,
#else
        .sda_io_num = FL_PIN_IMU_SDA,
        .scl_io_num = FL_PIN_IMU_SCL,
#endif
        .sda_pullup_en = GPIO_PULLUP_ENABLE,
        .scl_pullup_en = GPIO_PULLUP_ENABLE,
        .master.clk_speed = FL_IMU_I2C_HZ,
    };
    RETURN_ON_ERROR(i2c_param_config(IMU_PORT, &cfg));
    RETURN_ON_ERROR(i2c_driver_install(IMU_PORT, I2C_MODE_MASTER, 0, 0, 0));
    s_sensor = mpu6050_create(IMU_PORT, FL_IMU_I2C_ADDR);
    if (s_sensor == NULL) {
        return ESP_ERR_NO_MEM;
    }
    esp_err_t err = configure();
    s_configured = err == ESP_OK;
    if (!s_configured) {
        ESP_LOGW(TAG, "MPU-6050 not responding (%s); retrying in the read task",
                 esp_err_to_name(err));
    }
    if (xTaskCreate(imu_task, "imu", 4096, NULL, 6, &s_task) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}

void imu_set_listener(imu_listener_t listener)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    s_listener = listener;
    xSemaphoreGive(s_lock);
}

TaskHandle_t imu_task_handle(void)
{
    return s_task;
}

void imu_get(imu_status_t *out)
{
    xSemaphoreTake(s_lock, portMAX_DELAY);
    *out = s_status;
    xSemaphoreGive(s_lock);
}

void imu_emit(void)
{
    imu_status_t st;
    imu_get(&st);
    emit_status(&st, st.consecutive_failures == 0 && st.reads > 0, 0);
}
