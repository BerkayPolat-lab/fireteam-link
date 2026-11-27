#include "fl/bench_packet.h"

#include <string.h>

static const uint8_t MAGIC[4] = {'F', 'L', 'B', '2'};
#define FIELDS_END 26u

static void put16(uint8_t *p, uint16_t v)
{
    p[0] = (uint8_t)v;
    p[1] = (uint8_t)(v >> 8);
}

static void put32(uint8_t *p, uint32_t v)
{
    for (int i = 0; i < 4; i++) {
        p[i] = (uint8_t)(v >> (8 * i));
    }
}

static uint32_t get32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

void fl_bench_packet_encode(const fl_bench_packet_t *p, uint8_t out[FL_BENCH_PACKET_LEN])
{
    memset(out, 0, FL_BENCH_PACKET_LEN);
    memcpy(out, MAGIC, sizeof(MAGIC));
    out[4] = p->sender;
    out[5] = p->kind;
    put32(&out[6], p->seq);
    put32(&out[10], p->uptime_ms);
    put16(&out[14], p->battery_mv);
    out[16] = p->flags;
    out[17] = p->sats;
    put32(&out[18], (uint32_t)p->lat_e7);
    put32(&out[22], (uint32_t)p->lon_e7);
}

bool fl_bench_packet_decode(const uint8_t *data, size_t len, fl_bench_packet_t *p)
{
    if (len != FL_BENCH_PACKET_LEN || memcmp(data, MAGIC, sizeof(MAGIC)) != 0) {
        return false;
    }
    for (size_t i = FIELDS_END; i < FL_BENCH_PACKET_LEN; i++) {
        if (data[i] != 0) {
            return false;
        }
    }
    p->sender = data[4];
    p->kind = data[5];
    p->seq = get32(&data[6]);
    p->uptime_ms = get32(&data[10]);
    p->battery_mv = (uint16_t)(data[14] | (data[15] << 8));
    p->flags = data[16];
    p->sats = data[17];
    p->lat_e7 = (int32_t)get32(&data[18]);
    p->lon_e7 = (int32_t)get32(&data[22]);
    return true;
}
