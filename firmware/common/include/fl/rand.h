/*
 * Mapping a 32-bit random word onto an integer range (spec section 1):
 * low + word * (high - low + 1) / 2^32, rounded down.
 */
#ifndef FL_RAND_H
#define FL_RAND_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

static inline uint32_t fl_rand_range(uint32_t word, uint32_t low, uint32_t high)
{
    uint64_t span = (uint64_t)high - low + 1u;
    return low + (uint32_t)(((uint64_t)word * span) >> 32);
}

#ifdef __cplusplus
}
#endif

#endif /* FL_RAND_H */
