// Placeholder entry point so the tracker firmware builds in CI.
// Replace with the real implementation (see docs/plan.md).
#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "tracker";

void app_main(void) {
  ESP_LOGI(TAG, "Fireteam Link tracker placeholder");

  while (1) {
    vTaskDelay(pdMS_TO_TICKS(1000));
  }
}
