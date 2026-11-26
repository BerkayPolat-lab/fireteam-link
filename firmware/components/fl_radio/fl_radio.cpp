// SX1262 at FL1 through RadioLib's ESP-IDF HAL (decision 0028).
#include "fl_radio.h"

#include <RadioLib.h>

#include "driver/gpio.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "fl/constants.h"
#include "fl/rand.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "hal/ESP-IDF/EspHal.h"

static const char *TAG = "fl_radio";

static EspHal *s_hal;
static Module *s_mod; // kept because SX126x::getMod() is protected
static SX1262 *s_radio;
static fl_radio_config_t s_cfg;
static SemaphoreHandle_t s_dio1;
static volatile bool s_rx_armed;
static fl_radio_stats_t s_stats;
static fl_radio_dump_t s_dump;

// Runs in interrupt context: only wakes the radio task, and only while listening, because
// transmission and channel activity detection also raise DIO1.
static void IRAM_ATTR on_dio1(void)
{
    if (!s_rx_armed) {
        return;
    }
    BaseType_t woken = pdFALSE;
    xSemaphoreGiveFromISR(s_dio1, &woken);
    if (woken) {
        portYIELD_FROM_ISR();
    }
}

static void output(int pin, int level)
{
    if (pin < 0) {
        return;
    }
    gpio_config_t io = {};
    io.pin_bit_mask = 1ULL << pin;
    io.mode = GPIO_MODE_OUTPUT;
    gpio_config(&io);
    gpio_set_level(static_cast<gpio_num_t>(pin), level);
}

static void listen(void)
{
    xSemaphoreTake(s_dio1, 0);
    int16_t state = s_radio->startReceive();
    if (state != RADIOLIB_ERR_NONE) {
        s_stats.radio_errors++;
        ESP_LOGE(TAG, "startReceive failed: %d", state);
    }
    s_rx_armed = true;
}

extern "C" esp_err_t fl_radio_init(const fl_radio_config_t *config)
{
    s_cfg = *config;
    s_dio1 = xSemaphoreCreateBinary();
    if (s_dio1 == nullptr) {
        return ESP_ERR_NO_MEM;
    }

    // Front end on before the radio starts; the KCT8103L CTX line and the GC1109 CPS line are
    // set below, the antenna path itself is switched by DIO2.
    output(s_cfg.fem_power, 1);
    output(s_cfg.fem_enable, 1);
    if (s_cfg.fem == FL_FEM_GC1109) {
        output(s_cfg.fem_tx, 1); // CPS high: full PA gain; RadioLib must not drive it
    }
    vTaskDelay(pdMS_TO_TICKS(2));

    s_hal = new EspHal(s_cfg.sck, s_cfg.miso, s_cfg.mosi);
    s_mod = new Module(s_hal, s_cfg.nss, s_cfg.dio1, s_cfg.rst, s_cfg.busy);
    s_radio = new SX1262(s_mod);
    s_radio->tcxoVoltage = static_cast<float>(s_cfg.tcxo_mv) / 1000.0f;

    ConfigLoRa_t lora;
    lora.frequency = static_cast<float>(FL_RADIO_FREQUENCY_HZ) / 1e6f;
    lora.bandwidth = static_cast<float>(FL_RADIO_BANDWIDTH_HZ) / 1e3f;
    lora.spreadingFactor = FL_RADIO_SPREADING_FACTOR;
    lora.codingRate = FL_RADIO_CODING_RATE_DENOMINATOR;
    lora.syncWord = FL_RADIO_SYNC_WORD;
    lora.power = s_cfg.chip_power_dbm;
    lora.preambleLength = FL_RADIO_PREAMBLE_SYMBOLS;

    int16_t state = s_radio->begin(lora);
    if (state == RADIOLIB_ERR_NONE) {
        state = s_radio->setDio2AsRfSwitch(true);
    }
    if (state == RADIOLIB_ERR_NONE) {
        state = s_radio->setCRC(FL_RADIO_PHY_CRC ? 2 : 0);
    }
    if (state == RADIOLIB_ERR_NONE) {
        state = s_radio->forceLDRO(FL_RADIO_LOW_DATA_RATE_OPTIMIZE != 0);
    }
    if (state == RADIOLIB_ERR_NONE && FL_RADIO_EXPLICIT_HEADER) {
        state = s_radio->explicitHeader();
    }
    if (state != RADIOLIB_ERR_NONE) {
        ESP_LOGE(TAG, "SX1262 setup failed: %d", state);
        return ESP_FAIL;
    }
    if (s_cfg.fem == FL_FEM_KCT8103L) {
        // CTX follows the transmitter: high while sending, low (receive LNA) otherwise.
        s_mod->setRfSwitchPins(RADIOLIB_NC, static_cast<uint32_t>(s_cfg.fem_tx));
    }
    s_radio->setDio1Action(on_dio1);

    s_dump.frequency_hz = FL_RADIO_FREQUENCY_HZ;
    s_dump.bandwidth_hz = FL_RADIO_BANDWIDTH_HZ;
    s_dump.spreading_factor = FL_RADIO_SPREADING_FACTOR;
    s_dump.coding_rate_denominator = FL_RADIO_CODING_RATE_DENOMINATOR;
    s_dump.preamble_symbols = FL_RADIO_PREAMBLE_SYMBOLS;
    s_dump.sync_word = FL_RADIO_SYNC_WORD;
    s_dump.explicit_header = FL_RADIO_EXPLICIT_HEADER;
    s_dump.phy_crc = FL_RADIO_PHY_CRC;
    s_dump.low_data_rate_optimize = FL_RADIO_LOW_DATA_RATE_OPTIMIZE;
    s_dump.chip_power_dbm = s_cfg.chip_power_dbm;
    s_dump.tcxo_mv = s_cfg.tcxo_mv;
    s_dump.fem = static_cast<uint8_t>(s_cfg.fem);

    ESP_LOGI(TAG, "SX1262 at FL1, chip power %d dBm, front end %s", s_cfg.chip_power_dbm,
             s_cfg.fem == FL_FEM_GC1109 ? "GC1109" : "KCT8103L");
    listen();
    return ESP_OK;
}

static bool channel_busy(void)
{
    for (uint32_t attempt = 0; attempt <= FL_FRAMING_CAD_RETRIES; attempt++) {
        if (attempt > 0) {
            vTaskDelay(pdMS_TO_TICKS(
                fl_rand_range(esp_random(), FL_FRAMING_CAD_WAIT_MIN_MS, FL_FRAMING_CAD_WAIT_MAX_MS)));
        }
        int16_t state = s_radio->scanChannel();
        if (state == RADIOLIB_CHANNEL_FREE) {
            return false;
        }
        if (state != RADIOLIB_LORA_DETECTED) {
            s_stats.radio_errors++;
            ESP_LOGW(TAG, "channel scan failed: %d", state);
        }
    }
    return true;
}

extern "C" fl_radio_tx_status_t fl_radio_send(const uint8_t *data, size_t len,
                                              uint16_t *airtime_ms)
{
    if (airtime_ms != nullptr) {
        *airtime_ms = 0;
    }
    if (len == 0 || len > FL_RADIO_MAX_PACKET) {
        return FL_RADIO_TX_TOO_LONG;
    }
    s_rx_armed = false;
    if (channel_busy()) {
        s_stats.cad_busy++;
        listen();
        return FL_RADIO_TX_CHANNEL_BUSY;
    }
    int64_t start = esp_timer_get_time();
    int16_t state = s_radio->transmit(data, len);
    int64_t took_us = esp_timer_get_time() - start;
    uint32_t expected_us = static_cast<uint32_t>(s_radio->getTimeOnAir(len));
    listen();
    if (state != RADIOLIB_ERR_NONE) {
        s_stats.tx_failed++;
        ESP_LOGW(TAG, "transmit failed: %d", state);
        return FL_RADIO_TX_ERROR;
    }
    s_stats.tx_ok++;
    s_dump.last_tx_len = static_cast<uint16_t>(len);
    s_dump.expected_airtime_ms = static_cast<uint16_t>((expected_us + 500) / 1000);
    s_dump.measured_airtime_ms = static_cast<uint16_t>((took_us + 500) / 1000);
    if (airtime_ms != nullptr) {
        *airtime_ms = s_dump.expected_airtime_ms;
    }
    return FL_RADIO_TX_OK;
}

extern "C" bool fl_radio_receive(fl_radio_rx_t *out, uint32_t timeout_ms)
{
    if (xSemaphoreTake(s_dio1, pdMS_TO_TICKS(timeout_ms)) != pdTRUE) {
        return false;
    }
    size_t len = s_radio->getPacketLength();
    if (len > sizeof(out->data)) {
        len = sizeof(out->data);
    }
    int16_t state = s_radio->readData(out->data, len);
    out->len = len;
    out->crc_error = state == RADIOLIB_ERR_CRC_MISMATCH;
    float rssi = s_radio->getRSSI();
    float snr = s_radio->getSNR();
    out->rssi_dbm_x10 = static_cast<int16_t>(rssi * 10.0f + (rssi < 0 ? -0.5f : 0.5f));
    out->snr_db_x4 = static_cast<int8_t>(snr * 4.0f + (snr < 0 ? -0.5f : 0.5f));
    out->freq_err_hz = static_cast<int32_t>(s_radio->getFrequencyError());
    listen();
    if (out->crc_error) {
        s_stats.rx_crc_errors++;
        return true;
    }
    if (state != RADIOLIB_ERR_NONE) {
        s_stats.radio_errors++;
        ESP_LOGW(TAG, "readData failed: %d", state);
        return false;
    }
    s_stats.rx_ok++;
    return true;
}

extern "C" uint16_t fl_radio_last_measured_ms(void)
{
    return s_dump.measured_airtime_ms;
}

extern "C" void fl_radio_stats(fl_radio_stats_t *out)
{
    *out = s_stats;
}

extern "C" void fl_radio_dump(fl_radio_dump_t *out)
{
    s_rx_armed = false;
    s_mod->SPIreadRegisterBurst(0x0740, 2, s_dump.sync_word_regs);
    listen();
    *out = s_dump;
}
