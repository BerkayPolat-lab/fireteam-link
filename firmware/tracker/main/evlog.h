/*
 * The evaluation log on the fl_log LittleFS partition (decision 0041, protocol/tracker-log.md).
 *
 * The app task hands lines to a message buffer and never touches flash; the log task writes them
 * through fl_logfile (buffered, flushed every 10 s and at once for urgent lines, rotated by size).
 */
#ifndef EVLOG_H
#define EVLOG_H

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"

/* Mounts fl_log (formatting it if it has never been mounted) and starts the log task. */
esp_err_t evlog_start(void);

/* Queues one line (without its newline). Never blocks; a full buffer drops and counts the line. */
void evlog_write(const char *line, bool urgent);

/* Also echoes every line as a "log" record on the console (bench). */
void evlog_set_streaming(bool on);

/* Bench console: list the files, dump them as "log_line" records, or remove them all. */
void evlog_list(void);
void evlog_dump(void);
void evlog_clear(void);

/* Lines dropped because the buffer was full or a write failed, for the health record. */
uint32_t evlog_dropped(void);

#endif /* EVLOG_H */
