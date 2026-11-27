/*
 * Evaluation log files with RAM buffering and rotation (decision 0041, protocol/tracker-log.md).
 *
 * Plain stdio and dirent, so the same code writes to a host directory in the tests and to the
 * LittleFS partition mounted through the ESP-IDF VFS on the board. Lines are buffered in RAM and
 * written every FL_LOGFILE_FLUSH_MS, when the buffer is nearly full, and at once for urgent lines
 * (urgent events and state transitions). Every flush opens, appends, and closes the file, so
 * LittleFS commits it; a power cut loses at most the unflushed buffer.
 * Files are <dir>/L000123.CSV; each starts with the format header line. When a file reaches its
 * size limit the next one is started, and the oldest is removed beyond `max_files`.
 */
#ifndef FL_TRACKER_LOGFILE_H
#define FL_TRACKER_LOGFILE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define FL_LOG_FORMAT_HEADER "#fl-tracker-log,1"
#define FL_LOGFILE_FLUSH_MS 10000u
#define FL_LOGFILE_BUFFER 4096u
#define FL_LOGFILE_DIR_MAX 48u

typedef struct {
    char dir[FL_LOGFILE_DIR_MAX];
    uint32_t file_max_bytes;
    uint32_t max_files;
    char buf[FL_LOGFILE_BUFFER];
    size_t len;
    uint64_t last_flush_ms;
    uint32_t first_index; /* oldest file on disk */
    uint32_t index;       /* file being written */
    uint32_t size;        /* bytes in that file */
    uint32_t write_errors;
    uint32_t dropped_lines;
    bool ready;
} fl_logfile_t;

/* Finds the existing files in `dir` and continues the newest one if it has room. */
bool fl_logfile_open(fl_logfile_t *log, const char *dir, uint32_t file_max_bytes,
                     uint32_t max_files, uint64_t now_ms);

/* Appends one line (without its newline). */
void fl_logfile_write(fl_logfile_t *log, const char *line, bool urgent, uint64_t now_ms);

/* Flushes when FL_LOGFILE_FLUSH_MS have passed since the last flush. */
void fl_logfile_poll(fl_logfile_t *log, uint64_t now_ms);

void fl_logfile_flush(fl_logfile_t *log, uint64_t now_ms);

/* Path of file `index`, for dumping. */
void fl_logfile_path(const fl_logfile_t *log, uint32_t index, char *out, size_t cap);

#ifdef __cplusplus
}
#endif

#endif /* FL_TRACKER_LOGFILE_H */
