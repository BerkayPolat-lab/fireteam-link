/*
 * The tracker core (decisions 0032 to 0041). Every state transition carries the row ID of spec
 * section 9.3 and is written to the evaluation log with it (decision 0039).
 */
#include "fl_tracker/core.h"

#include <inttypes.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "fl/rand.h"
#include "fl/replay.h"

#define LOG_LINE_MAX 200u
/* A fix older than this no longer describes the tracker's position. */
#define FIX_STALE_MS 5000u
/* Fix records are written at most this often, and whenever the fix comes or goes. */
#define FIX_LOG_PERIOD_MS FL_TIMING_STATUS_MOVING_MS
/* No IMU period at all for this long counts as the same span of failed reads (spec 9.1). */
#define IMU_SILENT_MS (FL_INPUTS_IMU_FAULT_AFTER_READS * FL_INPUTS_IMU_PERIOD_MS)
/* If the IMU task stops reporting during a countdown, the clock ends it this much later. */
#define COUNTDOWN_BACKSTOP_MS (FL_MAN_DOWN_COUNTDOWN_MS + 1000u)

static const uint32_t URGENT_WAITS[] = FL_TIMING_URGENT_WAITS_MS_INIT;

/* ---- Helpers ------------------------------------------------------------------------------ */

static uint32_t rnd(fl_core_t *c, uint32_t low, uint32_t high)
{
    return fl_rand_range(c->ports.random(c->ports.ctx), low, high);
}

/* `base` plus or minus `pct` percent, uniform over the whole range (spec section 1). */
static uint32_t jittered(fl_core_t *c, uint32_t base, uint32_t pct)
{
    uint32_t spread = base * pct / 100u;
    return rnd(c, base - spread, base + spread);
}

const char *fl_msg_type_name(uint8_t type)
{
    switch (type) {
    case FL_MSG_STATUS:
        return "STATUS";
    case FL_MSG_SOS:
        return "SOS";
    case FL_MSG_MAN_DOWN:
        return "MAN_DOWN";
    case FL_MSG_EVENT_ACK:
        return "EVENT_ACK";
    case FL_MSG_COMMAND:
        return "COMMAND";
    case FL_MSG_COMMAND_ACK:
        return "COMMAND_ACK";
    default:
        return "UNKNOWN";
    }
}

const char *fl_md_state_name(fl_md_state_t state)
{
    switch (state) {
    case FL_MD_MONITORING:
        return "MONITORING";
    case FL_MD_IMPACT_SEEN:
        return "IMPACT_SEEN";
    case FL_MD_STILLNESS_CHECK:
        return "STILLNESS_CHECK";
    case FL_MD_COUNTDOWN:
        return "COUNTDOWN";
    case FL_MD_ALARM_ACTIVE:
        return "ALARM_ACTIVE";
    case FL_MD_COOL_DOWN:
        return "COOL_DOWN";
    }
    return "UNKNOWN";
}

static const char *sos_state_name(fl_sos_state_t s)
{
    return s == FL_SOS_ACTIVE ? "SOS_ACTIVE" : "SOS_IDLE";
}

/* ---- Evaluation log (protocol/tracker-log.md, decision 0041) ------------------------------ */

__attribute__((format(printf, 5, 6))) static void log_line(fl_core_t *c, uint64_t now, bool urgent,
                                                       const char *kind, const char *fmt, ...)
{
    if (c->ports.log == NULL) {
        return;
    }
    char line[LOG_LINE_MAX];
    uint64_t age = c->utc_s != 0 && now >= c->utc_rx_ms ? now - c->utc_rx_ms : 0;
    int n = snprintf(line, sizeof(line), "%08" PRIx32 ",%" PRIu64 ",%" PRIu32 ",%" PRIu64 ",%s",
                     c->cfg.boot_id, now, c->utc_s, age, kind);
    if (n > 0 && (size_t)n < sizeof(line) && fmt != NULL && fmt[0] != '\0') {
        line[n++] = ',';
        va_list ap;
        va_start(ap, fmt);
        vsnprintf(&line[n], sizeof(line) - (size_t)n, fmt, ap);
        va_end(ap);
    }
    c->ports.log(c->ports.ctx, line, urgent);
}

static void log_sos(fl_core_t *c, uint64_t now, const char *row, fl_sos_state_t from)
{
    log_line(c, now, true, "state", "%s,sos,%s,%s", row, sos_state_name(from), sos_state_name(c->sos));
}

static void md_enter(fl_core_t *c, uint64_t now, const char *row, fl_md_state_t to)
{
    fl_md_state_t from = c->md;
    c->md = to;
    c->md_samples = 0;
    c->md_still = 0;
    c->md_failures = 0;
    c->md_entered_ms = now;
    c->md_moved_logged = false;
    log_line(c, now, true, "state", "%s,man_down,%s,%s", row, fl_md_state_name(from),
         fl_md_state_name(to));
}

static void log_md_self(fl_core_t *c, uint64_t now, const char *row)
{
    log_line(c, now, true, "state", "%s,man_down,%s,%s", row, fl_md_state_name(c->md),
         fl_md_state_name(c->md));
}

/* ---- Flags and screen --------------------------------------------------------------------- */

static bool fix_current(const fl_core_t *c, uint64_t now)
{
    return c->fix.valid && c->fix.fix_time != 0 && now - c->fix_rx_ms <= FIX_STALE_MS;
}

static uint8_t flags_at(const fl_core_t *c, uint64_t now)
{
    uint8_t f = 0;
    if (fix_current(c, now)) {
        f |= FL_FLAG_FIX_VALID;
    }
    if (c->moving) {
        f |= FL_FLAG_MOVING;
    }
    if (c->sos == FL_SOS_ACTIVE) {
        f |= FL_FLAG_SOS_ACTIVE;
    }
    if (c->md == FL_MD_COUNTDOWN) {
        f |= FL_FLAG_MAN_DOWN_COUNTDOWN;
    }
    if (c->md == FL_MD_ALARM_ACTIVE) {
        f |= FL_FLAG_MAN_DOWN_ACTIVE;
    }
    if (c->battery_low) {
        f |= FL_FLAG_LOW_BATTERY;
    }
    if (c->cfg.relay_enabled) {
        f |= FL_FLAG_RELAY_ENABLED;
    }
    if (c->detector.fault) {
        f |= FL_FLAG_IMU_FAULT;
    }
    return (uint8_t)f;
}

uint8_t fl_core_flags(const fl_core_t *c, uint64_t now_ms)
{
    return flags_at(c, now_ms);
}

const char *fl_core_message(const fl_core_t *c, uint8_t index)
{
    return index < c->message_count ? c->messages[index].text : NULL;
}

/* Display priority (spec 9.2): countdown, then an active alarm, then a new message, then idle. */
static void update_screen(fl_core_t *c, uint64_t now)
{
    fl_screen_t s;
    memset(&s, 0, sizeof(s));
    s.dev_id = c->cfg.dev_id;
    s.flags = flags_at(c, now);
    s.sats = c->fix.sats;
    s.battery_mv = c->battery_mv;
    if (!c->can_transmit) {
        s.kind = c->fault_screen;
        s.lit = true;
    } else if (c->md == FL_MD_COUNTDOWN) {
        s.kind = FL_SCREEN_COUNTDOWN;
        uint32_t left = FL_MD_COUNTDOWN_SAMPLES - c->md_samples;
        uint32_t per_s = 1000u / FL_INPUTS_IMU_PERIOD_MS;
        s.seconds_left = (uint8_t)((left + per_s - 1u) / per_s);
        s.lit = true;
    } else if (c->sos == FL_SOS_ACTIVE || c->md == FL_MD_ALARM_ACTIVE) {
        s.kind = FL_SCREEN_ALARM;
        s.sos_active = c->sos == FL_SOS_ACTIVE;
        s.man_down_active = c->md == FL_MD_ALARM_ACTIVE;
        s.lit = true;
    } else {
        if (c->message_pending && c->message_count > 0) {
            /* Shown in full once nothing more important is on screen. */
            c->message_pending = false;
            c->message_until_ms = now + FL_INPUTS_MESSAGE_DISPLAY_MS;
        }
        if (now < c->message_until_ms && c->message_count > 0) {
            s.kind = FL_SCREEN_MESSAGE;
            memcpy(s.text, c->messages[0].text, sizeof(s.text));
            s.lit = true;
        } else {
            s.kind = FL_SCREEN_IDLE;
            c->message_until_ms = 0; /* expired: no deadline left */
        }
    }
    if (!c->screen_sent || memcmp(&s, &c->screen, sizeof(s)) != 0) {
        c->screen = s;
        c->screen_sent = true;
        if (c->ports.display != NULL) {
            c->ports.display(c->ports.ctx, &s);
        }
    }
}

static void buzz(fl_core_t *c, fl_buzz_pattern_t pattern, uint8_t repeats)
{
    if (c->ports.buzzer != NULL) {
        c->ports.buzzer(c->ports.ctx, pattern, repeats);
    }
}

/* ---- Transmit queue (decision 0036) ------------------------------------------------------- */

static fl_txq_entry_t *txq_alloc(fl_core_t *c)
{
    for (size_t i = 0; i < FL_TXQ_LEN; i++) {
        if (!c->txq[i].used) {
            memset(&c->txq[i], 0, sizeof(c->txq[i]));
            c->txq[i].used = true;
            c->txq[i].seq = ++c->txq_seq;
            return &c->txq[i];
        }
    }
    return NULL;
}

static fl_txq_entry_t *txq_find(fl_core_t *c, uint8_t type)
{
    for (size_t i = 0; i < FL_TXQ_LEN; i++) {
        if (c->txq[i].used && c->txq[i].type == type && c->txq[i].cls != FL_TXC_RELAY) {
            return &c->txq[i];
        }
    }
    return NULL;
}

/* One queued STATUS or urgent attempt per type: a newer one replaces it. */
static void txq_put_single(fl_core_t *c, fl_tx_class_t cls, uint8_t type, uint64_t not_before)
{
    fl_txq_entry_t *e = txq_find(c, type);
    if (e == NULL) {
        e = txq_alloc(c);
    }
    if (e == NULL) {
        return; /* cannot happen: relays and acknowledgments are bounded below the queue size */
    }
    e->cls = cls;
    e->type = type;
    e->not_before_ms = not_before;
}

static void txq_drop_type(fl_core_t *c, uint8_t type)
{
    fl_txq_entry_t *e = txq_find(c, type);
    if (e != NULL) {
        e->used = false;
    }
}

static size_t txq_count(const fl_core_t *c, fl_tx_class_t cls)
{
    size_t n = 0;
    for (size_t i = 0; i < FL_TXQ_LEN; i++) {
        n += c->txq[i].used && c->txq[i].cls == cls;
    }
    return n;
}

/* ---- Status cadence (spec section 8, decision 0036) --------------------------------------- */

static uint32_t status_interval(fl_core_t *c)
{
    uint32_t base = c->moving ? FL_TIMING_STATUS_MOVING_MS : FL_TIMING_STATUS_STILL_MS;
    return jittered(c, base, FL_TIMING_STATUS_JITTER_PCT);
}

/* A state-change STATUS within 0 to 500 ms; the periodic schedule restarts from it. */
static void request_status(fl_core_t *c, uint64_t now)
{
    uint64_t due = now + rnd(c, 0, FL_TIMING_MODE_CHANGE_JITTER_MAX_MS);
    if (due < c->status_due_ms) {
        c->status_due_ms = due;
    }
}

static void run_status_schedule(fl_core_t *c, uint64_t now)
{
    if (now < c->status_due_ms) {
        return;
    }
    txq_put_single(c, FL_TXC_STATUS, FL_MSG_STATUS, c->status_due_ms);
    uint64_t next = c->status_due_ms + status_interval(c);
    if (next <= now) {
        next = now + status_interval(c);
    }
    c->status_due_ms = next;
}

/* ---- Urgent events (spec sections 4.6 and 8) ---------------------------------------------- */

static fl_urgent_t *urgent_of(fl_core_t *c, uint8_t type)
{
    return type == FL_MSG_SOS ? &c->sos_event : &c->md_event;
}

/* Creates attempt n+1 at `due` and schedules the one after: waits of 2, 4, 8, then 15 s
 * repeating, each plus or minus 25%. A still-queued older attempt is replaced. */
static void urgent_attempt(fl_core_t *c, uint8_t type, uint64_t due)
{
    fl_urgent_t *u = urgent_of(c, type);
    if (u->attempt < UINT8_MAX) {
        u->attempt++;
    }
    txq_put_single(c, FL_TXC_URGENT, type, due);
    size_t idx = u->attempt - 1u;
    if (idx >= FL_TIMING_URGENT_WAITS_MS_COUNT) {
        idx = FL_TIMING_URGENT_WAITS_MS_COUNT - 1u;
    }
    u->next_attempt_ms = due + jittered(c, URGENT_WAITS[idx], FL_TIMING_URGENT_JITTER_PCT);
}

static void urgent_start(fl_core_t *c, uint8_t type, uint64_t now)
{
    fl_urgent_t *u = urgent_of(c, type);
    u->event_id = fl_store_take_event_id(&c->store);
    u->attempt = 0;
    u->retrying = true;
    urgent_attempt(c, type, now);
}

static void urgent_stop(fl_core_t *c, uint8_t type)
{
    urgent_of(c, type)->retrying = false;
    txq_drop_type(c, type);
}

static void run_urgent_retries(fl_core_t *c, uint64_t now)
{
    if (c->sos == FL_SOS_ACTIVE && c->sos_event.retrying && now >= c->sos_event.next_attempt_ms) {
        log_line(c, now, false, "state", "S3,sos,SOS_ACTIVE,SOS_ACTIVE");
        urgent_attempt(c, FL_MSG_SOS, c->sos_event.next_attempt_ms);
    }
    if (c->md == FL_MD_ALARM_ACTIVE && c->md_event.retrying && now >= c->md_event.next_attempt_ms) {
        log_line(c, now, false, "state", "M12,man_down,ALARM_ACTIVE,ALARM_ACTIVE");
        urgent_attempt(c, FL_MSG_MAN_DOWN, c->md_event.next_attempt_ms);
    }
}

/* ---- SOS machine (rows S1 to S6) ---------------------------------------------------------- */

static void sos_s1_or_s5(fl_core_t *c, uint64_t now)
{
    if (c->sos == FL_SOS_ACTIVE) {
        log_sos(c, now, "S5", FL_SOS_ACTIVE);
        return;
    }
    c->sos = FL_SOS_ACTIVE;
    log_sos(c, now, "S1", FL_SOS_IDLE);
    urgent_start(c, FL_MSG_SOS, now);
    buzz(c, FL_BUZZ_SOS_CONFIRM, 1);
    request_status(c, now);
}

static void sos_s6(fl_core_t *c, uint64_t now)
{
    c->sos = FL_SOS_IDLE;
    log_sos(c, now, "S6", FL_SOS_ACTIVE);
    urgent_stop(c, FL_MSG_SOS);
    request_status(c, now);
}

/* ---- Man-down machine (rows M1 to M18) ---------------------------------------------------- */

static void countdown_end(fl_core_t *c)
{
    buzz(c, FL_BUZZ_COUNT, 0); /* stop the countdown tone */
}

static void md_expire(fl_core_t *c, uint64_t now)
{
    countdown_end(c);
    md_enter(c, now, "M11", FL_MD_ALARM_ACTIVE);
    urgent_start(c, FL_MSG_MAN_DOWN, now);
    request_status(c, now);
}

/* A run of failed reads (or a silent IMU) reached the fault threshold. */
static void md_fault(fl_core_t *c, uint64_t now)
{
    switch (c->md) {
    case FL_MD_MONITORING:
        log_md_self(c, now, "M2");
        break;
    case FL_MD_IMPACT_SEEN:
        md_enter(c, now, "M5", FL_MD_MONITORING);
        break;
    case FL_MD_STILLNESS_CHECK:
        md_enter(c, now, "M8", FL_MD_MONITORING);
        break;
    default:
        /* A countdown or a latched alarm continues through an IMU fault (spec 9.3). */
        log_line(c, now, true, "fault", "imu,1,%s", fl_md_state_name(c->md));
        break;
    }
}

static void md_sample(fl_core_t *c, uint64_t now, const fl_detector_out_t *o)
{
    if (o->fault_cleared) {
        if (c->md == FL_MD_MONITORING) {
            log_md_self(c, now, "M18");
        } else {
            log_line(c, now, true, "fault", "imu,0,%s", fl_md_state_name(c->md));
        }
    }
    if (o->fault_raised) {
        md_fault(c, now); /* the period still counts toward a running countdown below */
    }
    c->md_samples++;
    switch (c->md) {
    case FL_MD_MONITORING:
        if (o->good && o->impact && !c->detector.fault) {
            md_enter(c, now, "M1", FL_MD_IMPACT_SEEN);
            memcpy(c->md_pre_mean, o->pre_mean, sizeof(c->md_pre_mean));
            c->md_pre_valid = o->pre_mean_valid;
        }
        break;
    case FL_MD_IMPACT_SEEN:
        if (c->md_samples >= FL_MD_ORIENTATION_SAMPLES) {
            int32_t post[3] = {0};
            bool post_valid = fl_detector_post_mean(&c->detector, post);
            bool changed = c->md_pre_valid && post_valid &&
                           fl_orientation_changed(&c->detector, c->md_pre_mean, post);
#ifdef FL_MD_BENCH_ANGLE_DEG
            log_line(c, now, true, "md_orientation",
                     "%d,%d,%d,%d,%" PRId32 ",%" PRId32 ",%" PRId32 ",%" PRId32 ",%" PRId32 ",%" PRId32,
                     FL_MD_BENCH_ANGLE_DEG, c->md_pre_valid, post_valid, changed,
                     c->md_pre_mean[0], c->md_pre_mean[1], c->md_pre_mean[2], post[0], post[1], post[2]);
#endif
            md_enter(c, now, changed ? "M3" : "M4",
                     changed ? FL_MD_STILLNESS_CHECK : FL_MD_MONITORING);
        }
        break;
    case FL_MD_STILLNESS_CHECK:
        if (!o->good || !o->still_window) {
            break; /* missing samples never count as stillness */
        }
        if (!o->still) {
#ifdef FL_MD_BENCH_ANGLE_DEG
            /* Allow the enclosure to settle for up to 10 seconds after orientation passes. */
            if (c->md_samples <= FL_MD_SAMPLES(10000u)) {
                c->md_still = 0;
                break;
            }
#endif
            md_enter(c, now, "M6", FL_MD_MONITORING);
            break;
        }
        if (++c->md_still >= FL_MD_STILLNESS_SAMPLES) {
            md_enter(c, now, "M7", FL_MD_COUNTDOWN);
            buzz(c, FL_BUZZ_COUNTDOWN, 0);
            request_status(c, now);
        }
        break;
    case FL_MD_COUNTDOWN:
        if (c->md_samples >= FL_MD_COUNTDOWN_SAMPLES) {
            md_expire(c, now);
        }
        break;
    case FL_MD_ALARM_ACTIVE:
        if (o->good && o->still_window && !o->still && !c->md_moved_logged) {
            c->md_moved_logged = true; /* logged once per alarm, not per sample */
            log_md_self(c, now, "M14");
        }
        break;
    case FL_MD_COOL_DOWN:
        if (o->good && o->impact) {
            log_md_self(c, now, "M16");
        }
        if (c->md_samples >= FL_MD_COOL_DOWN_SAMPLES) {
            md_enter(c, now, "M17", FL_MD_MONITORING);
        }
        break;
    }
}

/* ---- Inputs ------------------------------------------------------------------------------- */

static void user_short(fl_core_t *c, uint64_t now)
{
    if (c->md == FL_MD_COUNTDOWN) {
        countdown_end(c);
        md_enter(c, now, "M9", FL_MD_MONITORING);
        request_status(c, now);
    } else if (c->message_count > 0) {
        /* Shows the most recent message (spec 9.1). */
        c->message_until_ms = now + FL_INPUTS_MESSAGE_DISPLAY_MS;
    }
}

static void user_hold(fl_core_t *c, uint64_t now)
{
    bool sos_active = c->sos == FL_SOS_ACTIVE;
    if (c->md == FL_MD_ALARM_ACTIVE) {
        urgent_stop(c, FL_MSG_MAN_DOWN);
        md_enter(c, now, "M15", FL_MD_COOL_DOWN);
        request_status(c, now);
        if (sos_active) {
            sos_s6(c, now);
        }
    } else if (sos_active) {
        sos_s6(c, now);
    }
    /* With no active alarm a hold only affects the display (spec 9.3). */
}

static void sos_hold(fl_core_t *c, uint64_t now)
{
    if (c->md == FL_MD_COUNTDOWN) {
        countdown_end(c);
        md_enter(c, now, "M10", FL_MD_MONITORING);
    }
    sos_s1_or_s5(c, now);
}

void fl_core_button(fl_core_t *c, uint64_t now, fl_input_t input, fl_button_event_t event)
{
    if (input == FL_INPUT_SOS) {
        if (event == FL_BUTTON_HOLD) {
            sos_hold(c, now);
        } else if (event == FL_BUTTON_SHORT) {
            log_sos(c, now, "S2", c->sos); /* released before 1,500 ms: nothing happens */
        }
    } else if (event == FL_BUTTON_SHORT) {
        user_short(c, now);
    } else if (event == FL_BUTTON_HOLD) {
        user_hold(c, now);
    }
    update_screen(c, now);
}

/* ---- Sensors ------------------------------------------------------------------------------ */

static void motion_update(fl_core_t *c, uint64_t now, bool active)
{
    if (active) {
        c->motion_active_ms = now;
        if (!c->moving) {
            c->moving = true;
            log_line(c, now, false, "motion", "1");
            request_status(c, now); /* still to moving reports at once */
        }
    } else if (c->moving && now - c->motion_active_ms >= FL_MAN_DOWN_STILL_HOLD_MS) {
        c->moving = false;
        log_line(c, now, false, "motion", "0");
    }
}

static bool speed_moving(const fl_core_t *c, uint64_t now)
{
    return fix_current(c, now) && c->fix.speed_cms > FL_MAN_DOWN_MOVING_SPEED_CMS;
}

void fl_core_imu(fl_core_t *c, uint64_t now, const fl_imu_sample_t *sample)
{
    c->imu_event_ms = now;
    fl_detector_out_t o;
    fl_detector_push(&c->detector, sample, &o);
    md_sample(c, now, &o);
    if (o.good) {
        motion_update(c, now, (o.moving_window && o.moving_accel) || speed_moving(c, now));
    }
    update_screen(c, now);
}

void fl_core_fix(fl_core_t *c, uint64_t now, const fl_core_fix_t *fix)
{
    bool was_valid = fix_current(c, now);
    c->fix = *fix;
    c->fix_rx_ms = now;
    c->fix_seen = true;
    if (fix->valid && fix->fix_time != 0) {
        c->last_valid = *fix;
        c->have_last_fix = true;
        c->utc_s = fix->fix_time;
        c->utc_rx_ms = now;
    } else {
        c->fix.valid = false;
    }
    bool valid = fix_current(c, now);
    if (valid != was_valid || valid != c->fix_logged_valid ||
        now - c->fix_logged_ms >= FIX_LOG_PERIOD_MS || c->fix_logged_ms == 0) {
        c->fix_logged_ms = now;
        c->fix_logged_valid = valid;
        log_line(c, now, false, "fix", "%d,%" PRIu32 ",%" PRId32 ",%" PRId32 ",%u,%u,%u", valid,
             valid ? fix->fix_time : 0u, fix->lat_e7, fix->lon_e7, fix->speed_cms, fix->hdop_x10,
             fix->sats);
    }
    motion_update(c, now, speed_moving(c, now));
    update_screen(c, now);
}

void fl_core_battery(fl_core_t *c, uint64_t now, uint16_t battery_mv, bool low)
{
    c->battery_mv = battery_mv;
    c->battery_low = low;
    log_line(c, now, false, "bat", "%u,%d", battery_mv, low);
    update_screen(c, now);
}

/* ---- Receive path (spec sections 3.4 and 5) ----------------------------------------------- */

static void log_rx(fl_core_t *c, uint64_t now, const fl_header_t *h, int16_t rssi, int8_t snr,
                   const char *result)
{
    log_line(c, now, false, "rx", "%s,%u,%u,%" PRIu32 ",%u,%u,%d,%d,%s",
         h != NULL ? fl_msg_type_name(h->type) : "UNKNOWN", h != NULL ? h->src : 0u,
         h != NULL ? h->dst : 0u, h != NULL ? h->counter : 0u, h != NULL ? h->hop_count : 0u,
         h != NULL ? h->last_hop : 0u, rssi, snr, result);
}

static void reject(fl_core_t *c, uint64_t now, const fl_header_t *h, int16_t rssi, int8_t snr,
                   fl_rx_result_t why)
{
    c->stats.rx_rejected[why]++;
    log_rx(c, now, h, rssi, snr, fl_rx_result_name(why));
}

static void relay_path(fl_core_t *c, uint64_t now, const uint8_t *packet, size_t len,
                       const fl_header_t *h, int16_t rssi, int8_t snr)
{
    if (!c->cfg.relay_enabled || !c->can_transmit) {
        log_rx(c, now, h, rssi, snr, "relay_off");
        return;
    }
    fl_relay_verdict_t v = fl_relay_check(&c->relay, packet, len, now);
    if (v == FL_RELAY_OK && txq_count(c, FL_TXC_RELAY) >= FL_RELAY_QUEUED_MAX) {
        c->stats.relay_dropped++;
        log_rx(c, now, h, rssi, snr, "relay_queue_full");
        return;
    }
    log_rx(c, now, h, rssi, snr, fl_relay_verdict_name(v));
    if (v != FL_RELAY_OK) {
        return;
    }
    fl_txq_entry_t *e = txq_alloc(c);
    if (e == NULL) {
        c->stats.relay_dropped++;
        return;
    }
    e->cls = FL_TXC_RELAY;
    e->type = h->type;
    e->not_before_ms = now + rnd(c, FL_TIMING_RELAY_DELAY_MIN_MS, FL_TIMING_RELAY_DELAY_MAX_MS);
    e->raw_len = (uint8_t)len;
    fl_packet_relayed_copy(packet, len, c->cfg.dev_id, e->raw);
}

static void on_event_ack(fl_core_t *c, uint64_t now, const fl_event_ack_body_t *a)
{
    fl_urgent_t *u = urgent_of(c, a->event_type);
    bool active = a->event_type == FL_MSG_SOS ? c->sos == FL_SOS_ACTIVE
                                              : c->md == FL_MD_ALARM_ACTIVE;
    bool matches = active && u->event_id == a->event_id;
    log_line(c, now, true, "event_ack", "%s,%u,%d", fl_msg_type_name(a->event_type), a->event_id,
         matches);
    if (!matches || !u->retrying) {
        return;
    }
    urgent_stop(c, a->event_type);
    if (a->event_type == FL_MSG_SOS) {
        log_sos(c, now, "S4", FL_SOS_ACTIVE);
    } else {
        log_md_self(c, now, "M13");
    }
}

static void present_message(fl_core_t *c, uint64_t now, const fl_command_body_t *cmd)
{
    memmove(&c->messages[1], &c->messages[0],
            (FL_INPUTS_MESSAGE_HISTORY - 1u) * sizeof(c->messages[0]));
    for (size_t i = 0; i < cmd->text_len; i++) {
        uint8_t b = cmd->text[i];
        bool ok = b >= FL_PACKET_COMMAND_TEXT_MIN_BYTE && b <= FL_PACKET_COMMAND_TEXT_MAX_BYTE;
        c->messages[0].text[i] = ok ? (char)b : '?';
    }
    c->messages[0].text[cmd->text_len] = '\0';
    if (c->message_count < FL_INPUTS_MESSAGE_HISTORY) {
        c->message_count++;
    }
    buzz(c, FL_BUZZ_MESSAGE, 1);
    /* During a countdown or an alarm the message waits; update_screen shows it afterwards. */
    if (c->md == FL_MD_COUNTDOWN || c->md == FL_MD_ALARM_ACTIVE || c->sos == FL_SOS_ACTIVE) {
        c->message_pending = true;
        c->message_until_ms = 0;
    } else {
        c->message_pending = false;
        c->message_until_ms = now + FL_INPUTS_MESSAGE_DISPLAY_MS;
    }
}

static void queue_command_ack(fl_core_t *c, uint64_t now, uint16_t cmd_id, uint8_t result)
{
    fl_txq_entry_t *e = txq_alloc(c);
    if (e == NULL) {
        return; /* the command post retries, and every attempt is answered */
    }
    e->cls = FL_TXC_ACK;
    e->type = FL_MSG_COMMAND_ACK;
    e->not_before_ms = now + rnd(c, 0, FL_TIMING_ACK_JITTER_MAX_MS);
    e->ack_cmd_id = cmd_id;
    e->ack_result = result;
}

void fl_core_radio_rx(fl_core_t *c, uint64_t now, const uint8_t *packet, size_t len,
                      int16_t rssi, int8_t snr)
{
    fl_header_t h;
    /* Step 1 */
    fl_rx_result_t r = fl_header_parse(packet, len, c->cfg.net_id, &h);
    if (r != FL_RX_OK) {
        /* The raw header fields are logged when the packet has them (protocol/tracker-log.md). */
        reject(c, now, len >= FL_PACKET_HEADER_LEN ? &h : NULL, rssi, snr, r);
        return;
    }
    if (!c->cfg.provisioned) {
        return;
    }
    if (h.dst != c->cfg.dev_id) {
        relay_path(c, now, packet, len, &h, rssi, snr);
        return;
    }
    if (c->relay_only && h.src == FL_PACKET_ADDR_COMMAND_POST && h.hop_count == 0) {
        log_rx(c, now, &h, rssi, snr, "relay_only_drop");
        return;
    }
    /* Step 2 */
    r = fl_check_receiver(&h, c->cfg.dev_id);
    if (r != FL_RX_OK) {
        reject(c, now, &h, rssi, snr, r);
        return;
    }
    if (!c->can_transmit) {
        log_rx(c, now, &h, rssi, snr, "state_error");
        return;
    }
    /* Step 3: pre-check without changing the window. */
    fl_replay_result_t fresh = fl_replay_check(&c->store.downlink, h.counter);
    if (fresh != FL_REPLAY_NEW) {
        reject(c, now, &h, rssi, snr,
               fresh == FL_REPLAY_DUPLICATE ? FL_REJECT_DUPLICATE : FL_REJECT_STALE);
        return;
    }
    /* Step 4 */
    uint8_t plaintext[FL_BODY_MAX];
    size_t plen = 0;
    r = fl_packet_open(c->cfg.key, packet, len, &h, plaintext, &plen);
    if (r != FL_RX_OK) {
        reject(c, now, &h, rssi, snr, r);
        return;
    }
    /* Steps 5 to 7. The body is parsed first only so that one commit can mark the counter and,
     * for a new command, its cmd_id; the counter is marked even when the body is invalid. */
    fl_body_t body;
    fl_rx_result_t body_result = fl_body_decode(h.type, plaintext, plen, &body);
    memset(plaintext, 0, sizeof(plaintext));
    bool new_command = body_result == FL_RX_OK && h.type == FL_MSG_COMMAND &&
                       fl_replay_check(&c->store.commands, body.u.command.cmd_id) == FL_REPLAY_NEW;
    if (!fl_store_accept_downlink(&c->store, h.counter, new_command ? body.u.command.cmd_id : 0)) {
        log_rx(c, now, &h, rssi, snr, "persist_failed"); /* never act on an unsaved window */
        return;
    }
    if (body_result != FL_RX_OK) {
        reject(c, now, &h, rssi, snr, body_result);
        return;
    }
    c->stats.rx_accepted++;
    log_rx(c, now, &h, rssi, snr, "accepted");
    if (h.type == FL_MSG_EVENT_ACK) {
        on_event_ack(c, now, &body.u.event_ack);
    } else {
        const fl_command_body_t *cmd = &body.u.command;
        uint8_t result = (uint8_t)(new_command ? FL_COMMAND_ACK_RESULTS_ACCEPTED
                                               : FL_COMMAND_ACK_RESULTS_DUPLICATE);
        log_line(c, now, true, "cmd", "%u,%u,%u,%d", cmd->cmd_id, cmd->attempt, result, new_command);
        queue_command_ack(c, now, cmd->cmd_id, result);
        if (new_command) {
            present_message(c, now, cmd);
        }
    }
    update_screen(c, now);
}

/* ---- Transmit (decision 0036) ------------------------------------------------------------- */

static fl_txq_entry_t *txq_best(fl_core_t *c, uint64_t now)
{
    fl_txq_entry_t *best = NULL;
    for (size_t i = 0; i < FL_TXQ_LEN; i++) {
        fl_txq_entry_t *e = &c->txq[i];
        if (!e->used || e->not_before_ms > now) {
            continue;
        }
        if (best == NULL || e->cls < best->cls ||
            (e->cls == best->cls && (e->not_before_ms < best->not_before_ms ||
                                     (e->not_before_ms == best->not_before_ms &&
                                      e->seq < best->seq)))) {
            best = e;
        }
    }
    return best;
}

static void fill_status(fl_core_t *c, uint64_t now, fl_status_body_t *s)
{
    bool valid = fix_current(c, now);
    /* HDOP and satellites are reported as the receiver gives them, with or without a fix,
     * unless its readings have stopped. */
    bool fresh = c->fix_seen && now - c->fix_rx_ms <= FIX_STALE_MS;
    s->fix_time = valid ? c->fix.fix_time : 0u;
    s->lat_e7 = valid ? c->fix.lat_e7 : 0;
    s->lon_e7 = valid ? c->fix.lon_e7 : 0;
    s->speed_cms = valid ? c->fix.speed_cms : 0u;
    s->hdop_x10 = fresh ? c->fix.hdop_x10 : (uint8_t)FL_HDOP_UNKNOWN;
    s->sats = fresh ? c->fix.sats : 0u;
    s->battery_mv = c->battery_mv;
    s->flags = flags_at(c, now);
}

static void fill_urgent(fl_core_t *c, uint64_t now, uint8_t type, fl_urgent_body_t *u)
{
    const fl_urgent_t *ev = urgent_of(c, type);
    u->event_id = ev->event_id;
    u->attempt = ev->attempt;
    u->fix_time = c->have_last_fix ? c->last_valid.fix_time : 0u;
    u->lat_e7 = c->have_last_fix ? c->last_valid.lat_e7 : 0;
    u->lon_e7 = c->have_last_fix ? c->last_valid.lon_e7 : 0;
    u->flags = flags_at(c, now);
}

bool fl_core_next_tx(fl_core_t *c, uint64_t now, fl_tx_t *out)
{
    if (!c->can_transmit || c->inflight.busy) {
        return false;
    }
    fl_txq_entry_t *e = txq_best(c, now);
    if (e == NULL) {
        return false;
    }
    fl_txq_entry_t entry = *e;
    e->used = false;
    memset(out, 0, sizeof(*out));
    out->id = ++c->tx_id;
    out->cls = entry.cls;
    out->type = entry.type;
    fl_inflight_t inf = {.busy = true, .id = out->id, .cls = entry.cls, .type = entry.type};

    if (entry.cls == FL_TXC_RELAY) {
        memcpy(out->data, entry.raw, entry.raw_len);
        out->len = entry.raw_len;
        fl_header_t h;
        (void)fl_header_parse(entry.raw, entry.raw_len, -1, &h);
        inf.counter = h.counter;
        inf.src = h.src;
        inf.dst = h.dst;
        inf.hop_count = h.hop_count;
    } else {
        fl_body_t body;
        memset(&body, 0, sizeof(body));
        body.type = entry.type;
        if (entry.type == FL_MSG_STATUS) {
            fill_status(c, now, &body.u.status);
        } else if (entry.type == FL_MSG_SOS || entry.type == FL_MSG_MAN_DOWN) {
            fill_urgent(c, now, entry.type, &body.u.urgent);
            inf.logical_id = body.u.urgent.event_id;
            inf.attempt = body.u.urgent.attempt;
        } else {
            body.u.command_ack.cmd_id = entry.ack_cmd_id;
            body.u.command_ack.result = entry.ack_result;
            inf.logical_id = entry.ack_cmd_id;
        }
        uint32_t counter;
        if (!fl_store_take_counter(&c->store, &counter)) {
            c->stats.tx_blocked++;
            log_line(c, now, true, "tx_blocked", "%s", fl_msg_type_name(entry.type));
            return false;
        }
        fl_header_t h = {
            .version = FL_PACKET_PROTOCOL_VERSION,
            .type = entry.type,
            .net_id = c->cfg.net_id,
            .src = c->cfg.dev_id,
            .dst = FL_PACKET_ADDR_COMMAND_POST,
            .counter = counter,
            .hop_count = 0,
            .hop_limit = FL_PACKET_HOP_LIMIT,
            .last_hop = c->cfg.dev_id,
        };
        out->len = fl_packet_seal(c->cfg.key, &h, &body, out->data);
        if (out->len == 0) {
            c->stats.tx_errors++;
            return false;
        }
        inf.counter = counter;
        inf.src = h.src;
        inf.dst = h.dst;
    }
    inf.len = (uint8_t)out->len;
    c->inflight = inf;
    return true;
}

void fl_core_tx_done(fl_core_t *c, uint64_t now, uint32_t id, fl_tx_done_t result)
{
    if (!c->inflight.busy || c->inflight.id != id) {
        return;
    }
    fl_inflight_t inf = c->inflight;
    c->inflight.busy = false;
    static const char *const RESULT[] = {"ok", "busy", "error"};
    const char *status = (unsigned)result <= FL_TX_DONE_ERROR ? RESULT[result] : "error";
    if (result == FL_TX_DONE_OK) {
        c->stats.tx_packets++;
    } else if (result == FL_TX_DONE_BUSY) {
        c->stats.tx_busy++;
    } else {
        c->stats.tx_errors++;
    }
    if (inf.cls == FL_TXC_RELAY) {
        if (result == FL_TX_DONE_OK) {
            c->stats.relayed++;
        }
        log_line(c, now, false, "relay", "%s,%u,%u,%" PRIu32 ",%u,%s", fl_msg_type_name(inf.type),
             inf.src, inf.dst, inf.counter, inf.hop_count, status);
    } else {
        log_line(c, now, inf.cls == FL_TXC_URGENT, "tx", "%s,%" PRIu32 ",%u,%u,%u,%s",
             fl_msg_type_name(inf.type), inf.counter, inf.logical_id, inf.attempt, inf.len,
             status);
    }
}

/* ---- Lifecycle ---------------------------------------------------------------------------- */

void fl_core_set_relay_only(fl_core_t *c, bool on)
{
    c->relay_only = on;
}

void fl_core_init(fl_core_t *c, const fl_core_config_t *cfg, const fl_ports_t *ports,
                  uint64_t now)
{
    memset(c, 0, sizeof(*c));
    c->cfg = *cfg;
    c->ports = *ports;
    fl_detector_init(&c->detector);
    c->imu_event_ms = now;
    c->status_due_ms = UINT64_MAX;
    fl_relay_init(&c->relay, cfg->dev_id, cfg->net_id);

    bool id_ok = cfg->dev_id >= FL_PACKET_TRACKER_ID_MIN && cfg->dev_id <= FL_PACKET_TRACKER_ID_MAX;
    if (!cfg->provisioned || !id_ok) {
        c->cfg.provisioned = false;
        c->fault_screen = FL_SCREEN_NOT_PROVISIONED;
    } else {
        fl_store_status_t st = fl_store_open(&c->store, &ports->kv, cfg->key_ver);
        c->can_transmit = st == FL_STORE_OK;
        c->fault_screen = FL_SCREEN_STATE_ERROR;
        if (!c->can_transmit) {
            log_line(c, now, true, "state_error", "%s", fl_store_status_name(st));
        }
    }
    log_line(c, now, true, "boot", "%s,%s,%u,%u,%d,%d", cfg->reset_reason ? cfg->reset_reason : "",
         cfg->fw_version ? cfg->fw_version : "", cfg->dev_id, cfg->key_ver, cfg->relay_enabled,
         c->can_transmit);
    if (c->can_transmit) {
        request_status(c, now); /* the command post hears the tracker soon after boot */
    } else {
        buzz(c, FL_BUZZ_ERROR, 1);
    }
    update_screen(c, now);
}

void fl_core_tick(fl_core_t *c, uint64_t now)
{
    if (c->can_transmit) {
        run_urgent_retries(c, now);
        run_status_schedule(c, now);
    }
    if (!c->detector.fault && now - c->imu_event_ms >= IMU_SILENT_MS) {
        /* The IMU task stopped reporting: the same as a run of failed reads. */
        c->detector.fault = true;
        c->detector.consecutive_failures = FL_INPUTS_IMU_FAULT_AFTER_READS;
        md_fault(c, now);
    }
    if (c->md == FL_MD_COUNTDOWN && now - c->md_entered_ms >= COUNTDOWN_BACKSTOP_MS) {
        md_expire(c, now);
    }
    fl_store_background(&c->store);
    update_screen(c, now);
}

static uint64_t min64(uint64_t a, uint64_t b)
{
    return a < b ? a : b;
}

uint64_t fl_core_next_deadline(const fl_core_t *c)
{
    uint64_t t = UINT64_MAX;
    if (c->can_transmit) {
        t = c->status_due_ms;
        if (c->sos == FL_SOS_ACTIVE && c->sos_event.retrying) {
            t = min64(t, c->sos_event.next_attempt_ms);
        }
        if (c->md == FL_MD_ALARM_ACTIVE && c->md_event.retrying) {
            t = min64(t, c->md_event.next_attempt_ms);
        }
        for (size_t i = 0; i < FL_TXQ_LEN && !c->inflight.busy; i++) {
            if (c->txq[i].used) {
                t = min64(t, c->txq[i].not_before_ms);
            }
        }
    }
    if (!c->detector.fault) {
        t = min64(t, c->imu_event_ms + IMU_SILENT_MS);
    }
    if (c->md == FL_MD_COUNTDOWN) {
        t = min64(t, c->md_entered_ms + COUNTDOWN_BACKSTOP_MS);
    }
    if (c->message_until_ms != 0) {
        t = min64(t, c->message_until_ms);
    }
    return t;
}
