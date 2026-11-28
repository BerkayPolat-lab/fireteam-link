/*
 * Wireless Tracker V2 firmware (Phase 3, docs/phase3-tracker-firmware-plan.md).
 *
 * Starts the drivers, reads the identity from fl_keys, and hands over to the app task, which runs
 * the portable core in firmware/tracker/core (decision 0032). The bench build adds the console
 * (decision 0042); the field build has none.
 */
#include <stdio.h>

#include "app.h"
#include "battery.h"
#include "board.h"
#include "buzzer.h"
#include "console.h"
#include "display.h"
#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_random.h"
#include "evlog.h"
#include "fl_health.h"
#include "gnss.h"
#include "imu.h"
#include "nvs_flash.h"
#include "provisioning.h"
#include "records.h"
#include "sdkconfig.h"

static const char *TAG = "tracker";

#if CONFIG_FL_BENCH_CONSOLE
#define BENCH_BUILD 1
#else
#define BENCH_BUILD 0
#endif

static void check(esp_err_t err, const char *what)
{
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "%s failed: %s", what, esp_err_to_name(err));
        records_emit("\"t\":\"error\",\"what\":\"%s\",\"err\":\"%s\"", what, esp_err_to_name(err));
    }
}

void app_main(void)
{
    /* The default partition belongs to ESP-IDF components; the tracker's own state is in
     * fl_state (decision 0037), which is never erased to recover. */
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        err = nvs_flash_init();
    }
    records_init();
    check(err, "nvs");
    board_init();

    static fl_core_config_t cfg;
    const char *identity = provisioning_load(&cfg);
    const esp_app_desc_t *app = esp_app_get_description();
    cfg.boot_id = esp_random();
    cfg.fw_version = app->version;
    cfg.reset_reason = fl_health_reset_reason();
    records_emit("\"t\":\"boot\",\"board\":\"tracker\",\"fw\":\"%s\",\"idf\":\"%s\",\"reset\":\"%s\","
                 "\"sender\":%u,\"identity\":\"%s\",\"dev_id\":%u,\"key_ver\":%u,\"relay\":%d,"
                 "\"boot_id\":\"%08lx\",\"chip_power_dbm\":%d,\"bench\":%d",
                 app->version, app->idf_ver, cfg.reset_reason, board_sender_id(), identity,
                 cfg.dev_id, cfg.key_ver, cfg.relay_enabled, (unsigned long)cfg.boot_id,
                 CONFIG_FL_RADIO_CHIP_POWER_DBM, BENCH_BUILD);

    check(evlog_start(), "log");
    check(display_start(), "display");
    check(buzzer_start(), "buzzer");
    check(battery_init(), "battery");
    check(gnss_start(), "gnss");
    check(imu_start(), "imu");
    fl_health_watch(gnss_task_handle());
    fl_health_watch(imu_task_handle());
    check(app_start(&cfg), "app");
#if CONFIG_FL_BENCH_CONSOLE
    check(console_start(), "console");
#endif
}
