#pragma once

#include <stddef.h>

typedef enum { RMC_IGNORE, RMC_ACTIVE, RMC_VOID } rmc_status_t;

// Input is one complete NMEA sentence without the line ending.
rmc_status_t nmea_rmc_status(const char *line, size_t length);
