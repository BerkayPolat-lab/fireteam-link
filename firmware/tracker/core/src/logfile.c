/* Evaluation log files (decision 0041). */
#include "fl_tracker/logfile.h"

#include <dirent.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void fl_logfile_path(const fl_logfile_t *log, uint32_t index, char *out, size_t cap)
{
    snprintf(out, cap, "%s/L%06" PRIu32 ".CSV", log->dir, index % 1000000u);
}

/* Index of a name like "L000123.CSV", or -1. */
static long parse_name(const char *name)
{
    if (strlen(name) != 11 || name[0] != 'L' || strcmp(&name[7], ".CSV") != 0) {
        return -1;
    }
    long v = 0;
    for (int i = 1; i < 7; i++) {
        if (name[i] < '0' || name[i] > '9') {
            return -1;
        }
        v = v * 10 + (name[i] - '0');
    }
    return v;
}

static long file_size(const char *path)
{
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return -1;
    }
    long size = -1;
    if (fseek(f, 0, SEEK_END) == 0) {
        size = ftell(f);
    }
    fclose(f);
    return size;
}

bool fl_logfile_open(fl_logfile_t *log, const char *dir, uint32_t file_max_bytes,
                     uint32_t max_files, uint64_t now_ms)
{
    memset(log, 0, sizeof(*log));
    snprintf(log->dir, sizeof(log->dir), "%s", dir);
    log->file_max_bytes = file_max_bytes;
    log->max_files = max_files == 0 ? 1 : max_files;
    log->last_flush_ms = now_ms;
    DIR *d = opendir(dir);
    if (d == NULL) {
        return false;
    }
    long lowest = -1;
    long highest = -1;
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        long v = parse_name(e->d_name);
        if (v < 0) {
            continue;
        }
        if (lowest < 0 || v < lowest) {
            lowest = v;
        }
        if (v > highest) {
            highest = v;
        }
    }
    closedir(d);
    if (highest < 0) {
        log->first_index = log->index = 0;
        log->size = 0;
    } else {
        log->first_index = (uint32_t)lowest;
        log->index = (uint32_t)highest;
        char path[FL_LOGFILE_DIR_MAX + 16];
        fl_logfile_path(log, log->index, path, sizeof(path));
        long size = file_size(path);
        log->size = size < 0 ? 0u : (uint32_t)size;
        if (log->size >= log->file_max_bytes) {
            log->index++;
            log->size = 0;
        }
    }
    log->ready = true;
    return true;
}

/* Starts the next file and removes the oldest beyond max_files. */
static void rotate(fl_logfile_t *log)
{
    log->index++;
    log->size = 0;
    while (log->index - log->first_index + 1u > log->max_files) {
        char path[FL_LOGFILE_DIR_MAX + 16];
        fl_logfile_path(log, log->first_index, path, sizeof(path));
        remove(path);
        log->first_index++;
    }
}

static const char HEADER[] = FL_LOG_FORMAT_HEADER "\n";
#define HEADER_LEN (sizeof(HEADER) - 1u)

static bool append(fl_logfile_t *log, const char *data, size_t len)
{
    char path[FL_LOGFILE_DIR_MAX + 16];
    fl_logfile_path(log, log->index, path, sizeof(path));
    FILE *f = fopen(path, "ab");
    if (f == NULL) {
        return false;
    }
    bool ok = true;
    if (log->size == 0) {
        ok = fwrite(HEADER, 1, HEADER_LEN, f) == HEADER_LEN;
        log->size += (uint32_t)HEADER_LEN;
    }
    ok = ok && fwrite(data, 1, len, f) == len;
    ok = (fclose(f) == 0) && ok;
    log->size += (uint32_t)len;
    return ok;
}

/* True if `bytes` more fit in the current file, counting the header a new file starts with. */
static bool fits(const fl_logfile_t *log, size_t bytes)
{
    size_t used = log->size == 0 ? HEADER_LEN : log->size;
    return used + bytes <= log->file_max_bytes;
}

void fl_logfile_flush(fl_logfile_t *log, uint64_t now_ms)
{
    log->last_flush_ms = now_ms;
    if (!log->ready || log->len == 0) {
        return;
    }
    /* Whole lines only, so a file never ends in the middle of a record and never grows past its
     * limit, except for a single line longer than a whole file, which gets a file of its own. */
    size_t start = 0;
    while (start < log->len) {
        size_t end = start;
        while (end < log->len) {
            const char *nl = memchr(&log->buf[end], '\n', log->len - end);
            size_t line_end = (size_t)(nl - log->buf) + 1u;
            if (!fits(log, line_end - start)) {
                break;
            }
            end = line_end;
        }
        if (end == start) {
            if (log->size > 0) {
                rotate(log); /* the next line does not fit here: start a new file */
                continue;
            }
            const char *nl = memchr(&log->buf[start], '\n', log->len - start);
            end = (size_t)(nl - log->buf) + 1u; /* an over-long line in an empty file */
        }
        if (!append(log, &log->buf[start], end - start)) {
            log->write_errors++;
        }
        start = end;
        if (log->size >= log->file_max_bytes) {
            rotate(log);
        }
    }
    log->len = 0;
}

void fl_logfile_write(fl_logfile_t *log, const char *line, bool urgent, uint64_t now_ms)
{
    size_t n = strlen(line);
    if (n + 1u > FL_LOGFILE_BUFFER) {
        log->dropped_lines++;
        return;
    }
    if (log->len + n + 1u > FL_LOGFILE_BUFFER) {
        fl_logfile_flush(log, now_ms);
    }
    memcpy(&log->buf[log->len], line, n);
    log->buf[log->len + n] = '\n';
    log->len += n + 1u;
    if (urgent || log->len > FL_LOGFILE_BUFFER * 3u / 4u) {
        fl_logfile_flush(log, now_ms);
    }
}

void fl_logfile_poll(fl_logfile_t *log, uint64_t now_ms)
{
    if (now_ms - log->last_flush_ms >= FL_LOGFILE_FLUSH_MS) {
        fl_logfile_flush(log, now_ms);
    }
}
