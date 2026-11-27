/*
 * SX1262 radio at profile FL1, shared by the tracker and the gateway (decision 0028).
 *
 * RadioLib does the radio work behind this C interface. Every function must be called from the
 * single task that owns the radio; the DIO1 interrupt only wakes that task.
 */
#ifndef FL_RADIO_H
#define FL_RADIO_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

/* RF front end after the SX1262; the pins and their levels come from decision 0021. */
typedef enum {
    FL_FEM_KCT8103L = 1, /* Tracker V2 and WiFi LoRa 32 V4.3: CSD enable, CTX high in TX */
    FL_FEM_GC1109 = 2,   /* WiFi LoRa 32 V4.2: EN enable, CPS high for full PA, CTX on DIO2 */
} fl_fem_t;

typedef struct {
    int sck, miso, mosi, nss, rst, busy, dio1;
    uint16_t tcxo_mv;
    fl_fem_t fem;
    int fem_power;  /* front-end supply switch, high = on */
    int fem_enable; /* CSD (KCT8103L) or EN (GC1109), high = on */
    int fem_tx;     /* CTX (KCT8103L, high in TX) or CPS (GC1109, held high) */
    int8_t chip_power_dbm;
} fl_radio_config_t;

/* TX_RESULT status codes (spec section 6.2). */
typedef enum {
    FL_RADIO_TX_OK = 0,
    FL_RADIO_TX_CHANNEL_BUSY = 1,
    FL_RADIO_TX_TOO_LONG = 3,
    FL_RADIO_TX_ERROR = 4,
} fl_radio_tx_status_t;

#define FL_RADIO_MAX_PACKET 255u

typedef struct {
    uint8_t data[FL_RADIO_MAX_PACKET];
    size_t len;
    int16_t rssi_dbm_x10;
    int8_t snr_db_x4;
    int32_t freq_err_hz;
    bool crc_error;
} fl_radio_rx_t;

typedef struct {
    uint32_t rx_ok;
    uint32_t rx_crc_errors;
    uint32_t tx_ok;
    uint32_t tx_failed;
    uint32_t cad_busy;
    uint32_t radio_errors;
} fl_radio_stats_t;

/* What the radio was configured with, what it reads back, and the last measured airtime. */
typedef struct {
    uint32_t frequency_hz;
    uint32_t bandwidth_hz;
    uint8_t spreading_factor;
    uint8_t coding_rate_denominator;
    uint16_t preamble_symbols;
    uint8_t sync_word;
    bool explicit_header;
    bool phy_crc;
    bool low_data_rate_optimize;
    int8_t chip_power_dbm;
    uint16_t tcxo_mv;
    uint8_t fem;
    uint8_t sync_word_regs[2];   /* read back: LoRa sync word registers 0x0740 and 0x0741 */
    uint16_t expected_airtime_ms; /* RadioLib's formula for the last packet length */
    uint16_t measured_airtime_ms; /* time the last transmission actually took */
    uint16_t last_tx_len;
} fl_radio_dump_t;

esp_err_t fl_radio_init(const fl_radio_config_t *config);

/* Channel activity detection with up to FL_FRAMING_CAD_RETRIES retries after a random
 * 50 to 150 ms wait, then transmission, then back to continuous receive. */
fl_radio_tx_status_t fl_radio_send(const uint8_t *data, size_t len, uint16_t *airtime_ms);

/* Waits up to `timeout_ms` for a received packet. True when `out` holds one, including a packet
 * that failed the PHY CRC (`crc_error`), which callers count and drop. */
bool fl_radio_receive(fl_radio_rx_t *out, uint32_t timeout_ms);

/* Time the last successful transmission actually took, in milliseconds. */
uint16_t fl_radio_last_measured_ms(void);

void fl_radio_stats(fl_radio_stats_t *out);
void fl_radio_dump(fl_radio_dump_t *out);

#ifdef __cplusplus
}
#endif

#endif /* FL_RADIO_H */
