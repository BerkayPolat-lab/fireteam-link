#include "gnss_bench.h"

#include <stdbool.h>
#include <stdio.h>

#include "driver/gpio.h"
#include "driver/uart.h"
#include "esp_timer.h"
#include "nmea_status.h"

// GPIO33 receives the UC6580 TX line. Only the receiver side of UART1 is needed.
enum { GNSS_RX = 33, VEXT_ENABLE = 3, GNSS_UART = UART_NUM_1 };

void gnss_bench_sample(char *reply, size_t capacity) {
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

  const int64_t deadline = esp_timer_get_time() + 12000000;
  char line[160];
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
  } else {
    snprintf(reply, capacity, "gnss-bench bytes=%u active=%u void=%u\n",
             bytes, active, void_count);
  }
}
