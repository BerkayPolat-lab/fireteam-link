#include "records.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"

static SemaphoreHandle_t s_lock;
/* Radio, inputs, and health records stream by default; the 1 Hz and 50 Hz sensor streams are
 * switched on by the bench scripts that need them. */
static volatile bool s_streaming[STREAM_COUNT] = {
    [STREAM_RADIO] = true, [STREAM_INPUTS] = true, [STREAM_HEALTH] = true,
};
static const char *const NAMES[STREAM_COUNT] = {"gnss", "imu", "bat", "radio", "inputs", "health"};

void records_init(void)
{
    s_lock = xSemaphoreCreateMutex();
}

void records_emit(const char *fmt, ...)
{
    char line[512];
    va_list args;
    va_start(args, fmt);
    int n = vsnprintf(line, sizeof(line), fmt, args);
    va_end(args);
    if (n < 0) {
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    printf("@{%s}\n", line);
    fflush(stdout);
    xSemaphoreGive(s_lock);
}

bool records_streaming(stream_t stream)
{
    return stream < STREAM_COUNT && s_streaming[stream];
}

void records_set_streaming(stream_t stream, bool on)
{
    if (stream < STREAM_COUNT) {
        s_streaming[stream] = on;
    }
}

stream_t records_stream_by_name(const char *name)
{
    for (int i = 0; i < STREAM_COUNT; i++) {
        if (strcmp(NAMES[i], name) == 0) {
            return (stream_t)i;
        }
    }
    return STREAM_COUNT;
}
