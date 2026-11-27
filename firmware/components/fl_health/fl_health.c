#include "fl_health.h"

#include <inttypes.h>
#include <stdio.h>

#include "esp_heap_caps.h"
#include "esp_system.h"
#include "esp_timer.h"

static TaskHandle_t s_tasks[FL_HEALTH_MAX_TASKS];
static size_t s_task_count;

void fl_health_watch(TaskHandle_t task)
{
    if (task != NULL && s_task_count < FL_HEALTH_MAX_TASKS) {
        s_tasks[s_task_count++] = task;
    }
}

const char *fl_health_reset_reason(void)
{
    switch (esp_reset_reason()) {
    case ESP_RST_POWERON: return "poweron";
    case ESP_RST_EXT: return "external";
    case ESP_RST_SW: return "software";
    case ESP_RST_PANIC: return "panic";
    case ESP_RST_INT_WDT: return "int_wdt";
    case ESP_RST_TASK_WDT: return "task_wdt";
    case ESP_RST_WDT: return "other_wdt";
    case ESP_RST_DEEPSLEEP: return "deepsleep";
    case ESP_RST_BROWNOUT: return "brownout";
    case ESP_RST_SDIO: return "sdio";
    case ESP_RST_USB: return "usb";
    case ESP_RST_JTAG: return "jtag";
    case ESP_RST_EFUSE: return "efuse";
    case ESP_RST_PWR_GLITCH: return "power_glitch";
    case ESP_RST_CPU_LOCKUP: return "cpu_lockup";
    default: return "unknown";
    }
}

static size_t append(char *buf, size_t cap, size_t len, int written)
{
    if (written < 0) {
        return len;
    }
    size_t next = len + (size_t)written;
    return next < cap ? next : cap - 1;
}

size_t fl_health_format(char *buf, size_t cap, const char *extra)
{
    if (cap == 0) {
        return 0;
    }
    size_t len = 0;
    len = append(buf, cap, len,
                 snprintf(buf, cap,
                          "{\"t\":\"health\",\"uptime_ms\":%" PRId64 ",\"reset\":\"%s\","
                          "\"heap_free\":%" PRIu32 ",\"heap_min\":%" PRIu32 ",\"stack_min\":{",
                          esp_timer_get_time() / 1000, fl_health_reset_reason(),
                          (uint32_t)esp_get_free_heap_size(),
                          (uint32_t)esp_get_minimum_free_heap_size()));
    for (size_t i = 0; i < s_task_count; i++) {
        len = append(buf, cap, len,
                     snprintf(buf + len, cap - len, "%s\"%s\":%u", i ? "," : "",
                              pcTaskGetName(s_tasks[i]),
                              (unsigned)uxTaskGetStackHighWaterMark(s_tasks[i])));
    }
    len = append(buf, cap, len,
                 snprintf(buf + len, cap - len, "}%s%s}", extra && extra[0] ? "," : "",
                          extra ? extra : ""));
    return len;
}
