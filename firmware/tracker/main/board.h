/* Board power rails and identity for the Wireless Tracker V2 (decision 0021). */
#ifndef BOARD_H
#define BOARD_H

#include <stdbool.h>
#include <stdint.h>

/* Configures the power and backlight pins and switches Vext on. */
void board_init(void);

/* Vext powers the GNSS, its LNA, and the display. */
void board_vext(bool on);

/* Display backlight; the Phase 2 field load switches it to model the display's wake time. */
void board_backlight(bool on);

/* One byte that tells bench trackers apart before provisioning: the last byte of the MAC. */
uint8_t board_sender_id(void);

#endif /* BOARD_H */
