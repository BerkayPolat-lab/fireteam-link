/*
 * The tracker core: everything the tracker decides, as plain C driven by events (decisions 0032
 * to 0041).
 *
 * One app task owns an fl_core_t. Other tasks post events to that task's queue; it calls exactly
 * one fl_core_* function per event, then fl_core_tick, and hands packets to the radio task with
 * fl_core_next_tx whenever the radio is free. Nothing in here blocks or reads a clock: every
 * call carries the monotonic time in milliseconds, which is what makes the host tests exact.
 *
 * Behavior follows protocol/spec.md: status reports and cadence (sections 3.3 and 8), SOS and
 * man-down state tables row by row (section 9.3), the detector (9.4), message presentation (9.2),
 * the downlink receive order (3.4), relay (5), and counters and IDs (4.3 to 4.6).
 */
#ifndef FL_TRACKER_CORE_H
#define FL_TRACKER_CORE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "fl/debounce.h"
#include "fl/imu_convert.h"
#include "fl/packet.h"
#include "fl/relay.h"
#include "fl_tracker/detector.h"
#include "fl_tracker/ports.h"
#include "fl_tracker/store.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Identity and settings from the read-only fl_keys partition (decisions 0007 and 0040). */
typedef struct {
    bool provisioned; /* false: "Not provisioned", nothing is ever sent */
    uint8_t net_id;
    uint8_t dev_id;
    uint16_t key_ver;
    uint8_t key[FL_PACKET_KEY_LEN];
    bool relay_enabled;
    uint32_t boot_id;
    const char *fw_version;
    const char *reset_reason;
} fl_core_config_t;

typedef enum { FL_INPUT_SOS = 0, FL_INPUT_USER = 1 } fl_input_t;

/* One GNSS reading, posted about once a second. `valid` needs a fix and a valid date and time,
 * so fix_time is never 0 when it is set. */
typedef struct {
    bool valid;
    uint32_t fix_time;
    int32_t lat_e7;
    int32_t lon_e7;
    uint16_t speed_cms;
    uint8_t hdop_x10;
    uint8_t sats;
} fl_core_fix_t;

/* Transmit priority classes, highest first (decision 0036). */
typedef enum {
    FL_TXC_URGENT = 0, /* SOS, MAN_DOWN */
    FL_TXC_ACK,        /* COMMAND_ACK */
    FL_TXC_RELAY,      /* relayed packets */
    FL_TXC_STATUS,     /* STATUS */
} fl_tx_class_t;

typedef enum { FL_TX_DONE_OK = 0, FL_TX_DONE_BUSY = 1, FL_TX_DONE_ERROR = 2 } fl_tx_done_t;

/* A packet for the radio task. */
typedef struct {
    uint32_t id;
    fl_tx_class_t cls;
    uint8_t type;
    size_t len;
    uint8_t data[FL_PACKET_MAX_PACKET_LEN];
} fl_tx_t;

typedef enum { FL_SOS_IDLE = 0, FL_SOS_ACTIVE } fl_sos_state_t;

typedef enum {
    FL_MD_MONITORING = 0,
    FL_MD_IMPACT_SEEN,
    FL_MD_STILLNESS_CHECK,
    FL_MD_COUNTDOWN,
    FL_MD_ALARM_ACTIVE,
    FL_MD_COOL_DOWN,
} fl_md_state_t;

/* A logical urgent event: SOS or MAN_DOWN. */
typedef struct {
    bool retrying;        /* attempts continue until the matching EVENT_ACK */
    uint16_t event_id;
    uint8_t attempt;      /* the last attempt created, 1 to 255 */
    uint64_t next_attempt_ms;
} fl_urgent_t;

#define FL_TXQ_LEN 12u
#define FL_RELAY_QUEUED_MAX 6u

typedef struct {
    bool used;
    fl_tx_class_t cls;
    uint8_t type;
    uint64_t not_before_ms;
    uint32_t seq;
    uint16_t ack_cmd_id;
    uint8_t ack_result;
    uint8_t raw_len;
    uint8_t raw[FL_PACKET_MAX_PACKET_LEN];
} fl_txq_entry_t;

/* The packet handed to the radio, kept for its log record. */
typedef struct {
    bool busy;
    uint32_t id;
    fl_tx_class_t cls;
    uint8_t type;
    uint32_t counter;
    uint16_t logical_id;
    uint8_t attempt;
    uint8_t len;
    uint8_t src;
    uint8_t dst;
    uint8_t hop_count;
} fl_inflight_t;

typedef struct {
    char text[FL_PACKET_MAX_COMMAND_TEXT + 1];
} fl_message_t;

typedef struct {
    uint32_t tx_packets;
    uint32_t tx_busy;
    uint32_t tx_errors;
    uint32_t rx_accepted;
    uint32_t rx_rejected[FL_REJECT_COUNT];
    uint32_t relayed;
    uint32_t relay_dropped;
    uint32_t tx_blocked; /* no counter available */
} fl_core_stats_t;

typedef struct {
    fl_core_config_t cfg;
    fl_ports_t ports;
    fl_store_t store;
    bool can_transmit;
    fl_screen_kind_t fault_screen; /* NOT_PROVISIONED or STATE_ERROR when !can_transmit */

    /* Sensors */
    fl_core_fix_t fix;          /* current */
    uint64_t fix_rx_ms;
    bool fix_seen;              /* a GNSS reading has arrived since boot */
    bool have_last_fix;
    fl_core_fix_t last_valid;   /* for SOS and MAN_DOWN */
    uint32_t utc_s;             /* last GNSS UTC, for log records */
    uint64_t utc_rx_ms;
    uint64_t fix_logged_ms;
    bool fix_logged_valid;
    uint16_t battery_mv;
    bool battery_low;
    fl_detector_t detector;
    uint64_t imu_event_ms;

    /* Motion mode and cadence */
    bool moving;
    uint64_t motion_active_ms;
    uint64_t status_due_ms;

    /* SOS machine */
    fl_sos_state_t sos;
    fl_urgent_t sos_event;

    /* Man-down machine */
    fl_md_state_t md;
    uint32_t md_samples;        /* IMU periods in the current state */
    uint32_t md_still;          /* consecutive still samples in STILLNESS_CHECK */
    uint32_t md_failures;       /* consecutive failed reads in the current state */
    int32_t md_pre_mean[3];
    bool md_pre_valid;
    bool md_moved_logged;
    uint64_t md_entered_ms;
    fl_urgent_t md_event;

    /* Messages */
    fl_message_t messages[FL_INPUTS_MESSAGE_HISTORY];
    uint8_t message_count;      /* newest at index 0 */
    bool message_pending;       /* arrived while a higher-priority screen was up */
    uint64_t message_until_ms;  /* the message screen stays up until then */
    fl_screen_t screen;
    bool screen_sent;

    /* Radio */
    fl_relay_t relay;
    bool relay_only;            /* bench: ignore packets heard directly from the command post */
    fl_txq_entry_t txq[FL_TXQ_LEN];
    uint32_t txq_seq;
    uint32_t tx_id;
    fl_inflight_t inflight;
    fl_core_stats_t stats;
} fl_core_t;

void fl_core_init(fl_core_t *core, const fl_core_config_t *cfg, const fl_ports_t *ports,
                  uint64_t now_ms);

/* Debounced button events (fl/debounce.h). The SOS button's hold is FL_INPUTS_SOS_HOLD_MS and
 * the user button's FL_INPUTS_CANCEL_HOLD_MS. */
void fl_core_button(fl_core_t *core, uint64_t now_ms, fl_input_t input, fl_button_event_t event);

/* One 20 ms IMU period; `sample` is NULL for a failed read. */
void fl_core_imu(fl_core_t *core, uint64_t now_ms, const fl_imu_sample_t *sample);

void fl_core_fix(fl_core_t *core, uint64_t now_ms, const fl_core_fix_t *fix);

void fl_core_battery(fl_core_t *core, uint64_t now_ms, uint16_t battery_mv, bool low);

/* A packet the radio received with a good PHY CRC. */
void fl_core_radio_rx(fl_core_t *core, uint64_t now_ms, const uint8_t *packet, size_t len,
                      int16_t rssi_dbm_x10, int8_t snr_db_x4);

/* Processes every deadline up to `now_ms` and runs background storage work. */
void fl_core_tick(fl_core_t *core, uint64_t now_ms);

/* The earliest time fl_core_tick or fl_core_next_tx has work, or UINT64_MAX. While a packet is
 * with the radio, queued packets do not count: fl_core_tx_done comes first. */
uint64_t fl_core_next_deadline(const fl_core_t *core);

/* The highest-priority packet that is due, sealed with a fresh counter. False if none is due,
 * a packet is already with the radio, or the tracker may not transmit. */
bool fl_core_next_tx(fl_core_t *core, uint64_t now_ms, fl_tx_t *out);

/* The radio's outcome for packet `id`: sent, skipped because the channel stayed busy, or failed.
 * A skipped attempt is not retried early; every schedule is kept. */
void fl_core_tx_done(fl_core_t *core, uint64_t now_ms, uint32_t id, fl_tx_done_t result);

/* Bench only: drop packets heard directly from the command post, so this tracker's downlinks
 * must arrive through a relay (decision 0042). */
void fl_core_set_relay_only(fl_core_t *core, bool on);

/* STATUS flags at `now_ms`. */
uint8_t fl_core_flags(const fl_core_t *core, uint64_t now_ms);

/* The newest message (`index` 0) and older ones, or NULL. */
const char *fl_core_message(const fl_core_t *core, uint8_t index);

const char *fl_md_state_name(fl_md_state_t state);
const char *fl_msg_type_name(uint8_t type);

#ifdef __cplusplus
}
#endif

#endif /* FL_TRACKER_CORE_H */
