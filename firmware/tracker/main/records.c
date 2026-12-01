#include "records.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"

static SemaphoreHandle_t s_lock;
/* Shared under s_lock so long state and health records do not consume each caller's stack. */
static char s_line[1024];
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
    xSemaphoreTake(s_lock, portMAX_DELAY);
    va_list args;
    va_start(args, fmt);
    int n = vsnprintf(s_line, sizeof(s_line), fmt, args);
    va_end(args);
    if (n < 0) {
        xSemaphoreGive(s_lock);
        return;
    }
    if ((size_t)n >= sizeof(s_line)) {
        fputs("@{\"t\":\"error\",\"what\":\"records\",\"err\":\"record too long\"}\n", stdout);
    } else {
        printf("@{%s}\n", s_line);
    }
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
