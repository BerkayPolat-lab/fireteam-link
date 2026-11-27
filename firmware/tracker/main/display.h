/* ST7735S 160x80 display on SPI3, drawn from the core's screen (decision 0039, spec 9.2). */
#ifndef DISPLAY_H
#define DISPLAY_H

#include "esp_err.h"
#include "fl_tracker/ports.h"

/* Needs Vext on. Starts the display task. Without a display the tracker works on. */
esp_err_t display_start(void);

/* Shows this screen; only the latest one is drawn if several arrive together. Never blocks. */
void display_show(const fl_screen_t *screen);

/* Bench check: a one-pixel border and colour bars, to confirm the pins, offsets, and colours. */
void display_test(void);

#endif /* DISPLAY_H */
