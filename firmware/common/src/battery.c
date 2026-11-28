#include "fl/battery.h"

/* Provisional single-cell LiPo curve under a light load; replaced by the P2-R05 measurement. */
static const fl_battery_point_t TABLE[] = {
    {3300, 0},  {3500, 5},  {3600, 10}, {3700, 25}, {3750, 40},  {3800, 50},
    {3850, 60}, {3900, 70}, {4000, 80}, {4100, 90}, {4200, 100},
};
#define TABLE_LEN (sizeof(TABLE) / sizeof(TABLE[0]))

const fl_battery_point_t *fl_battery_table(unsigned *count)
{
    *count = (unsigned)TABLE_LEN;
    return TABLE;
}

uint16_t fl_battery_mv(uint32_t pin_mv, const fl_battery_cal_t *cal)
{
    uint64_t raw = ((uint64_t)pin_mv * FL_BATTERY_DIVIDER_X1000 + 500u) / 1000u;
    return fl_battery_apply_cal(raw > 0xFFFFFFFFu ? 0xFFFFFFFFu : (uint32_t)raw, cal);
}

uint16_t fl_battery_apply_cal(uint32_t raw_mv, const fl_battery_cal_t *cal)
{
    int64_t corrected = ((int64_t)raw_mv * cal->gain_ppm + 500000) / 1000000 + cal->offset_mv;
    if (corrected < 0) {
        return 0;
    }
    return corrected > 0xFFFF ? 0xFFFF : (uint16_t)corrected;
}

bool fl_battery_cal_from_points(uint16_t read_lo, uint16_t meter_lo, uint16_t read_hi,
                                uint16_t meter_hi, fl_battery_cal_t *cal)
{
    if (read_hi == read_lo) {
        return false;
    }
    int64_t d_read = (int64_t)read_hi - read_lo;
    int64_t d_meter = (int64_t)meter_hi - meter_lo;
    int64_t gain_ppm = (d_meter * 1000000 + d_read / 2) / d_read;
    /* A correction outside 0.5 to 1.5 means a wiring or measurement mistake. */
    if (gain_ppm < 500000 || gain_ppm > 1500000) {
        return false;
    }
    int64_t offset = (int64_t)meter_lo - (read_lo * gain_ppm + 500000) / 1000000;
    if (offset < -1000 || offset > 1000) {
        return false;
    }
    cal->gain_ppm = (int32_t)gain_ppm;
    cal->offset_mv = (int32_t)offset;
    return true;
}

uint8_t fl_battery_percent(uint16_t mv)
{
    if (mv == 0 || mv <= TABLE[0].mv) {
        return 0;
    }
    if (mv >= TABLE[TABLE_LEN - 1].mv) {
        return 100;
    }
    for (unsigned i = 1; i < TABLE_LEN; i++) {
        if (mv <= TABLE[i].mv) {
            const fl_battery_point_t *a = &TABLE[i - 1];
            const fl_battery_point_t *b = &TABLE[i];
            uint32_t span = (uint32_t)(b->mv - a->mv);
            uint32_t rise = (uint32_t)(b->percent - a->percent);
            uint32_t pos = (uint32_t)(mv - a->mv);
            return (uint8_t)(a->percent + (pos * rise + span / 2) / span);
        }
    }
    return 100;
}

bool fl_battery_low(uint16_t mv)
{
    return mv != 0 && mv < FL_BATTERY_LOW_MV;
}
