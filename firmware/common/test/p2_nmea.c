/* P2-R01: the NMEA parser reports fix validity, position, and speed (decisions 0023, 0012). */
#include <stdio.h>
#include <string.h>

#include "fl/nmea.h"
#include "fl_test.h"

#define REQ "P2-R01"
#define DEC "0023,0012"

/* Published NMEA examples with their original checksums. */
#define CLASSIC_RMC "$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A"
#define CLASSIC_GGA "$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47"

/* Builds "$<body>*hh" with the correct checksum. */
static const char *sentence(const char *body)
{
    static char buf[160];
    uint8_t sum = 0;
    for (const char *p = body; *p; p++) {
        sum ^= (uint8_t)*p;
    }
    snprintf(buf, sizeof(buf), "$%s*%02X", body, sum);
    return buf;
}

static fl_gnss_state_t st;

static void feed(const char *body, uint32_t now_ms)
{
    TEST_ASSERT_EQUAL_INT_MESSAGE(FL_NMEA_OK, fl_nmea_parse(sentence(body), now_ms, &st), body);
}

/* A UC6580-style epoch: GN talker, 2026-11-26 12:35:19 UTC. */
static void feed_valid_epoch(uint32_t now_ms)
{
    feed("GNRMC,123519.000,A,4807.03800,N,01131.00000,E,22.4,84.4,261126,,,A,V", now_ms);
    feed("GNGGA,123519.000,4807.03800,N,01131.00000,E,1,08,0.9,545.4,M,46.9,M,,", now_ms);
}

static void reset(void)
{
    fl_gnss_state_init(&st);
}

static void test_classic_sentences_checksums_and_fields(void)
{
    reset();
    TEST_ASSERT_EQUAL_INT(FL_NMEA_OK, fl_nmea_parse(CLASSIC_RMC, 1000, &st));
    TEST_ASSERT_EQUAL_INT(FL_NMEA_OK, fl_nmea_parse(CLASSIC_GGA, 1000, &st));
    TEST_ASSERT_EQUAL_INT32(481173000, st.lat_e7);
    TEST_ASSERT_EQUAL_INT32(115166667, st.lon_e7);
    TEST_ASSERT_EQUAL_UINT16(1152, st.speed_cms); /* 22.4 kn = 1152.4 cm/s */
    TEST_ASSERT_EQUAL_UINT8(8, st.sats);
    TEST_ASSERT_EQUAL_UINT8(9, st.hdop_x10);
    TEST_ASSERT_EQUAL_UINT8(1, st.gga_quality);
}

static void test_valid_fix(void)
{
    reset();
    feed_valid_epoch(5000);
    fl_fix_t fix;
    fl_gnss_fix(&st, 5100, &fix);
    TEST_ASSERT_TRUE(fix.fix_valid);
    TEST_ASSERT_EQUAL_UINT32(1795696519u, fix.fix_time);
    TEST_ASSERT_EQUAL_INT32(481173000, fix.lat_e7);
    TEST_ASSERT_EQUAL_INT32(115166667, fix.lon_e7);
    TEST_ASSERT_EQUAL_UINT16(1152, fix.speed_cms);
    TEST_ASSERT_EQUAL_UINT8(8, fix.sats);
    TEST_ASSERT_EQUAL_UINT8(9, fix.hdop_x10);
}

static void test_southern_and_western_hemispheres(void)
{
    reset();
    feed("GNRMC,000000.00,A,3352.1280,S,15112.5630,W,0.0,,010126,,,A", 0);
    TEST_ASSERT_EQUAL_INT32(-338688000, st.lat_e7);  /* 33 + 52.128 / 60 */
    TEST_ASSERT_EQUAL_INT32(-1512093833, st.lon_e7); /* 151 + 12.563 / 60, rounded */
    TEST_ASSERT_EQUAL_UINT16(0, st.speed_cms);
}

static void test_no_fix_reports_no_position(void)
{
    reset();
    feed("GNRMC,123520.000,V,,,,,,,261126,,,N,V", 0);
    feed("GNGGA,123520.000,,,,,0,00,99.9,,,,,,", 0);
    fl_fix_t fix;
    fl_gnss_fix(&st, 10, &fix);
    TEST_ASSERT_FALSE(fix.fix_valid);
    TEST_ASSERT_EQUAL_UINT32(0, fix.fix_time);
    TEST_ASSERT_EQUAL_INT32(0, fix.lat_e7);
    TEST_ASSERT_EQUAL_INT32(0, fix.lon_e7);
}

static void test_lost_fix_does_not_keep_the_old_position(void)
{
    reset();
    feed_valid_epoch(0);
    feed("GNRMC,123521.000,V,,,,,,,261126,,,N,V", 1000);
    feed("GNGGA,123521.000,,,,,0,00,99.9,,,,,,", 1000);
    fl_fix_t fix;
    fl_gnss_fix(&st, 1000, &fix);
    TEST_ASSERT_FALSE(fix.fix_valid);
    TEST_ASSERT_EQUAL_INT32(0, fix.lat_e7);
}

static void test_stale_sentences_are_no_fix(void)
{
    reset();
    feed_valid_epoch(0);
    fl_fix_t fix;
    fl_gnss_fix(&st, FL_NMEA_FRESH_MS, &fix);
    TEST_ASSERT_TRUE(fix.fix_valid);
    fl_gnss_fix(&st, FL_NMEA_FRESH_MS + 1, &fix);
    TEST_ASSERT_FALSE(fix.fix_valid); /* receiver unplugged or silent: no stale position */
}

static void test_valid_position_without_valid_date_is_no_fix(void)
{
    reset();
    feed("GNRMC,123519.000,A,4807.038,N,01131.000,E,0.1,,,,,A", 0);
    feed("GNGGA,123519.000,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,", 0);
    fl_fix_t fix;
    fl_gnss_fix(&st, 0, &fix);
    TEST_ASSERT_FALSE(fix.fix_valid);
}

static void test_gga_without_quality_is_no_fix(void)
{
    reset();
    feed("GNRMC,123519.000,A,4807.038,N,01131.000,E,0.1,,261126,,,A", 0);
    feed("GNGGA,123519.000,4807.038,N,01131.000,E,0,08,0.9,545.4,M,46.9,M,,", 0);
    fl_fix_t fix;
    fl_gnss_fix(&st, 0, &fix);
    TEST_ASSERT_FALSE(fix.fix_valid);
}

static void test_rmc_and_gga_from_different_seconds_is_no_fix(void)
{
    reset();
    feed("GNRMC,123519.000,A,4807.038,N,01131.000,E,0.1,,261126,,,A", 0);
    feed("GNGGA,123518.000,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,", 0);
    fl_fix_t fix;
    fl_gnss_fix(&st, 0, &fix);
    TEST_ASSERT_FALSE(fix.fix_valid);
}

static void test_mode_n_is_no_fix_even_with_status_a(void)
{
    reset();
    feed("GNRMC,123519.000,A,4807.038,N,01131.000,E,0.1,,261126,,,N", 0);
    feed("GNGGA,123519.000,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,", 0);
    fl_fix_t fix;
    fl_gnss_fix(&st, 0, &fix);
    TEST_ASSERT_FALSE(fix.fix_valid);
}

static void test_checksum_failure(void)
{
    reset();
    char bad[] = CLASSIC_RMC;
    bad[strlen(bad) - 1] = 'B';
    TEST_ASSERT_EQUAL_INT(FL_NMEA_BAD_CHECKSUM, fl_nmea_parse(bad, 0, &st));
    TEST_ASSERT_EQUAL_UINT32(1, st.checksum_errors);
    TEST_ASSERT_FALSE(st.rmc_seen);
}

static void test_truncated_sentences(void)
{
    reset();
    TEST_ASSERT_EQUAL_INT(FL_NMEA_MALFORMED,
                          fl_nmea_parse("$GPRMC,123519,A,4807.038,N,011", 0, &st));
    TEST_ASSERT_EQUAL_INT(FL_NMEA_MALFORMED, fl_nmea_parse("$GPRMC,123519,A*", 0, &st));
    TEST_ASSERT_EQUAL_INT(FL_NMEA_MALFORMED, fl_nmea_parse("$GPRMC,1*4", 0, &st));
    /* Valid checksum over a sentence that lost its trailing fields. */
    TEST_ASSERT_EQUAL_INT(FL_NMEA_MALFORMED, fl_nmea_parse(sentence("GNRMC,123519,A,48"), 0, &st));
    TEST_ASSERT_EQUAL_UINT32(4, st.malformed);
    TEST_ASSERT_FALSE(st.rmc_seen);
}

static void test_reader_drops_a_sentence_cut_by_a_new_one(void)
{
    fl_nmea_reader_t reader;
    fl_nmea_reader_init(&reader);
    const char *stream = "$GPRMC,1235$GPGGA,1*00\r\n";
    const char *line = NULL;
    for (const char *p = stream; *p; p++) {
        const char *got = fl_nmea_reader_push(&reader, *p);
        if (got) {
            line = got;
        }
    }
    TEST_ASSERT_NOT_NULL(line);
    TEST_ASSERT_EQUAL_STRING("$GPGGA,1*00", line);
    TEST_ASSERT_EQUAL_UINT32(1, reader.truncated);
}

static void test_reader_drops_an_overlong_sentence(void)
{
    fl_nmea_reader_t reader;
    fl_nmea_reader_init(&reader);
    TEST_ASSERT_NULL(fl_nmea_reader_push(&reader, '$'));
    for (unsigned i = 0; i < FL_NMEA_MAX_SENTENCE + 5; i++) {
        TEST_ASSERT_NULL(fl_nmea_reader_push(&reader, 'A'));
    }
    TEST_ASSERT_NULL(fl_nmea_reader_push(&reader, '\n'));
    TEST_ASSERT_EQUAL_UINT32(1, reader.overflows);
}

static void test_unknown_sentence_types_are_ignored(void)
{
    reset();
    TEST_ASSERT_EQUAL_INT(FL_NMEA_IGNORED,
                          fl_nmea_parse(sentence("GNGSA,A,3,01,02,03,,,,,,,,,,1.2,0.9,0.8"), 0, &st));
    TEST_ASSERT_EQUAL_INT(FL_NMEA_IGNORED, fl_nmea_parse(sentence("GPTXT,01,01,02,ANTSTATUS=OK"), 0, &st));
    TEST_ASSERT_EQUAL_INT(FL_NMEA_IGNORED, fl_nmea_parse(sentence("PUNIC,VER,1"), 0, &st));
    TEST_ASSERT_EQUAL_UINT32(3, st.ignored);
    TEST_ASSERT_FALSE(st.rmc_seen);
    TEST_ASSERT_FALSE(st.gga_seen);
}

static void test_out_of_range_fields_are_malformed(void)
{
    reset();
    TEST_ASSERT_EQUAL_INT(FL_NMEA_MALFORMED,
                          fl_nmea_parse(sentence("GNRMC,123519,A,9107.038,N,01131.000,E,0,,261126,,,A"),
                                        0, &st));
    TEST_ASSERT_EQUAL_INT(FL_NMEA_MALFORMED,
                          fl_nmea_parse(sentence("GNRMC,123519,A,4860.000,N,01131.000,E,0,,261126,,,A"),
                                        0, &st));
    TEST_ASSERT_EQUAL_INT(FL_NMEA_MALFORMED,
                          fl_nmea_parse(sentence("GNRMC,123519,A,4807.038,X,01131.000,E,0,,261126,,,A"),
                                        0, &st));
    TEST_ASSERT_EQUAL_INT(FL_NMEA_MALFORMED,
                          fl_nmea_parse(sentence("GNRMC,123519,A,4807.038,N,01131.000,E,0,,290225,,,A"),
                                        0, &st));
    TEST_ASSERT_EQUAL_INT(FL_NMEA_MALFORMED,
                          fl_nmea_parse(sentence("GNRMC,256019,A,4807.038,N,01131.000,E,0,,261126,,,A"),
                                        0, &st));
    TEST_ASSERT_FALSE(st.rmc_seen);
}

static void test_leap_day_and_civil_dates(void)
{
    TEST_ASSERT_EQUAL_INT64(0, fl_days_from_civil(1970, 1, 1));
    TEST_ASSERT_EQUAL_INT64(1772323199 / 86400, fl_days_from_civil(2026, 2, 28));
    TEST_ASSERT_EQUAL_INT64(1835395200 / 86400, fl_days_from_civil(2028, 2, 29));
    reset();
    feed("GNRMC,000000.00,V,,,,,,,290228,,,N", 0);
    TEST_ASSERT_TRUE(st.time_valid);
    TEST_ASSERT_EQUAL_UINT32(1835395200u, st.rmc_unix_s);
}

static void test_speed_saturates(void)
{
    reset();
    feed("GNRMC,123519,A,4807.038,N,01131.000,E,9999.9,,261126,,,A", 0);
    TEST_ASSERT_EQUAL_UINT16(0xFFFF, st.speed_cms);
}

static void test_unknown_hdop(void)
{
    reset();
    feed("GNGGA,123519.000,4807.038,N,01131.000,E,1,08,,545.4,M,46.9,M,,", 0);
    TEST_ASSERT_EQUAL_UINT8(FL_NMEA_HDOP_UNKNOWN, st.hdop_x10);
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_classic_sentences_checksums_and_fields, REQ, DEC);
    FL_TEST(test_valid_fix, REQ, DEC);
    FL_TEST(test_southern_and_western_hemispheres, REQ, DEC);
    FL_TEST(test_no_fix_reports_no_position, REQ, DEC);
    FL_TEST(test_lost_fix_does_not_keep_the_old_position, REQ, DEC);
    FL_TEST(test_stale_sentences_are_no_fix, REQ, DEC);
    FL_TEST(test_valid_position_without_valid_date_is_no_fix, REQ, DEC);
    FL_TEST(test_gga_without_quality_is_no_fix, REQ, DEC);
    FL_TEST(test_rmc_and_gga_from_different_seconds_is_no_fix, REQ, DEC);
    FL_TEST(test_mode_n_is_no_fix_even_with_status_a, REQ, DEC);
    FL_TEST(test_checksum_failure, REQ, DEC);
    FL_TEST(test_truncated_sentences, REQ, DEC);
    FL_TEST(test_reader_drops_a_sentence_cut_by_a_new_one, REQ, DEC);
    FL_TEST(test_reader_drops_an_overlong_sentence, REQ, DEC);
    FL_TEST(test_unknown_sentence_types_are_ignored, REQ, DEC);
    FL_TEST(test_out_of_range_fields_are_malformed, REQ, DEC);
    FL_TEST(test_leap_day_and_civil_dates, REQ, DEC);
    FL_TEST(test_speed_saturates, REQ, DEC);
    FL_TEST(test_unknown_hdop, REQ, DEC);
    return FL_END();
}
