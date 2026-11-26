/* Bring-up application modes, shared with the bench console. */
#ifndef APP_H
#define APP_H

#include <stdbool.h>
#include <stdint.h>

typedef enum {
    APP_MODE_LOAD = 0, /* field load: a bench packet every 10 s, receive, backlight cycle */
    APP_MODE_ECHO,     /* retransmit every packet received, for the gateway loopback check */
    APP_MODE_IDLE,     /* receive only */
    APP_MODE_COUNT
} app_mode_t;

void app_set_mode(app_mode_t mode);
app_mode_t app_mode(void);
const char *app_mode_name(app_mode_t mode);
app_mode_t app_mode_by_name(const char *name);

/* Queues one bench packet of this kind; false if the transmit queue is full. */
bool app_send_bench_packet(uint8_t kind);

/* Asks the radio task, the only code allowed to touch the radio, to emit a "radio" dump record. */
void app_request_radio_dump(void);

/* Emits a health record now. */
void app_emit_health(void);

#endif /* APP_H */
