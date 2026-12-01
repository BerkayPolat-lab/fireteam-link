#include <stdio.h>
#include <string.h>

#include "nmea_status.h"

int main(void) {
  // Fixed checksums exercise the same decoder used on the physical tracker.
  const struct { const char *description; const char *input; rmc_status_t expected; } cases[] = {
      {"active GPS fix", "$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A", RMC_ACTIVE},
      {"void multi-GNSS fix", "$GNRMC,,V,,,,,,,,,,N,V*37", RMC_VOID},
      {"corrupt checksum", "$GNRMC,,V,,,,,,,,,,N,V*36", RMC_IGNORE},
      {"truncated sentence", "$GNRMC,,V,,,", RMC_IGNORE},
      {"different sentence type", "$GNGGA,120000.00,,,,,0,00,99.9,,,,,,*42", RMC_IGNORE},
      {"malformed status field", "$GNRMC,,VA,,,,,,,,,,N,V*76", RMC_IGNORE},
      {"unknown status", "$GNRMC,,X,,,,,,,,,,N,V*39", RMC_IGNORE},
      {"empty input", "", RMC_IGNORE},
  };
  for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
    if (nmea_rmc_status(cases[i].input, strlen(cases[i].input)) != cases[i].expected) {
      fprintf(stderr, "Failed: %s\n", cases[i].description);
      return 1;
    }
  }
  printf("Passed %zu RMC status cases.\n", sizeof(cases) / sizeof(cases[0]));
  return 0;
}
