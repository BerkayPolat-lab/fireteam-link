/* Guarded SOS button and onboard user button (spec section 9.1, decision 0027). */
#ifndef INPUTS_H
#define INPUTS_H

#include <stdint.h>

#include "esp_err.h"
#include "fl/debounce.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

typedef enum { BUTTON_SOS = 0, BUTTON_USER = 1, BUTTON_COUNT } button_id_t;

typedef void (*inputs_handler_t)(button_id_t button, fl_button_event_t event);

/* Starts the input task; `handler` runs in that task for every debounced event. */
esp_err_t inputs_start(inputs_handler_t handler);
TaskHandle_t inputs_task_handle(void);

/* Events counted per button since boot, for the 20-press bench check. */
uint32_t inputs_count(button_id_t button, fl_button_event_t event);

#endif /* INPUTS_H */
