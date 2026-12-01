#include "console.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "app.h"
#include "battery.h"
#include "board.h"
#include "buzzer.h"
#include "display.h"
#include "esp_console.h"
#include "esp_log.h"
#include "esp_system.h"
#include "evlog.h"
#include "fl/battery.h"
#include "fl/bench_packet.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "gnss.h"
#include "imu.h"
#include "inputs.h"
#include "records.h"

/*
 * Commands (each answers with records on the console; see tools/bench/README.md):
 *   stream <gnss|imu|bat|radio|inputs|health> <on|off>
 *   gnss                      one fix record
 *   gnss types                sentence addresses seen since boot
 *   gnss restart <off_s>      power the receiver off for off_s seconds, then time the fix
 *   imu                       one IMU record
 *   bat                       measure the battery now
 *   bat cal <read_lo> <meter_lo> <read_hi> <meter_hi>   compute the per-board correction
 *   buzz <sos|message|countdown|error> [repeats]
 *   radio dump                configuration and last measured airtime
 *   radio send <count> [interval_ms]
 *   mode <idle|load|echo>     Phase 2 bench packets on top of the protocol traffic
 *   inputs                    event counts per button
 *   health                    one health record
 * Phase 3 (decision 0042):
 *   btn <sos|user> <short|hold>          inject a button event
 *   imu set <ax> <ay> <az> [gx gy gz]    replace the IMU with this sample every 20 ms (mg, mdps)
 *   imu fail                             replace the IMU with failed reads
 *   imu impact <mg>                      one sample of <mg> while replacing the IMU
 *   imu live                             back to the real IMU
 *   relay_only <on|off>                  ignore downlinks heard directly from the command post
 *   state                                state machines, counters, queue, and statistics
 *   log <ls|dump|clear|stream on|stream off>
 *   display test                         colour bars and a border, to check the panel settings
 *   reboot                               restart now, as the reboot persistence check does
 */

static int reply_error(const char *message)
{
    records_emit("\"t\":\"error\",\"what\":\"console\",\"err\":\"%s\"", message);
    return 1;
}

static int cmd_stream(int argc, char **argv)
{
    if (argc != 3) {
        return reply_error("usage: stream <name> <on|off>");
    }
    stream_t s = records_stream_by_name(argv[1]);
    if (s == STREAM_COUNT) {
        return reply_error("unknown stream");
    }
    bool on = strcmp(argv[2], "on") == 0;
    records_set_streaming(s, on);
    records_emit("\"t\":\"ok\",\"cmd\":\"stream\",\"stream\":\"%s\",\"on\":%d", argv[1], on);
    return 0;
}

static int cmd_gnss(int argc, char **argv)
{
    if (argc == 1) {
        gnss_emit();
    } else if (argc == 2 && strcmp(argv[1], "types") == 0) {
        gnss_emit_sentence_types();
    } else if (argc == 3 && strcmp(argv[1], "restart") == 0) {
        long off_s = strtol(argv[2], NULL, 10);
        if (off_s < 0 || off_s > 600) {
            return reply_error("off_s must be 0 to 600");
        }
        records_emit("\"t\":\"ok\",\"cmd\":\"gnss restart\",\"off_s\":%ld", off_s);
        gnss_restart((uint32_t)off_s);
    } else {
        return reply_error("usage: gnss [types | restart <off_s>]");
    }
    return 0;
}

static bool parse_long(const char *s, long lo, long hi, long *out)
{
    char *end = NULL;
    long v = strtol(s, &end, 10);
    if (end == s || *end != '\0' || v < lo || v > hi) {
        return false;
    }
    *out = v;
    return true;
}

static int cmd_imu(int argc, char **argv)
{
    if (argc == 1) {
        imu_emit();
        return 0;
    }
    if (argc == 2 && strcmp(argv[1], "live") == 0) {
        app_imu_live();
    } else if (argc == 2 && strcmp(argv[1], "fail") == 0) {
        app_imu_inject(NULL);
    } else if (argc == 3 && strcmp(argv[1], "impact") == 0) {
        long mg;
        if (!parse_long(argv[2], 0, 16000, &mg)) {
            return reply_error("impact is 0 to 16000 mg");
        }
        /* Along x and z equally: a fall from upright towards the side. */
        int32_t part = (int32_t)(mg * 7072 / 10000) + 1;
        fl_imu_sample_t s = {.accel_mg = {part, 0, part}};
        app_imu_inject_once(&s);
    } else if ((argc == 5 || argc == 8) && strcmp(argv[1], "set") == 0) {
        long v[6] = {0};
        for (int i = 0; i < argc - 2; i++) {
            long lim = i < 3 ? 16000 : 500000;
            if (!parse_long(argv[2 + i], -lim, lim, &v[i])) {
                return reply_error("acceleration in mg (16 g), rotation in mdps (500 dps)");
            }
        }
        fl_imu_sample_t s = {.accel_mg = {(int32_t)v[0], (int32_t)v[1], (int32_t)v[2]},
                             .gyro_mdps = {(int32_t)v[3], (int32_t)v[4], (int32_t)v[5]}};
        app_imu_inject(&s);
    } else {
        return reply_error("usage: imu [set <ax> <ay> <az> [gx gy gz] | fail | impact <mg> | live]");
    }
    records_emit("\"t\":\"ok\",\"cmd\":\"imu %s\"", argv[1]);
    return 0;
}

static int cmd_btn(int argc, char **argv)
{
    if (argc != 3 || (strcmp(argv[1], "sos") != 0 && strcmp(argv[1], "user") != 0) ||
        (strcmp(argv[2], "short") != 0 && strcmp(argv[2], "hold") != 0)) {
        return reply_error("usage: btn <sos|user> <short|hold>");
    }
    app_button(strcmp(argv[1], "sos") == 0 ? FL_INPUT_SOS : FL_INPUT_USER,
               strcmp(argv[2], "hold") == 0 ? FL_BUTTON_HOLD : FL_BUTTON_SHORT);
    records_emit("\"t\":\"ok\",\"cmd\":\"btn\",\"button\":\"%s\",\"event\":\"%s\"", argv[1],
                 argv[2]);
    return 0;
}

static int cmd_relay_only(int argc, char **argv)
{
    if (argc != 2 || (strcmp(argv[1], "on") != 0 && strcmp(argv[1], "off") != 0)) {
        return reply_error("usage: relay_only <on|off>");
    }
    app_set_relay_only(strcmp(argv[1], "on") == 0);
    return 0;
}

static int cmd_state(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    app_emit_state();
    return 0;
}

static int cmd_log(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "ls") == 0) {
        evlog_list();
    } else if (argc == 2 && strcmp(argv[1], "dump") == 0) {
        evlog_dump();
    } else if (argc == 2 && strcmp(argv[1], "clear") == 0) {
        evlog_clear();
    } else if (argc == 3 && strcmp(argv[1], "stream") == 0) {
        bool on = strcmp(argv[2], "on") == 0;
        evlog_set_streaming(on);
        records_emit("\"t\":\"ok\",\"cmd\":\"log stream\",\"on\":%d", on);
    } else {
        return reply_error("usage: log <ls|dump|clear|stream <on|off>>");
    }
    return 0;
}

static int cmd_reboot(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    records_emit("\"t\":\"ok\",\"cmd\":\"reboot\"");
    fflush(stdout);
    vTaskDelay(pdMS_TO_TICKS(50));
    esp_restart();
    return 0;
}

static int cmd_display(int argc, char **argv)
{
    if (argc != 2 || strcmp(argv[1], "test") != 0) {
        return reply_error("usage: display test");
    }
    display_test();
    records_emit("\"t\":\"ok\",\"cmd\":\"display test\"");
    return 0;
}

static int cmd_bat(int argc, char **argv)
{
    if (argc == 1) {
        battery_reading_t r;
        battery_measure(&r);
        battery_emit(&r);
        return 0;
    }
    if (argc == 6 && strcmp(argv[1], "cal") == 0) {
        fl_battery_cal_t cal;
        long v[4];
        for (int i = 0; i < 4; i++) {
            v[i] = strtol(argv[2 + i], NULL, 10);
            if (v[i] <= 0 || v[i] > 65535) {
                return reply_error("readings are millivolts, 1 to 65535");
            }
        }
        if (!fl_battery_cal_from_points((uint16_t)v[0], (uint16_t)v[1], (uint16_t)v[2],
                                        (uint16_t)v[3], &cal)) {
            return reply_error("points give an implausible correction; remeasure");
        }
        records_emit("\"t\":\"bat_cal\",\"bat_gain_ppm\":%ld,\"bat_off_mv\":%ld",
                     (long)cal.gain_ppm, (long)cal.offset_mv);
        return 0;
    }
    return reply_error("usage: bat [cal <read_lo> <meter_lo> <read_hi> <meter_hi>]");
}

static int cmd_buzz(int argc, char **argv)
{
    if (argc < 2 || argc > 3) {
        return reply_error("usage: buzz <pattern> [repeats]");
    }
    fl_buzz_pattern_t p = fl_buzz_by_name(argv[1]);
    if (p == FL_BUZZ_COUNT) {
        return reply_error("unknown pattern");
    }
    long repeats = argc == 3 ? strtol(argv[2], NULL, 10) : 3;
    buzzer_play(p, (uint8_t)(repeats < 1 ? 1 : repeats > 20 ? 20 : repeats));
    return 0;
}

static int cmd_radio(int argc, char **argv)
{
    if (argc == 2 && strcmp(argv[1], "dump") == 0) {
        app_request_radio_dump();
        return 0;
    }
    if ((argc == 3 || argc == 4) && strcmp(argv[1], "send") == 0) {
        long count = strtol(argv[2], NULL, 10);
        long interval = argc == 4 ? strtol(argv[3], NULL, 10) : 500;
        if (count < 1 || count > 10000 || interval < 200 || interval > 60000) {
            return reply_error("count 1 to 10000, interval 200 to 60000 ms");
        }
        records_emit("\"t\":\"ok\",\"cmd\":\"radio send\",\"count\":%ld,\"interval_ms\":%ld", count,
                     interval);
        for (long i = 0; i < count; i++) {
            while (!app_send_bench_packet(FL_BENCH_KIND_COMMANDED)) {
                vTaskDelay(pdMS_TO_TICKS(10));
            }
            vTaskDelay(pdMS_TO_TICKS(interval));
        }
        records_emit("\"t\":\"ok\",\"cmd\":\"radio send done\",\"count\":%ld", count);
        return 0;
    }
    return reply_error("usage: radio dump | radio send <count> [interval_ms]");
}

static int cmd_mode(int argc, char **argv)
{
    app_mode_t m = argc == 2 ? app_mode_by_name(argv[1]) : APP_MODE_COUNT;
    if (m == APP_MODE_COUNT) {
        return reply_error("usage: mode <idle|load|echo>");
    }
    app_set_mode(m);
    return 0;
}

static int cmd_inputs(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    records_emit("\"t\":\"inputs\",\"sos_press\":%lu,\"sos_hold\":%lu,\"user_press\":%lu,"
                 "\"user_short\":%lu,\"user_hold\":%lu",
                 (unsigned long)inputs_count(BUTTON_SOS, FL_BUTTON_PRESS),
                 (unsigned long)inputs_count(BUTTON_SOS, FL_BUTTON_HOLD),
                 (unsigned long)inputs_count(BUTTON_USER, FL_BUTTON_PRESS),
                 (unsigned long)inputs_count(BUTTON_USER, FL_BUTTON_SHORT),
                 (unsigned long)inputs_count(BUTTON_USER, FL_BUTTON_HOLD));
    return 0;
}

static int cmd_health(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    app_emit_health();
    return 0;
}

esp_err_t console_start(void)
{
    const esp_console_cmd_t cmds[] = {
        {.command = "stream", .help = "stream <gnss|imu|bat|radio|inputs|health> <on|off>",
         .func = cmd_stream},
        {.command = "gnss", .help = "gnss [types | restart <off_s>]", .func = cmd_gnss},
        {.command = "imu",
         .help = "imu [set <ax> <ay> <az> [gx gy gz] | fail | impact <mg> | live]",
         .func = cmd_imu},
        {.command = "bat", .help = "bat [cal <read_lo> <meter_lo> <read_hi> <meter_hi>]",
         .func = cmd_bat},
        {.command = "buzz", .help = "buzz <sos|message|countdown|error> [repeats]",
         .func = cmd_buzz},
        {.command = "radio", .help = "radio dump | radio send <count> [interval_ms]",
         .func = cmd_radio},
        {.command = "mode", .help = "mode <idle|load|echo>", .func = cmd_mode},
        {.command = "inputs", .help = "button event counts", .func = cmd_inputs},
        {.command = "health", .help = "one health record", .func = cmd_health},
        {.command = "btn", .help = "btn <sos|user> <short|hold>", .func = cmd_btn},
        {.command = "relay_only", .help = "relay_only <on|off>", .func = cmd_relay_only},
        {.command = "state", .help = "state machines, counters, and statistics",
         .func = cmd_state},
        {.command = "log", .help = "log <ls|dump|clear|stream <on|off>>", .func = cmd_log},
        {.command = "display", .help = "display test", .func = cmd_display},
        {.command = "reboot", .help = "restart now", .func = cmd_reboot},
    };
    esp_console_repl_t *repl = NULL;
    esp_console_repl_config_t repl_config = ESP_CONSOLE_REPL_CONFIG_DEFAULT();
    repl_config.prompt = "fl>";
    repl_config.task_stack_size = 6144;
    esp_console_dev_usb_serial_jtag_config_t dev = ESP_CONSOLE_DEV_USB_SERIAL_JTAG_CONFIG_DEFAULT();
    esp_err_t err = esp_console_new_repl_usb_serial_jtag(&dev, &repl_config, &repl);
    if (err != ESP_OK) {
        return err;
    }
    esp_console_register_help_command();
    for (size_t i = 0; i < sizeof(cmds) / sizeof(cmds[0]); i++) {
        err = esp_console_cmd_register(&cmds[i]);
        if (err != ESP_OK) {
            return err;
        }
    }
    return esp_console_start_repl(repl);
}
