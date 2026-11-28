/* Small helpers shared by the tracker modules. */
#ifndef UTIL_H
#define UTIL_H

#include "esp_err.h"

/* Returns from the calling function when an ESP-IDF call fails. */
#define RETURN_ON_ERROR(x)   \
    do {                               \
        esp_err_t err_ = (x);          \
        if (err_ != ESP_OK) {          \
            return err_;               \
        }                              \
    } while (0)

#endif /* UTIL_H */
