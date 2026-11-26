/*
 * Machine-readable records on the USB console (decision 0031).
 *
 * Every record is one line, "@" followed by a JSON object with a "t" field naming its kind, so
 * the bench scripts can pick records out of ordinary log lines.
 */
#ifndef RECORDS_H
#define RECORDS_H

#include <stdbool.h>

void records_init(void);

/* Writes "@{" fmt "}" and a newline atomically with respect to other records. */
void records_emit(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

typedef enum {
    STREAM_GNSS = 0,
    STREAM_IMU,
    STREAM_BATTERY,
    STREAM_RADIO,
    STREAM_INPUTS,
    STREAM_HEALTH,
    STREAM_COUNT
} stream_t;

bool records_streaming(stream_t stream);
void records_set_streaming(stream_t stream, bool on);
/* The stream with this name ("gnss", "imu", "bat", "radio", "inputs", "health"), or STREAM_COUNT. */
stream_t records_stream_by_name(const char *name);

#endif /* RECORDS_H */
