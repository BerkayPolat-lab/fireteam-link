/*
 * P3-R10: the tracker writes an evaluation log of transmissions, receptions, state transitions,
 * GNSS fixes, and battery readings, in the format of protocol/tracker-log.md, flushed at once for
 * urgent lines and rotated by size (decision 0041).
 */
/* mkdtemp and strtok_r are POSIX; glibc hides them under -std=c11 unless asked (macOS shows them
 * by default, and a strict _POSIX_C_SOURCE would hide mkdtemp there). */
#define _DEFAULT_SOURCE

#include <dirent.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "fakes.h"
#include "fl_test.h"
#include "fl_tracker/logfile.h"

#define REQ "P3-R10"
#define DEC "0041"

static sim_t sim;
static char dir[32];
static fl_logfile_t log_file;

static void make_dir(void)
{
    snprintf(dir, sizeof(dir), "/tmp/fl-log-XXXXXX");
    TEST_ASSERT_NOT_NULL(mkdtemp(dir));
}

static void remove_dir(void)
{
    DIR *d = opendir(dir);
    if (d == NULL) {
        return;
    }
    struct dirent *e;
    char path[96];
    while ((e = readdir(d)) != NULL) {
        if (e->d_name[0] != '.') {
            int n = snprintf(path, sizeof(path), "%s/%s", dir, e->d_name);
            TEST_ASSERT_TRUE(n > 0 && (size_t)n < sizeof(path));
            remove(path);
        }
    }
    closedir(d);
    rmdir(dir);
}

static size_t file_count(void)
{
    DIR *d = opendir(dir);
    TEST_ASSERT_NOT_NULL(d);
    size_t n = 0;
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        n += e->d_name[0] == 'L';
    }
    closedir(d);
    return n;
}

/* Reads file `index` into `out` (NUL-terminated); returns its size or -1. */
static long read_file(uint32_t index, char *out, size_t cap)
{
    char path[96];
    fl_logfile_path(&log_file, index, path, sizeof(path));
    FILE *f = fopen(path, "rb");
    if (f == NULL) {
        return -1;
    }
    size_t n = fread(out, 1, cap - 1u, f);
    out[n] = '\0';
    fclose(f);
    return (long)n;
}

/* ---- Line formats, from the core ---- */

static bool fields(const char *line, char out[][24], size_t want)
{
    size_t n = 0;
    const char *p = line;
    while (n < want) {
        const char *comma = strchr(p, ',');
        size_t len = comma != NULL ? (size_t)(comma - p) : strlen(p);
        if (len >= 24) {
            return false;
        }
        memcpy(out[n], p, len);
        out[n][len] = '\0';
        n++;
        if (comma == NULL) {
            break;
        }
        p = comma + 1;
    }
    return n == want && strchr(p, ',') == NULL;
}

static void expect_fields(const char *kind, size_t count)
{
    const char *line = fake_log_last(&sim.world, kind, NULL);
    TEST_ASSERT_NOT_NULL_MESSAGE(line, kind);
    char f[16][24];
    TEST_ASSERT_TRUE_MESSAGE(fields(line, f, count), line);
    /* Common prefix: boot_id (8 hex digits), ms, utc, utc_age_ms, kind. */
    TEST_ASSERT_EQUAL_size_t(8, strlen(f[0]));
    TEST_ASSERT_EQUAL_size_t(strspn(f[0], "0123456789abcdef"), 8);
    TEST_ASSERT_EQUAL_STRING(kind, f[4]);
}

static void test_every_line_kind_has_its_documented_fields(void)
{
    fl_core_config_t cfg = fake_config(2, true);
    cfg.fw_version = "0.3.0";
    cfg.reset_reason = "poweron";
    sim_init(&sim, &cfg);
    fl_core_fix_t fix = {.valid = true, .fix_time = 1794787200, .lat_e7 = 405000000,
                         .lon_e7 = -740000000, .speed_cms = 150, .hdop_x10 = 9, .sats = 8};
    fl_core_fix(&sim.core, sim.now, &fix);
    fl_core_battery(&sim.core, sim.now, 3900, false);
    sim_run_for(&sim, 1500);
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    fl_body_t b = {.type = FL_MSG_EVENT_ACK};
    b.u.event_ack.event_id = sim.core.sos_event.event_id;
    b.u.event_ack.event_type = FL_MSG_SOS;
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fake_downlink(2, 7, &b, p);
    sim_rx(&sim, p, len);
    fl_body_t c = {.type = FL_MSG_COMMAND};
    c.u.command.cmd_id = 1;
    c.u.command.attempt = 1;
    c.u.command.text_len = 2;
    memcpy(c.u.command.text, "GO", 2);
    len = fake_downlink(2, 8, &c, p);
    sim_rx(&sim, p, len);
    fl_header_t h = {.version = 1, .type = FL_MSG_STATUS, .net_id = 1, .src = 3, .dst = 0,
                     .counter = 9, .hop_limit = FL_PACKET_HOP_LIMIT, .last_hop = 3};
    fl_body_t st;
    memset(&st, 0, sizeof(st));
    st.type = FL_MSG_STATUS;
    len = fl_packet_seal(FAKE_KEY, &h, &st, p);
    sim_rx(&sim, p, len); /* relayed */
    sim_run_for(&sim, 2000);
    /* A fault during a countdown is logged as a fault line (in MONITORING it is row M2). */
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    sim.imu_feed = false;
    sim_upright(&sim, 300);
    sim_fall(&sim);
    sim_lying(&sim, FL_MD_STILLNESS_SAMPLES);
    sim_feed(&sim, NULL, FL_INPUTS_IMU_FAULT_AFTER_READS);

    expect_fields("boot", 11);      /* reset_reason, fw_version, dev_id, key_ver, relay, ok */
    expect_fields("fix", 12);       /* valid, fix_time, lat_e7, lon_e7, speed, hdop, sats */
    expect_fields("bat", 7);        /* battery_mv, low */
    expect_fields("motion", 6);     /* moving */
    expect_fields("state", 9);      /* row, machine, from, to */
    expect_fields("tx", 11);        /* type, counter, logical_id, attempt, len, result */
    expect_fields("rx", 14);        /* type, src, dst, counter, hop, last_hop, rssi, snr, result */
    expect_fields("event_ack", 8);  /* event_type, event_id, matched */
    expect_fields("cmd", 9);        /* cmd_id, attempt, result, new */
    expect_fields("relay", 11);     /* type, src, dst, counter, hop, result */
    expect_fields("fault", 8);      /* imu, raised, state */
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "boot", "poweron,0.3.0,2,1,1,1"));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "fix", "1,1794787200,405000000,-740000000,"
                                                          "150,9,8"));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "EVENT_ACK,0,2,7,0,0,-700,20,accepted"));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "event_ack", "SOS,1,1"));
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "cmd", "1,1,0,1"));
    /* After a fix the utc fields carry its time and age. */
    const char *line = fake_log_last(&sim.world, "bat", NULL);
    TEST_ASSERT_NOT_NULL(strstr(line, ",1794787200,0,bat,"));
}

static void test_rejected_packets_log_their_header_fields(void)
{
    fl_core_config_t cfg = fake_config(2, false);
    sim_init(&sim, &cfg);
    /* A well-formed packet from network 9: rejected at step 1, with its header in the log. */
    fl_header_t h = {.version = 1, .type = FL_MSG_STATUS, .net_id = 9, .src = 4, .dst = 0,
                     .counter = 77, .hop_count = 1, .hop_limit = FL_PACKET_HOP_LIMIT,
                     .last_hop = 5};
    fl_body_t b;
    memset(&b, 0, sizeof(b));
    b.type = FL_MSG_STATUS;
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fl_packet_seal(FAKE_KEY, &h, &b, p);
    sim_rx(&sim, p, len);
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "STATUS,4,0,77,1,5,-700,20,wrong_network"));
    /* Shorter than a header: nothing to decode, so the fields are zero. */
    sim_rx(&sim, p, 5);
    TEST_ASSERT_NOT_NULL(fake_log_last(&sim.world, "rx", "UNKNOWN,0,0,0,0,0,-700,20,truncated"));
}

static void test_urgent_lines_are_marked_urgent(void)
{
    fl_core_config_t cfg = fake_config(2, false);
    sim_init(&sim, &cfg);
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    sim_run_for(&sim, 1000);
    for (size_t i = 0; i < sim.world.line_count; i++) {
        const char *l = sim.world.lines[i];
        bool urgent = strstr(l, ",state,S1,") || strstr(l, ",boot,") ||
                      (strstr(l, ",tx,SOS,") != NULL);
        if (urgent) {
            TEST_ASSERT_TRUE_MESSAGE(sim.world.urgent[i], l);
        }
        if (strstr(l, ",bat,") || strstr(l, ",tx,STATUS,") || strstr(l, ",fix,")) {
            TEST_ASSERT_FALSE_MESSAGE(sim.world.urgent[i], l);
        }
    }
}

/* ---- Files ---- */

static void test_urgent_lines_flush_at_once_and_others_within_10_s(void)
{
    make_dir();
    TEST_ASSERT_TRUE(fl_logfile_open(&log_file, dir, 64 * 1024, 4, 0));
    char buf[8192];
    fl_logfile_write(&log_file, "a,routine", false, 100);
    TEST_ASSERT_EQUAL_INT(-1, read_file(0, buf, sizeof(buf))); /* still in RAM */
    fl_logfile_write(&log_file, "b,urgent", true, 200);
    TEST_ASSERT_TRUE(read_file(0, buf, sizeof(buf)) > 0);
    TEST_ASSERT_EQUAL_STRING(FL_LOG_FORMAT_HEADER "\na,routine\nb,urgent\n", buf);
    fl_logfile_write(&log_file, "c,routine", false, 300);
    fl_logfile_poll(&log_file, 200u + FL_LOGFILE_FLUSH_MS - 1u);
    read_file(0, buf, sizeof(buf));
    TEST_ASSERT_NULL(strstr(buf, "c,routine"));
    fl_logfile_poll(&log_file, 200u + FL_LOGFILE_FLUSH_MS);
    read_file(0, buf, sizeof(buf));
    TEST_ASSERT_NOT_NULL(strstr(buf, "c,routine\n"));
    remove_dir();
}

static void test_a_nearly_full_buffer_is_flushed(void)
{
    make_dir();
    TEST_ASSERT_TRUE(fl_logfile_open(&log_file, dir, 64 * 1024, 4, 0));
    char line[100];
    memset(line, 'x', 99);
    line[99] = '\0';
    size_t lines = FL_LOGFILE_BUFFER * 3u / 4u / 100u + 1u;
    for (size_t i = 0; i < lines; i++) {
        fl_logfile_write(&log_file, line, false, 1);
    }
    char buf[8192];
    TEST_ASSERT_EQUAL_INT((int)(sizeof(FL_LOG_FORMAT_HEADER) + lines * 100u),
                          (int)read_file(0, buf, sizeof(buf)));
    /* A line longer than the buffer is dropped and counted. */
    static char huge[FL_LOGFILE_BUFFER + 10];
    memset(huge, 'y', sizeof(huge) - 1u);
    fl_logfile_write(&log_file, huge, true, 2);
    TEST_ASSERT_EQUAL_UINT32(1, log_file.dropped_lines);
    remove_dir();
}

static void test_files_rotate_by_size_and_keep_the_newest(void)
{
    make_dir();
    const uint32_t max_bytes = 600, max_files = 3;
    TEST_ASSERT_TRUE(fl_logfile_open(&log_file, dir, max_bytes, max_files, 0));
    char line[80];
    const int total = 400;
    for (int i = 0; i < total; i++) {
        /* Lengths vary, so flushes end at every possible distance from the size limit. */
        snprintf(line, sizeof(line), "seq,%05d,%s,%.*s", i, i % 7 == 0 ? "urgent" : "r",
                 (i * 13) % 41, "pppppppppppppppppppppppppppppppppppppppppppp");
        fl_logfile_write(&log_file, line, i % 7 == 0, (uint64_t)i * 100u);
    }
    fl_logfile_flush(&log_file, 100000);
    TEST_ASSERT_EQUAL_size_t(max_files, file_count());
    /* Every remaining file starts with the header, holds whole lines within the limit, and the
     * sequence runs without gaps from the oldest kept line to the last one written. */
    int expect = -1;
    for (uint32_t idx = log_file.first_index; idx <= log_file.index; idx++) {
        char buf[2048];
        long size = read_file(idx, buf, sizeof(buf));
        if (size <= 0) {
            continue; /* the newest file may not exist yet */
        }
        TEST_ASSERT_TRUE(size <= (long)max_bytes);
        TEST_ASSERT_EQUAL_INT(0, strncmp(buf, FL_LOG_FORMAT_HEADER "\n",
                                         sizeof(FL_LOG_FORMAT_HEADER)));
        TEST_ASSERT_EQUAL_CHAR('\n', buf[size - 1]);
        char *save = NULL;
        for (char *l = strtok_r(buf, "\n", &save); l != NULL; l = strtok_r(NULL, "\n", &save)) {
            if (l[0] == '#') {
                continue;
            }
            int seq = -1;
            TEST_ASSERT_EQUAL_INT(1, sscanf(l, "seq,%d,", &seq));
            if (expect >= 0) {
                TEST_ASSERT_EQUAL_INT(expect, seq);
            }
            expect = seq + 1;
        }
    }
    TEST_ASSERT_EQUAL_INT(total, expect);
    remove_dir();
}

static void test_reopening_continues_the_newest_file(void)
{
    make_dir();
    TEST_ASSERT_TRUE(fl_logfile_open(&log_file, dir, 600, 3, 0));
    fl_logfile_write(&log_file, "first,boot", true, 0);
    /* A restart finds the file and appends to it. */
    TEST_ASSERT_TRUE(fl_logfile_open(&log_file, dir, 600, 3, 0));
    fl_logfile_write(&log_file, "second,boot", true, 0);
    char buf[2048];
    read_file(0, buf, sizeof(buf));
    TEST_ASSERT_EQUAL_STRING(FL_LOG_FORMAT_HEADER "\nfirst,boot\nsecond,boot\n", buf);
    /* A line that does not fit goes to the next file; one that fills it to the limit makes the
     * restart start the file after. */
    char line[600];
    memset(line, 'z', 590);
    line[590] = '\0';
    fl_logfile_write(&log_file, line, true, 0);
    TEST_ASSERT_TRUE(read_file(1, buf, sizeof(buf)) >= 600);
    TEST_ASSERT_TRUE(fl_logfile_open(&log_file, dir, 600, 3, 0));
    TEST_ASSERT_EQUAL_UINT32(2, log_file.index);
    fl_logfile_write(&log_file, "third,boot", true, 0);
    TEST_ASSERT_TRUE(read_file(2, buf, sizeof(buf)) > 0);
    TEST_ASSERT_EQUAL_STRING(FL_LOG_FORMAT_HEADER "\nthird,boot\n", buf);
    /* A missing directory is reported, and writes then go nowhere without crashing. */
    remove_dir();
    TEST_ASSERT_FALSE(fl_logfile_open(&log_file, "/nonexistent-fl-dir", 600, 3, 0));
    fl_logfile_write(&log_file, "lost", true, 0);
}

int main(void)
{
    FL_BEGIN();
    FL_TEST(test_every_line_kind_has_its_documented_fields, REQ, DEC);
    FL_TEST(test_rejected_packets_log_their_header_fields, REQ, DEC);
    FL_TEST(test_urgent_lines_are_marked_urgent, REQ, DEC);
    FL_TEST(test_urgent_lines_flush_at_once_and_others_within_10_s, REQ, DEC);
    FL_TEST(test_a_nearly_full_buffer_is_flushed, REQ, DEC);
    FL_TEST(test_files_rotate_by_size_and_keep_the_newest, REQ, DEC);
    FL_TEST(test_reopening_continues_the_newest_file, REQ, DEC);
    return FL_END();
}
