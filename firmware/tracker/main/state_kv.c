#include "state_kv.h"

#include "esp_log.h"
#include "nvs.h"
#include "nvs_flash.h"

static const char *TAG = "state";

#define STATE_PARTITION "fl_state"
#define STATE_NAMESPACE "fl_state"

static nvs_handle_t s_handle;
static bool s_open;

static fl_kv_result_t kv_get(void *ctx, const char *key, void *out, size_t len)
{
    (void)ctx;
    if (!s_open) {
        return FL_KV_ERROR;
    }
    size_t n = len;
    esp_err_t err = nvs_get_blob(s_handle, key, out, &n);
    if (err == ESP_ERR_NVS_NOT_FOUND) {
        return FL_KV_NOT_FOUND;
    }
    return err == ESP_OK && n == len ? FL_KV_OK : FL_KV_ERROR;
}

static bool kv_set(void *ctx, const char *key, const void *data, size_t len)
{
    (void)ctx;
    return s_open && nvs_set_blob(s_handle, key, data, len) == ESP_OK;
}

static bool kv_commit(void *ctx)
{
    (void)ctx;
    return s_open && nvs_commit(s_handle) == ESP_OK;
}

esp_err_t state_kv_open(fl_kv_port_t *port)
{
    port->ctx = NULL;
    port->get = kv_get;
    port->set = kv_set;
    port->commit = kv_commit;
    esp_err_t err = nvs_flash_init_partition(STATE_PARTITION);
    if (err == ESP_OK) {
        err = nvs_open_from_partition(STATE_PARTITION, STATE_NAMESPACE, NVS_READWRITE, &s_handle);
    }
    s_open = err == ESP_OK;
    if (!s_open) {
        ESP_LOGE(TAG, "fl_state unavailable: %s", esp_err_to_name(err));
    }
    return err;
}
