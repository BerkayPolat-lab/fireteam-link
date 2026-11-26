#include "nmea_status.h"

#include <string.h>

static int hex_digit(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

rmc_status_t nmea_rmc_status(const char *line, size_t length) {
  if (length < 13 || line[0] != '$' || memcmp(line + 3, "RMC,", 4) != 0 ||
      line[length - 3] != '*') {
    return RMC_IGNORE;
  }
  int high = hex_digit(line[length - 2]);
  int low = hex_digit(line[length - 1]);
  if (high < 0 || low < 0) return RMC_IGNORE;
  unsigned char checksum = 0;
  for (size_t i = 1; i < length - 3; i++) checksum ^= (unsigned char)line[i];
  if (checksum != (high << 4 | low)) return RMC_IGNORE;

  const char *end = line + length - 3;
  const char *comma = memchr(line + 7, ',', (size_t)(end - (line + 7)));
  if (!comma || end - comma < 3 || comma[2] != ',') return RMC_IGNORE;
  if (comma[1] == 'A') return RMC_ACTIVE;
  if (comma[1] == 'V') return RMC_VOID;
  return RMC_IGNORE;
}
