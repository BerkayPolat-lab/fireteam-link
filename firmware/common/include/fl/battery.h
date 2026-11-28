/*
 * Battery voltage correction, charge percentage, and the low-battery threshold (decision 0025).
 *
 * The board divides the battery voltage before the ADC; the firmware multiplies the calibrated
 * pin voltage by the nominal divider ratio and then applies a two-point correction measured per
 * board with a multimeter. STATUS carries `battery_mv`; the percentage is for the tracker's own
 * display and the low-battery flag.
 *
 * The percentage table and FL_BATTERY_LOW_MV are provisional until the Phase 2 battery-life run
 * (P2-R05) measures the team's pack under the field load; the decision record holds the values
 * that replace them.
 */
#ifndef FL_BATTERY_H
#define FL_BATTERY_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Divider ratio of the Wireless Tracker V2 battery sense circuit, times 1000: the nominal 4.9
 * times Meshtastic's empirical 1.045 for this board (decision 0025). The per-board correction
 * removes what remains. */
#define FL_BATTERY_DIVIDER_X1000 5120u
/* LOW_BATTERY is set below this voltage. Provisional, see the decision record. */
#define FL_BATTERY_LOW_MV 3550u
/* Readings averaged per measurement. */
#define FL_BATTERY_SAMPLES 16u

typedef struct {
    int32_t gain_ppm;  /* 1000000 is a gain of exactly 1 */
    int32_t offset_mv;
} fl_battery_cal_t;

#define FL_BATTERY_CAL_IDENTITY ((fl_battery_cal_t){1000000, 0})

typedef struct {
    uint16_t mv;
    uint8_t percent;
} fl_battery_point_t;

/* Applies a per-board correction to an uncorrected battery voltage; clamped to 0..65535. */
uint16_t fl_battery_apply_cal(uint32_t raw_mv, const fl_battery_cal_t *cal);

/* Battery voltage from the calibrated ADC pin voltage: the divider ratio, then the correction. */
uint16_t fl_battery_mv(uint32_t pin_mv, const fl_battery_cal_t *cal);

/* Two-point correction from two (tracker reading, multimeter reading) pairs, both before any
 * correction. Returns false if the readings are equal or the result is out of range. */
bool fl_battery_cal_from_points(uint16_t read_lo, uint16_t meter_lo, uint16_t read_hi,
                                uint16_t meter_hi, fl_battery_cal_t *cal);

/* Charge percentage by linear interpolation in the table; 0 for 0 mV (unavailable). */
uint8_t fl_battery_percent(uint16_t mv);

/* True when a reading is available and below FL_BATTERY_LOW_MV. */
bool fl_battery_low(uint16_t mv);

/* The mapping table, lowest voltage first, for tests and the health record. */
const fl_battery_point_t *fl_battery_table(unsigned *count);

#ifdef __cplusplus
}
#endif

#endif /* FL_BATTERY_H */
