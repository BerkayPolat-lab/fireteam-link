#include "fl/nmea.h"

#include <string.h>

#define MAX_FIELDS 24

void fl_nmea_reader_init(fl_nmea_reader_t *reader)
{
    memset(reader, 0, sizeof(*reader));
}

const char *fl_nmea_reader_push(fl_nmea_reader_t *reader, char c)
{
    if (c == '$') {
        if (reader->active && reader->len > 0) {
            reader->truncated++;
        }
        reader->active = true;
        reader->len = 0;
        reader->buf[reader->len++] = c;
        return NULL;
    }
    if (!reader->active) {
        return NULL;
    }
    if (c == '\r' || c == '\n') {
        reader->active = false;
        reader->buf[reader->len] = '\0';
        return reader->buf;
    }
    if (reader->len >= FL_NMEA_MAX_SENTENCE) {
        reader->overflows++;
        reader->active = false;
        reader->len = 0;
        return NULL;
    }
    reader->buf[reader->len++] = c;
    return NULL;
}

void fl_gnss_state_init(fl_gnss_state_t *state)
{
    memset(state, 0, sizeof(*state));
    state->rmc_tod_s = -1;
    state->gga_tod_s = -1;
    state->hdop_x10 = FL_NMEA_HDOP_UNKNOWN;
}

static int hex_value(char c)
{
    if (c >= '0' && c <= '9') {
        return c - '0';
    }
    if (c >= 'A' && c <= 'F') {
        return c - 'A' + 10;
    }
    if (c >= 'a' && c <= 'f') {
        return c - 'a' + 10;
    }
    return -1;
}

static bool is_digit(char c)
{
    return c >= '0' && c <= '9';
}

/* Unsigned decimal "123.4567": integer part and up to `frac_digits` fraction digits, scaled by
 * 10^frac_digits (missing digits are zero, extra digits are truncated). False if malformed. */
static bool parse_fixed(const char *s, size_t len, unsigned frac_digits, int64_t *out)
{
    if (len == 0) {
        return false;
    }
    int64_t value = 0;
    size_t i = 0;
    bool any = false;
    while (i < len && is_digit(s[i])) {
        if (value > 100000000000LL) {
            return false;
        }
        value = value * 10 + (s[i] - '0');
        i++;
        any = true;
    }
    unsigned used = 0;
    if (i < len && s[i] == '.') {
        i++;
        while (i < len && is_digit(s[i])) {
            if (used < frac_digits) {
                value = value * 10 + (s[i] - '0');
                used++;
            }
            i++;
            any = true;
        }
    }
    if (i != len || !any) {
        return false;
    }
    for (; used < frac_digits; used++) {
        value *= 10;
    }
    *out = value;
    return true;
}

static bool parse_uint(const char *s, size_t len, uint32_t max, uint32_t *out)
{
    if (len == 0 || len > 9) {
        return false;
    }
    uint32_t value = 0;
    for (size_t i = 0; i < len; i++) {
        if (!is_digit(s[i])) {
            return false;
        }
        value = value * 10u + (uint32_t)(s[i] - '0');
    }
    if (value > max) {
        return false;
    }
    *out = value;
    return true;
}

static bool parse_two(const char *s, uint32_t max, uint32_t *out)
{
    return parse_uint(s, 2, max, out);
}

/* "hhmmss[.sss]" to second of day. */
static bool parse_time(const char *s, size_t len, int32_t *tod)
{
    uint32_t h, m, sec;
    if (len < 6 || !parse_two(s, 23, &h) || !parse_two(s + 2, 59, &m) ||
        !parse_two(s + 4, 60, &sec)) {
        return false;
    }
    if (len > 6) {
        int64_t ignored;
        if (s[6] != '.' || !parse_fixed(s + 6, len - 6, 3, &ignored)) {
            return false;
        }
    }
    *tod = (int32_t)(h * 3600u + m * 60u + sec);
    return true;
}

int64_t fl_days_from_civil(int32_t year, uint32_t month, uint32_t day)
{
    int64_t y = (int64_t)year - (month <= 2 ? 1 : 0);
    int64_t era = (y >= 0 ? y : y - 399) / 400;
    int64_t yoe = y - era * 400;
    int64_t mp = (int64_t)(month > 2 ? month - 3 : month + 9);
    int64_t doy = (153 * mp + 2) / 5 + (int64_t)day - 1;
    int64_t doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    return era * 146097 + doe - 719468;
}

/* "ddmmyy" to days since the epoch; years are 2000 to 2099. */
static bool parse_date(const char *s, size_t len, int64_t *days)
{
    uint32_t d, mo, y;
    if (len != 6 || !parse_two(s, 31, &d) || !parse_two(s + 2, 12, &mo) ||
        !parse_two(s + 4, 99, &y) || d == 0 || mo == 0) {
        return false;
    }
    static const uint8_t month_days[12] = {31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    uint32_t year = 2000u + y;
    bool leap = (year % 4u == 0u && year % 100u != 0u) || year % 400u == 0u;
    if (d > month_days[mo - 1] || (mo == 2 && d == 29 && !leap)) {
        return false;
    }
    *days = fl_days_from_civil((int32_t)year, mo, d);
    return true;
}

/* "ddmm.mmmm" or "dddmm.mmmm" with its hemisphere to 1e-7 degree. */
static bool parse_coord(const char *s, size_t len, char hemi, unsigned deg_digits, char pos,
                        char neg, int32_t *out)
{
    if (len < deg_digits + 2 || (hemi != pos && hemi != neg)) {
        return false;
    }
    uint32_t deg;
    if (!parse_uint(s, deg_digits, deg_digits == 2 ? 90u : 180u, &deg)) {
        return false;
    }
    int64_t minutes_e7;
    if (!parse_fixed(s + deg_digits, len - deg_digits, 7, &minutes_e7) ||
        minutes_e7 >= 600000000LL) {
        return false;
    }
    /* minutes * 1e7 / 60, rounded to nearest. */
    int64_t value = (int64_t)deg * 10000000LL + (minutes_e7 + 30) / 60;
    int64_t limit = deg_digits == 2 ? 900000000LL : 1800000000LL;
    if (value > limit) {
        return false;
    }
    *out = (int32_t)(hemi == neg ? -value : value);
    return true;
}

typedef struct {
    const char *ptr[MAX_FIELDS];
    size_t len[MAX_FIELDS];
    size_t count;
} fields_t;

static void split(const char *body, size_t body_len, fields_t *f)
{
    f->count = 0;
    size_t start = 0;
    for (size_t i = 0; i <= body_len && f->count < MAX_FIELDS; i++) {
        if (i == body_len || body[i] == ',') {
            f->ptr[f->count] = body + start;
            f->len[f->count] = i - start;
            f->count++;
            start = i + 1;
        }
    }
}

static fl_nmea_result_t parse_rmc(const fields_t *f, uint32_t now_ms, fl_gnss_state_t *st)
{
    /* 0 type, 1 time, 2 status, 3 lat, 4 N/S, 5 lon, 6 E/W, 7 speed kn, 8 course, 9 date,
     * 10 magvar, 11 E/W, 12 mode (NMEA 2.3+), 13 nav status (4.1+) */
    if (f->count < 10 || f->len[2] != 1) {
        return FL_NMEA_MALFORMED;
    }
    char status = f->ptr[2][0];
    if (status != 'A' && status != 'V') {
        return FL_NMEA_MALFORMED;
    }
    bool active = status == 'A';
    if (f->count > 12 && f->len[12] == 1 && f->ptr[12][0] == 'N') {
        active = false;
    }
    int32_t tod = -1;
    int64_t days = 0;
    bool time_ok = f->len[1] > 0 && parse_time(f->ptr[1], f->len[1], &tod);
    bool date_ok = f->len[9] > 0 && parse_date(f->ptr[9], f->len[9], &days);
    if ((f->len[1] > 0 && !time_ok) || (f->len[9] > 0 && !date_ok)) {
        return FL_NMEA_MALFORMED;
    }
    int32_t lat = 0;
    int32_t lon = 0;
    uint16_t speed = 0;
    if (active) {
        if (f->len[4] != 1 || f->len[6] != 1 ||
            !parse_coord(f->ptr[3], f->len[3], f->ptr[4][0], 2, 'N', 'S', &lat) ||
            !parse_coord(f->ptr[5], f->len[5], f->ptr[6][0], 3, 'E', 'W', &lon)) {
            return FL_NMEA_MALFORMED;
        }
        if (f->len[7] > 0) {
            int64_t knots_milli;
            if (!parse_fixed(f->ptr[7], f->len[7], 3, &knots_milli)) {
                return FL_NMEA_MALFORMED;
            }
            /* 1 knot = 1852 m / 3600 s = 51.444 cm/s, so cm/s = knots_milli * 463 / 9000. */
            int64_t cms = (knots_milli * 463 + 4500) / 9000;
            speed = (uint16_t)(cms > 0xFFFF ? 0xFFFF : cms);
        }
    }
    st->rmc_seen = true;
    st->rmc_active = active;
    st->time_valid = time_ok && date_ok;
    st->rmc_tod_s = time_ok ? tod : -1;
    st->rmc_unix_s = st->time_valid ? (uint32_t)(days * 86400 + tod) : 0;
    st->lat_e7 = lat;
    st->lon_e7 = lon;
    st->speed_cms = speed;
    st->rmc_at_ms = now_ms;
    return FL_NMEA_OK;
}

static fl_nmea_result_t parse_gga(const fields_t *f, uint32_t now_ms, fl_gnss_state_t *st)
{
    /* 0 type, 1 time, 2 lat, 3 N/S, 4 lon, 5 E/W, 6 quality, 7 sats, 8 hdop, ... */
    if (f->count < 9) {
        return FL_NMEA_MALFORMED;
    }
    int32_t tod = -1;
    if (f->len[1] > 0 && !parse_time(f->ptr[1], f->len[1], &tod)) {
        return FL_NMEA_MALFORMED;
    }
    uint32_t quality = 0;
    if (f->len[6] > 0 && !parse_uint(f->ptr[6], f->len[6], 9, &quality)) {
        return FL_NMEA_MALFORMED;
    }
    uint32_t sats = 0;
    if (f->len[7] > 0 && !parse_uint(f->ptr[7], f->len[7], 255, &sats)) {
        return FL_NMEA_MALFORMED;
    }
    uint8_t hdop = FL_NMEA_HDOP_UNKNOWN;
    if (f->len[8] > 0) {
        int64_t hdop_x10;
        if (!parse_fixed(f->ptr[8], f->len[8], 1, &hdop_x10)) {
            return FL_NMEA_MALFORMED;
        }
        hdop = (uint8_t)(hdop_x10 > 254 ? 254 : hdop_x10);
    }
    st->gga_seen = true;
    st->gga_quality = (uint8_t)quality;
    st->gga_tod_s = tod;
    st->sats = (uint8_t)sats;
    st->hdop_x10 = hdop;
    st->gga_at_ms = now_ms;
    return FL_NMEA_OK;
}

fl_nmea_result_t fl_nmea_parse(const char *sentence, uint32_t now_ms, fl_gnss_state_t *state)
{
    size_t len = strlen(sentence);
    const char *star = strrchr(sentence, '*');
    if (len < 7 || sentence[0] != '$' || star == NULL || (size_t)(star - sentence) + 3 != len) {
        state->malformed++;
        return FL_NMEA_MALFORMED;
    }
    int hi = hex_value(star[1]);
    int lo = hex_value(star[2]);
    if (hi < 0 || lo < 0) {
        state->malformed++;
        return FL_NMEA_MALFORMED;
    }
    uint8_t sum = 0;
    for (const char *p = sentence + 1; p < star; p++) {
        sum ^= (uint8_t)*p;
    }
    if (sum != (uint8_t)(hi * 16 + lo)) {
        state->checksum_errors++;
        return FL_NMEA_BAD_CHECKSUM;
    }
    fields_t f;
    split(sentence + 1, (size_t)(star - sentence) - 1, &f);
    if (f.len[0] != 5) {
        state->ignored++;
        return FL_NMEA_IGNORED;
    }
    const char *type = f.ptr[0] + 2;
    fl_nmea_result_t result;
    if (memcmp(type, "RMC", 3) == 0) {
        result = parse_rmc(&f, now_ms, state);
    } else if (memcmp(type, "GGA", 3) == 0) {
        result = parse_gga(&f, now_ms, state);
    } else {
        state->ignored++;
        return FL_NMEA_IGNORED;
    }
    if (result == FL_NMEA_OK) {
        state->sentences++;
    } else {
        state->malformed++;
    }
    return result;
}

static bool fresh(bool seen, uint32_t at_ms, uint32_t now_ms)
{
    return seen && (uint32_t)(now_ms - at_ms) <= FL_NMEA_FRESH_MS;
}

void fl_gnss_fix(const fl_gnss_state_t *state, uint32_t now_ms, fl_fix_t *fix)
{
    memset(fix, 0, sizeof(*fix));
    fix->hdop_x10 = FL_NMEA_HDOP_UNKNOWN;
    bool gga_fresh = fresh(state->gga_seen, state->gga_at_ms, now_ms);
    if (gga_fresh) {
        fix->sats = state->sats;
        fix->hdop_x10 = state->hdop_x10;
    }
    bool valid = fresh(state->rmc_seen, state->rmc_at_ms, now_ms) && gga_fresh &&
                 state->rmc_active && state->time_valid && state->gga_quality > 0 &&
                 state->rmc_tod_s >= 0 && state->rmc_tod_s == state->gga_tod_s &&
                 state->rmc_unix_s != 0;
    if (!valid) {
        return;
    }
    fix->fix_valid = true;
    fix->fix_time = state->rmc_unix_s;
    fix->lat_e7 = state->lat_e7;
    fix->lon_e7 = state->lon_e7;
    fix->speed_cms = state->speed_cms;
}
