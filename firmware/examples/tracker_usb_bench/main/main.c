#include <stdio.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "driver/usb_serial_jtag.h"
#include "esp_check.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "gnss_bench.h"

// Heltec Wireless Tracker V2 onboard SX1262 (separate from the Pico expansion).
enum { RADIO_CS = 8, RADIO_CLK = 9, RADIO_MOSI = 10, RADIO_MISO = 11,
       RADIO_RESET = 12, RADIO_BUSY = 13 };

static esp_err_t read_standby_status(uint8_t *status) {
  const spi_bus_config_t bus = {
      .sclk_io_num = RADIO_CLK, .mosi_io_num = RADIO_MOSI, .miso_io_num = RADIO_MISO,
      .quadwp_io_num = -1, .quadhd_io_num = -1,
  };
  const spi_device_interface_config_t device = {
      .spics_io_num = RADIO_CS, .clock_speed_hz = 1000000, .queue_size = 1,
  };
  spi_device_handle_t radio;
  ESP_RETURN_ON_ERROR(spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_DISABLED), "bench", "SPI bus");
  ESP_RETURN_ON_ERROR(spi_bus_add_device(SPI2_HOST, &device, &radio), "bench", "SPI device");
  ESP_RETURN_ON_ERROR(gpio_set_direction(RADIO_BUSY, GPIO_MODE_INPUT), "bench", "BUSY");
  ESP_RETURN_ON_ERROR(gpio_set_direction(RADIO_RESET, GPIO_MODE_OUTPUT), "bench", "RESET");
  ESP_RETURN_ON_ERROR(gpio_set_level(RADIO_RESET, 0), "bench", "assert reset");
  vTaskDelay(pdMS_TO_TICKS(20));
  ESP_RETURN_ON_ERROR(gpio_set_level(RADIO_RESET, 1), "bench", "release reset");
  vTaskDelay(pdMS_TO_TICKS(20));
  const int64_t deadline_us = esp_timer_get_time() + 1000000;
  while (gpio_get_level(RADIO_BUSY)) {
    if (esp_timer_get_time() >= deadline_us) {
      return ESP_ERR_TIMEOUT;
    }
    vTaskDelay(1);
  }
  spi_transaction_t get_status = {
      .flags = SPI_TRANS_USE_TXDATA | SPI_TRANS_USE_RXDATA,
      .length = 16, .tx_data = {0xc0, 0x00},
  };
  ESP_RETURN_ON_ERROR(spi_device_polling_transmit(radio, &get_status), "bench", "GetStatus");
  *status = get_status.rx_data[1];
  return ((*status >> 4) & 7) == 2 ? ESP_OK : ESP_ERR_INVALID_RESPONSE;
}

void app_main(void) {
  usb_serial_jtag_driver_config_t usb = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
  ESP_ERROR_CHECK(usb_serial_jtag_driver_install(&usb));
  uint8_t status = 0;
  esp_err_t result = read_standby_status(&status);
  char reply[96];
  int length = snprintf(reply, sizeof(reply), "tracker-bench %s status=0x%02x\n",
                        esp_err_to_name(result), status);
  for (;;) {
    uint8_t request;
    if (usb_serial_jtag_read_bytes(&request, 1, portMAX_DELAY) != 1) continue;
    if (request == '?') {
      usb_serial_jtag_write_bytes(reply, length, pdMS_TO_TICKS(1000));
    } else if (request == 'G' || request == 'F') {
      char sample[320];
      gnss_bench_sample(sample, sizeof(sample), request == 'F');
      usb_serial_jtag_write_bytes(sample, strlen(sample), pdMS_TO_TICKS(1000));
    }
  }
}
