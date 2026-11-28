#include "provisioning.h"

#include <string.h>

#include "esp_log.h"
#include "nvs.h"
#include "nvs_flash.h"

static const char *TAG = "provisioning";

#define KEYS_PARTITION "fl_keys"
#define ID_NAMESPACE "fl_id"

const char *provisioning_load(fl_core_config_t *cfg)
{
    cfg->provisioned = false;
    esp_err_t err = nvs_flash_init_partition(KEYS_PARTITION);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "no fl_keys partition: %s", esp_err_to_name(err));
        return "no_partition";
    }
    nvs_handle_t h;
    if (nvs_open_from_partition(KEYS_PARTITION, ID_NAMESPACE, NVS_READONLY, &h) != ESP_OK) {
        return "no_identity";
    }
    const char *why = "ok";
    size_t key_len = sizeof(cfg->key);
    uint8_t relay = 1; /* decision 0040: on unless provisioning turns it off */
    if (nvs_get_u8(h, "net_id", &cfg->net_id) != ESP_OK ||
        nvs_get_u8(h, "dev_id", &cfg->dev_id) != ESP_OK ||
        nvs_get_u16(h, "key_ver", &cfg->key_ver) != ESP_OK ||
        nvs_get_blob(h, "aes_key", cfg->key, &key_len) != ESP_OK ||
        key_len != sizeof(cfg->key)) {
        why = "incomplete";
    } else if (cfg->dev_id < FL_PACKET_TRACKER_ID_MIN || cfg->dev_id > FL_PACKET_TRACKER_ID_MAX) {
        why = "bad_dev_id";
    } else if (cfg->key_ver == 0) {
        why = "bad_key_ver";
    } else {
        esp_err_t r = nvs_get_u8(h, "relay", &relay);
        if (r != ESP_OK && r != ESP_ERR_NVS_NOT_FOUND) {
            why = "incomplete";
        }
    }
    nvs_close(h);
    if (strcmp(why, "ok") != 0) {
        memset(cfg->key, 0, sizeof(cfg->key));
        return why;
    }
    cfg->relay_enabled = relay != 0;
    cfg->provisioned = true;
    return why;
}
