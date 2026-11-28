/* Battery voltage from the on-board divider (decision 0025). */
#ifndef BATTERY_H
#define BATTERY_H

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "fl/battery.h"

typedef struct {
    uint32_t pin_mv;  /* calibrated ADC pin voltage, averaged */
    uint16_t raw_mv;  /* pin voltage times the nominal divider ratio */
    uint16_t mv;      /* after the per-board correction; 0 when unavailable */
    uint8_t percent;
    bool low;
    bool calibrated;  /* a correction was found in fl_keys */
    uint32_t adc_errors;
} battery_reading_t;

/* Sets up the ADC and reads the per-board correction from the fl_keys partition. */
esp_err_t battery_init(void);

/* Measures now (FL_BATTERY_SAMPLES readings with the divider switched on). Thread-safe. */
void battery_measure(battery_reading_t *out);

/* The last measurement taken by battery_measure. */
void battery_last(battery_reading_t *out);

void battery_emit(const battery_reading_t *r);

#endif /* BATTERY_H */
