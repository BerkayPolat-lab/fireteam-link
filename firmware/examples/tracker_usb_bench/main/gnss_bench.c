#include "gnss_bench.h"

#include <stdbool.h>
#include <stdio.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_timer.h"
#include "nmea_status.h"

// GPIO33 receives the UC6580 TX line. Only the receiver side of UART1 is needed.
enum { GNSS_RX = 33, VEXT_ENABLE = 3, GNSS_UART = UART_NUM_1 };

void gnss_bench_sample(char *reply, size_t capacity, bool acquisition) {
  const uart_config_t config = {
      .baud_rate = 115200, .data_bits = UART_DATA_8_BITS, .parity = UART_PARITY_DISABLE,
      .stop_bits = UART_STOP_BITS_1, .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
      .source_clk = UART_SCLK_DEFAULT,
  };
  esp_err_t err = uart_driver_install(GNSS_UART, 2048, 0, 0, NULL, 0);
  if (err != ESP_OK) {
    snprintf(reply, capacity, "gnss-bench error=%s\n", esp_err_to_name(err));
    return;
  }
  err = uart_param_config(GNSS_UART, &config);
  if (err == ESP_OK) err = uart_set_pin(GNSS_UART, UART_PIN_NO_CHANGE, GNSS_RX,
                                         UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
  if (err == ESP_OK) err = gpio_set_direction(VEXT_ENABLE, GPIO_MODE_OUTPUT);
  if (err == ESP_OK) err = gpio_set_level(VEXT_ENABLE, 1);
  if (err != ESP_OK) {
    snprintf(reply, capacity, "gnss-bench error=%s\n", esp_err_to_name(err));
    uart_driver_delete(GNSS_UART);
    return;
  }

  const int64_t start = esp_timer_get_time();
  const int64_t deadline = start + (acquisition ? 60000000 : 12000000);
  char line[160];
  char last_active[sizeof(line) + 1] = "";
  int first_active_ms = -1, last_report_ms = -1;
  size_t used = 0;
  bool collecting = false;
  unsigned active = 0, void_count = 0, bytes = 0;
  while (esp_timer_get_time() < deadline) {
    char chunk[128];
    int count = uart_read_bytes(GNSS_UART, chunk, sizeof(chunk), pdMS_TO_TICKS(100));
    if (count < 0) {
      err = ESP_FAIL;
      break;
    }
    bytes += (unsigned)count;
    for (int i = 0; i < count; i++) {
      char c = chunk[i];
      if (c == '$') {
        collecting = true;
        used = 0;
      }
      if (!collecting) continue;
      if (c == '\r' || c == '\n') {
        rmc_status_t status = nmea_rmc_status(line, used);
        active += status == RMC_ACTIVE;
        void_count += status == RMC_VOID;
        if (acquisition && status != RMC_IGNORE) {
          last_report_ms = (int)((esp_timer_get_time() - start) / 1000);
          if (status == RMC_ACTIVE) {
            if (first_active_ms < 0) first_active_ms = last_report_ms;
            memcpy(last_active, line, used);
            last_active[used] = '\0';
          } else {
            last_active[0] = '\0';
          }
        }
        collecting = false;
      } else if (used < sizeof(line)) {
        line[used++] = c;
      } else {
        collecting = false;
      }
    }
  }
  uart_driver_delete(GNSS_UART);
  if (err != ESP_OK) {
    snprintf(reply, capacity, "gnss-bench error=%s\n", esp_err_to_name(err));
  } else if (acquisition) {
    snprintf(reply, capacity, "gnss-fix bytes=%u active=%u void=%u first_ms=%d last_ms=%d %s\n",
             bytes, active, void_count, first_active_ms, last_report_ms, last_active);
  } else {
    snprintf(reply, capacity, "gnss-bench bytes=%u active=%u void=%u\n",
             bytes, active, void_count);
  }
}
