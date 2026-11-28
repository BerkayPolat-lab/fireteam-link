#include "evlog.h"

#include <stdio.h>
#include <string.h>

#include "esp_littlefs.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "fl_tracker/logfile.h"
#include "freertos/FreeRTOS.h"
#include "freertos/message_buffer.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "records.h"

static const char *TAG = "evlog";

#define LOG_DIR "/log"
#define LOG_PARTITION "fl_log"
/* 20 files of 256 KiB: 5 MiB, more than two 12 h sessions at the measured rate
 * (protocol/tracker-log.md), inside the 5.9 MiB partition with room for LittleFS metadata. */
#define FILE_MAX_BYTES (256u * 1024u)
#define MAX_FILES 20u
#define EVLOG_LINE_MAX 200u
#define BUFFER_BYTES 8192u

static fl_logfile_t s_log;
static bool s_ready;
static MessageBufferHandle_t s_buffer;
static SemaphoreHandle_t s_lock;
static volatile bool s_streaming;
static volatile uint32_t s_dropped;

static uint64_t now_ms(void)
{
    return (uint64_t)(esp_timer_get_time() / 1000);
}

static void log_task(void *arg)
{
    (void)arg;
    static char line[EVLOG_LINE_MAX + 2];
    for (;;) {
        size_t n = xMessageBufferReceive(s_buffer, line, sizeof(line) - 1u, pdMS_TO_TICKS(1000));
        xSemaphoreTake(s_lock, portMAX_DELAY);
        if (n > 1) {
            line[n] = '\0';
            fl_logfile_write(&s_log, &line[1], line[0] != 0, now_ms());
        }
        fl_logfile_poll(&s_log, now_ms());
        xSemaphoreGive(s_lock);
    }
}

esp_err_t evlog_start(void)
{
    const esp_vfs_littlefs_conf_t conf = {
        .base_path = LOG_DIR,
        .partition_label = LOG_PARTITION,
        .format_if_mount_failed = true,
        .dont_mount = false,
    };
    esp_err_t err = esp_vfs_littlefs_register(&conf);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "fl_log mount failed: %s", esp_err_to_name(err));
        return err;
    }
    if (!fl_logfile_open(&s_log, LOG_DIR, FILE_MAX_BYTES, MAX_FILES, now_ms())) {
        return ESP_FAIL;
    }
    s_lock = xSemaphoreCreateMutex();
    s_buffer = xMessageBufferCreate(BUFFER_BYTES);
    if (s_lock == NULL || s_buffer == NULL ||
        xTaskCreate(log_task, "evlog", 4096, NULL, 2, NULL) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    s_ready = true;
    return ESP_OK;
}

void evlog_write(const char *line, bool urgent)
{
    if (s_streaming) {
        records_emit("\"t\":\"log\",\"line\":\"%s\"", line);
    }
    if (!s_ready) {
        s_dropped++;
        return;
    }
    char msg[EVLOG_LINE_MAX + 1];
    size_t n = strnlen(line, EVLOG_LINE_MAX - 1u);
    msg[0] = urgent ? 1 : 0;
    memcpy(&msg[1], line, n);
    if (xMessageBufferSend(s_buffer, msg, n + 1u, 0) != n + 1u) {
        s_dropped++;
    }
}

void evlog_set_streaming(bool on)
{
    s_streaming = on;
}

uint32_t evlog_dropped(void)
{
    return s_dropped + s_log.dropped_lines + s_log.write_errors;
}

void evlog_list(void)
{
    if (!s_ready) {
        records_emit("\"t\":\"error\",\"what\":\"log\",\"err\":\"not mounted\"");
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    fl_logfile_flush(&s_log, now_ms());
    for (uint32_t i = s_log.first_index; i <= s_log.index; i++) {
        char path[FL_LOGFILE_DIR_MAX + 16];
        fl_logfile_path(&s_log, i, path, sizeof(path));
        FILE *f = fopen(path, "rb");
        if (f == NULL) {
            continue;
        }
        fseek(f, 0, SEEK_END);
        long size = ftell(f);
        fclose(f);
        records_emit("\"t\":\"log_file\",\"file\":%lu,\"bytes\":%ld", (unsigned long)i, size);
    }
    size_t total = 0, used = 0;
    esp_littlefs_info(LOG_PARTITION, &total, &used);
    records_emit("\"t\":\"log_fs\",\"total\":%u,\"used\":%u,\"dropped\":%lu", (unsigned)total,
                 (unsigned)used, (unsigned long)evlog_dropped());
    xSemaphoreGive(s_lock);
}

void evlog_dump(void)
{
    if (!s_ready) {
        records_emit("\"t\":\"error\",\"what\":\"log\",\"err\":\"not mounted\"");
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    fl_logfile_flush(&s_log, now_ms());
    unsigned long lines = 0;
    static char line[EVLOG_LINE_MAX + 64];
    for (uint32_t i = s_log.first_index; i <= s_log.index; i++) {
        char path[FL_LOGFILE_DIR_MAX + 16];
        fl_logfile_path(&s_log, i, path, sizeof(path));
        FILE *f = fopen(path, "r");
        if (f == NULL) {
            continue;
        }
        while (fgets(line, sizeof(line), f) != NULL) {
            line[strcspn(line, "\r\n")] = '\0';
            /* Log lines hold no quotes or backslashes (protocol/tracker-log.md). */
            records_emit("\"t\":\"log_line\",\"file\":%lu,\"line\":\"%s\"", (unsigned long)i,
                         line);
            lines++;
        }
        fclose(f);
    }
    records_emit("\"t\":\"log_end\",\"lines\":%lu", lines);
    xSemaphoreGive(s_lock);
}

void evlog_clear(void)
{
    if (!s_ready) {
        return;
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    for (uint32_t i = s_log.first_index; i <= s_log.index; i++) {
        char path[FL_LOGFILE_DIR_MAX + 16];
        fl_logfile_path(&s_log, i, path, sizeof(path));
        remove(path);
    }
    fl_logfile_open(&s_log, LOG_DIR, FILE_MAX_BYTES, MAX_FILES, now_ms());
    records_emit("\"t\":\"ok\",\"cmd\":\"log clear\"");
    xSemaphoreGive(s_lock);
}
