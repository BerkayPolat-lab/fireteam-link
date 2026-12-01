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
#include "pin_config.h"

static bool usb_read_exact(uint8_t *buffer, size_t length) {
  const int64_t deadline = esp_timer_get_time() + 1000000;
  size_t offset = 0;
  while (offset < length && esp_timer_get_time() < deadline) {
    int count = usb_serial_jtag_read_bytes(buffer + offset, length - offset, pdMS_TO_TICKS(20));
    if (count > 0) offset += (size_t)count;
  }
  return offset == length;
}

static void echo_usb_payload(void) {
  uint8_t header[2];
  uint8_t payload[256];
  if (!usb_read_exact(header, sizeof(header))) return;
  size_t length = (size_t)header[0] | ((size_t)header[1] << 8);
  if (length > sizeof(payload)) return;
  if (!usb_read_exact(payload, length)) return;
  usb_serial_jtag_write_bytes(header, sizeof(header), pdMS_TO_TICKS(1000));
  if (length > 0) {
    usb_serial_jtag_write_bytes(payload, length, pdMS_TO_TICKS(1000));
  }
}

static esp_err_t read_standby_status(uint8_t *status) {
  const spi_bus_config_t bus = {
      .sclk_io_num = FL_PIN_LORA_SCK, .mosi_io_num = FL_PIN_LORA_MOSI, .miso_io_num = FL_PIN_LORA_MISO,
      .quadwp_io_num = -1, .quadhd_io_num = -1,
  };
  const spi_device_interface_config_t device = {
      .spics_io_num = FL_PIN_LORA_NSS, .clock_speed_hz = 1000000, .queue_size = 1,
  };
  spi_device_handle_t radio;
  ESP_RETURN_ON_ERROR(spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_DISABLED), "bench", "SPI bus");
  ESP_RETURN_ON_ERROR(spi_bus_add_device(SPI2_HOST, &device, &radio), "bench", "SPI device");
  ESP_RETURN_ON_ERROR(gpio_set_direction(FL_PIN_LORA_BUSY, GPIO_MODE_INPUT), "bench", "BUSY");
  ESP_RETURN_ON_ERROR(gpio_set_direction(FL_PIN_LORA_RST, GPIO_MODE_OUTPUT), "bench", "RESET");
  ESP_RETURN_ON_ERROR(gpio_set_level(FL_PIN_LORA_RST, 0), "bench", "assert reset");
  vTaskDelay(pdMS_TO_TICKS(20));
  ESP_RETURN_ON_ERROR(gpio_set_level(FL_PIN_LORA_RST, 1), "bench", "release reset");
  vTaskDelay(pdMS_TO_TICKS(20));
  const int64_t deadline_us = esp_timer_get_time() + 1000000;
  while (gpio_get_level(FL_PIN_LORA_BUSY)) {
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
    } else if (request == 'E') {
      echo_usb_payload();
    } else if (request == 'G' || request == 'F') {
      char sample[320];
      gnss_bench_sample(sample, sizeof(sample), request == 'F');
      usb_serial_jtag_write_bytes(sample, strlen(sample), pdMS_TO_TICKS(1000));
    }
  }
}
