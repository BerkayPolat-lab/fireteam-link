/*
 * Writes protocol/test-vectors/tracker-log-sample.csv: a bench session of the real tracker core
 * on the host simulator, in the evaluation-log format of protocol/tracker-log.md (decision 0041).
 *
 * The session covers three boots: normal traffic with GNSS, battery, and motion; an SOS that the
 * command post acknowledges; a command and its replay; a relayed packet and one from another
 * network; a man-down countdown with an IMU fault that is cancelled, and one that becomes an alarm, cleared by a 3 s hold; a reboot; and a boot
 * whose stored state cannot be read. The Python loader (fireteam_link.analysis.tracker_log) is
 * tested against this file, and the CTest p3_log_sample fails if the core's output drifts from
 * it, so the C writer and the Python reader stay on one format.
 *
 * Usage: log_sample <output.csv>
 */
#include <stdio.h>
#include <string.h>

#include "fakes.h"
#include "fl_tracker/logfile.h"

static sim_t sim;

#define DEV_ID 2
#define FIRST_FIX_TIME 1794787200u /* 2026-11-15T00:00:00Z */

/* Runs for `ms`, giving the core a GNSS fix every second as the app task does. */
static void run_with_fixes(uint64_t ms, int32_t lat_e7, int32_t lon_e7, uint16_t speed_cms)
{
    uint64_t until = sim.now + ms;
    while (sim.now < until) {
        sim_run_for(&sim, 1000);
        fl_core_fix_t fix = {
            .valid = true,
            .fix_time = FIRST_FIX_TIME + (uint32_t)(sim.now / 1000u),
            .lat_e7 = lat_e7,
            .lon_e7 = lon_e7,
            .speed_cms = speed_cms,
            .hdop_x10 = 9,
            .sats = 8,
        };
        fl_core_fix(&sim.core, sim.now, &fix);
    }
}

static void downlink(uint32_t counter, const fl_body_t *body)
{
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fake_downlink(DEV_ID, counter, body, p);
    sim_rx(&sim, p, len);
}

static void neighbour_status(uint8_t net_id, uint8_t src, uint32_t counter)
{
    fl_header_t h = {.version = 1, .type = FL_MSG_STATUS, .net_id = net_id, .src = src, .dst = 0,
                     .counter = counter, .hop_limit = FL_PACKET_HOP_LIMIT, .last_hop = src};
    fl_body_t b;
    memset(&b, 0, sizeof(b));
    b.type = FL_MSG_STATUS;
    uint8_t p[FL_PACKET_MAX_PACKET_LEN];
    size_t len = fl_packet_seal(FAKE_KEY, &h, &b, p);
    sim_rx(&sim, p, len);
}

int main(int argc, char **argv)
{
    if (argc != 2) {
        fprintf(stderr, "usage: log_sample <output.csv>\n");
        return 2;
    }
    /* Boot 1: a normal session. */
    fl_core_config_t cfg = fake_config(DEV_ID, true);
    cfg.boot_id = 0x5EED0001u;
    sim_init(&sim, &cfg);
    fl_core_battery(&sim.core, sim.now, 3990, false);
    run_with_fixes(130000, 405000000, -740000000, 0);           /* still */
    run_with_fixes(40000, 405000120, -740000200, 150);          /* walking */
    fl_core_battery(&sim.core, sim.now, 3975, false);
    sim_button(&sim, FL_INPUT_SOS, FL_BUTTON_HOLD);
    run_with_fixes(3000, 405000300, -740000500, 0);
    fl_body_t ack = {.type = FL_MSG_EVENT_ACK};
    ack.u.event_ack.event_id = sim.core.sos_event.event_id;
    ack.u.event_ack.event_type = FL_MSG_SOS;
    downlink(1, &ack);
    run_with_fixes(5000, 405000300, -740000500, 0);
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);            /* clears SOS */
    fl_body_t cmd = {.type = FL_MSG_COMMAND};
    cmd.u.command.cmd_id = 1;
    cmd.u.command.attempt = 1;
    cmd.u.command.text_len = 13;
    memcpy(cmd.u.command.text, "RALLY AT HILL", 13);
    downlink(2, &cmd);
    downlink(2, &cmd);                                          /* a replay: rejected */
    neighbour_status(1, 3, 41);                                 /* relayed */
    neighbour_status(2, 3, 42);                                 /* another network: rejected */
    run_with_fixes(5000, 405000300, -740000500, 0);
    /* A fall, then the IMU stops answering during the countdown and recovers, then the wearer
     * cancels. */
    sim.imu_feed = false;
    sim_upright(&sim, 100);
    sim_fall(&sim);
    sim_lying(&sim, FL_MD_STILLNESS_SAMPLES + 50);
    sim_feed(&sim, NULL, FL_INPUTS_IMU_FAULT_AFTER_READS);
    sim_lying(&sim, 10);
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_SHORT);
    sim_upright(&sim, 50);
    sim.imu_feed = true;
    run_with_fixes(65000, 405000300, -740000500, 0);            /* past the cool-down */
    /* A fall that becomes an alarm; the command post acknowledges it; a 3 s hold clears it. */
    sim.imu_feed = false;
    sim_upright(&sim, 100);
    sim_fall(&sim);
    sim_lying(&sim, FL_MD_STILLNESS_SAMPLES + FL_MD_COUNTDOWN_SAMPLES + 50);
    sim.imu_feed = true;
    run_with_fixes(3000, 405000300, -740000500, 0);
    fl_body_t md_ack = {.type = FL_MSG_EVENT_ACK};
    md_ack.u.event_ack.event_id = sim.core.md_event.event_id;
    md_ack.u.event_ack.event_type = FL_MSG_MAN_DOWN;
    downlink(3, &md_ack);
    run_with_fixes(5000, 405000300, -740000500, 0);
    sim_button(&sim, FL_INPUT_USER, FL_BUTTON_HOLD);
    fl_core_battery(&sim.core, sim.now, 3440, true);
    run_with_fixes(20000, 405000300, -740000500, 0);

    /* Boot 2: a brownout reset; the clock restarts and the counters continue. */
    sim.now = 0;
    cfg.boot_id = 0x5EED0002u;
    cfg.reset_reason = "brownout";
    sim_reboot(&sim, &cfg);
    fl_core_battery(&sim.core, sim.now, 3460, true);
    run_with_fixes(70000, 405000300, -740000500, 0);

    /* Boot 3: the stored state cannot be read, so the tracker refuses to transmit. */
    sim.now = 0;
    cfg.boot_id = 0x5EED0003u;
    cfg.reset_reason = "poweron";
    sim.world.kv.fail_reads = true;
    sim_reboot(&sim, &cfg);
    run_with_fixes(5000, 405000300, -740000500, 0);

    FILE *f = fopen(argv[1], "wb");
    if (f == NULL) {
        perror(argv[1]);
        return 1;
    }
    fprintf(f, "%s\n", FL_LOG_FORMAT_HEADER);
    for (size_t i = 0; i < sim.world.line_count; i++) {
        fprintf(f, "%s\n", sim.world.lines[i]);
    }
    if (fclose(f) != 0 || sim.world.line_count >= FAKE_LOG_LINES) {
        fprintf(stderr, "log_sample: write failed or the fake log is full\n");
        return 1;
    }
    return 0;
}
