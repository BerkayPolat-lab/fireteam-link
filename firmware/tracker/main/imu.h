/* MPU-6050 at 50 Hz on the legacy I2C driver (decisions 0006 and 0024). */
#ifndef IMU_H
#define IMU_H

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "fl/imu_convert.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

typedef struct {
    fl_imu_sample_t sample; /* last good sample */
    bool fault;             /* IMU_FAULT: FL_INPUTS_IMU_FAULT_AFTER_READS consecutive failures */
    uint32_t consecutive_failures;
    uint32_t i2c_errors;    /* every failed transaction since boot */
    uint32_t reads;
} imu_status_t;

/* Starts the 50 Hz reader task; a missing sensor is not an error here, it raises IMU_FAULT. */
esp_err_t imu_start(void);
TaskHandle_t imu_task_handle(void);

/* Called in the IMU task after every 20 ms read, with the sample or NULL for a failed read. */
typedef void (*imu_listener_t)(const fl_imu_sample_t *sample);
void imu_set_listener(imu_listener_t listener);
void imu_get(imu_status_t *out);
/* Emits one "imu" record now. */
void imu_emit(void);

#endif /* IMU_H */
