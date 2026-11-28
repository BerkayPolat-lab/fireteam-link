/*
 * NMEA 0183 reader and parser for the UC6580 GNSS receiver (decision 0023).
 *
 * Only RMC and GGA are used, from any talker (GP, GN, GL, GA, GB, BD). Coordinates are kept as
 * integer 1e-7 degree and speed as cm/s, with no floating point, so they go straight into the
 * STATUS body. A fix is valid only when RMC reports status A, GGA reports a non-zero fix quality
 * for the same second, the date and time are valid, and both sentences are fresh
 * (spec section 3.3, decision 0012).
 */
#ifndef FL_NMEA_H
#define FL_NMEA_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* NMEA allows 82 characters including $ and CR LF; receivers sometimes exceed it slightly. */
#define FL_NMEA_MAX_SENTENCE 96u
/* RMC and GGA older than this no longer describe the current fix. */
#define FL_NMEA_FRESH_MS 2000u
#define FL_NMEA_HDOP_UNKNOWN 0xFFu

typedef enum {
    FL_NMEA_OK = 0,          /* RMC or GGA parsed into the state */
    FL_NMEA_IGNORED,         /* valid checksum, sentence type not used */
    FL_NMEA_BAD_CHECKSUM,    /* checksum present but wrong */
    FL_NMEA_MALFORMED,       /* no checksum, truncated, or a field out of range */
} fl_nmea_result_t;

/* Collects bytes into complete sentences. */
typedef struct {
    char buf[FL_NMEA_MAX_SENTENCE + 1];
    size_t len;
    bool active;
    uint32_t overflows;
    uint32_t truncated;
} fl_nmea_reader_t;

typedef struct {
    /* From RMC */
    bool rmc_seen;
    bool rmc_active;          /* status A and mode not N */
    bool time_valid;          /* RMC date and time parsed */
    int32_t rmc_tod_s;        /* second of day, -1 unknown */
    uint32_t rmc_unix_s;
    int32_t lat_e7;
    int32_t lon_e7;
    uint16_t speed_cms;
    uint32_t rmc_at_ms;
    /* From GGA */
    bool gga_seen;
    uint8_t gga_quality;
    int32_t gga_tod_s;
    uint8_t sats;
    uint8_t hdop_x10;
    uint32_t gga_at_ms;
    /* Counters for the health record */
    uint32_t sentences;
    uint32_t checksum_errors;
    uint32_t malformed;
    uint32_t ignored;
} fl_gnss_state_t;

typedef struct {
    bool fix_valid;
    uint32_t fix_time;   /* Unix seconds, 0 when there is no fix */
    int32_t lat_e7;      /* 0 when there is no fix */
    int32_t lon_e7;
    uint16_t speed_cms;
    uint8_t hdop_x10;    /* FL_NMEA_HDOP_UNKNOWN when unknown */
    uint8_t sats;
} fl_fix_t;

void fl_nmea_reader_init(fl_nmea_reader_t *reader);

/* Feeds one byte. Returns a NUL-terminated sentence ("$...*hh", without CR LF) when one
 * completes, or NULL. The pointer stays valid until the next call. */
const char *fl_nmea_reader_push(fl_nmea_reader_t *reader, char c);

void fl_gnss_state_init(fl_gnss_state_t *state);

/* Parses one sentence received at `now_ms` and updates the state and its counters. */
fl_nmea_result_t fl_nmea_parse(const char *sentence, uint32_t now_ms, fl_gnss_state_t *state);

/* The fix to report at `now_ms`. Without a valid, fresh fix, every position field is zero. */
void fl_gnss_fix(const fl_gnss_state_t *state, uint32_t now_ms, fl_fix_t *fix);

/* Days since 1970-01-01 for a proleptic Gregorian date. */
int64_t fl_days_from_civil(int32_t year, uint32_t month, uint32_t day);

#ifdef __cplusplus
}
#endif

#endif /* FL_NMEA_H */
