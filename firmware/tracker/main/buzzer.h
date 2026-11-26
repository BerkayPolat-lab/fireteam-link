/* Passive piezo buzzer on LEDC (decision 0027). Patterns are in firmware/common. */
#ifndef BUZZER_H
#define BUZZER_H

#include <stdint.h>

#include "esp_err.h"
#include "fl/buzzer_patterns.h"

esp_err_t buzzer_start(void);

/* Queues a pattern; a repeating pattern plays `repeats` times (at least once). Never blocks. */
void buzzer_play(fl_buzz_pattern_t pattern, uint8_t repeats);

#endif /* BUZZER_H */
