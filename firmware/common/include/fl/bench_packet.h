/*
 * Raw LoRa packet used by the Phase 2 bench checks (decision 0031).
 *
 * Phase 2 tests the radio before the encrypted protocol exists, so the bring-up firmware sends
 * this plain packet. It is 45 bytes, the size of an encrypted STATUS, so it has the same airtime
 * at FL1. The magic "FLB2" cannot be mistaken for a protocol packet, whose first byte is
 * ver_type (protocol version 1 in the high 3 bits). tools/bench decodes it with
 * fireteam_link.bench.packets.
 *
 * Layout, little-endian: magic[4] "FLB2", sender u8, kind u8, seq u32, uptime_ms u32,
 * battery_mv u16, flags u8, sats u8, lat_e7 i32, lon_e7 i32, then zero padding.
 */
#ifndef FL_BENCH_PACKET_H
#define FL_BENCH_PACKET_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define FL_BENCH_PACKET_LEN 45u
#define FL_BENCH_KIND_PERIODIC 1u /* the every-10-seconds packet of the bring-up load */
#define FL_BENCH_KIND_COMMANDED 2u /* sent by the `radio send` console command */

/* Same bit positions as the STATUS flags they mirror. */
#define FL_BENCH_FLAG_FIX_VALID 0x01u
#define FL_BENCH_FLAG_LOW_BATTERY 0x20u
#define FL_BENCH_FLAG_IMU_FAULT 0x80u

typedef struct {
    uint8_t sender;
    uint8_t kind;
    uint32_t seq;
    uint32_t uptime_ms;
    uint16_t battery_mv;
    uint8_t flags;
    uint8_t sats;
    int32_t lat_e7;
    int32_t lon_e7;
} fl_bench_packet_t;

void fl_bench_packet_encode(const fl_bench_packet_t *p, uint8_t out[FL_BENCH_PACKET_LEN]);

/* False unless `len` is FL_BENCH_PACKET_LEN, the magic matches, and the padding is zero. */
bool fl_bench_packet_decode(const uint8_t *data, size_t len, fl_bench_packet_t *p);

#ifdef __cplusplus
}
#endif

#endif /* FL_BENCH_PACKET_H */
