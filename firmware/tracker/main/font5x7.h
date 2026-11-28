/* 5x7 bitmap font for the display, printable ASCII only. */
#ifndef FONT5X7_H
#define FONT5X7_H

#include <stdint.h>

#define FONT5X7_FIRST 0x20
#define FONT5X7_COUNT 95
#define FONT5X7_WIDTH 5
#define FONT5X7_HEIGHT 7

extern const uint8_t FONT5X7[FONT5X7_COUNT][FONT5X7_WIDTH];

#endif /* FONT5X7_H */
