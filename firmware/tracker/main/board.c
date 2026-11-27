#include "board.h"

#include "driver/gpio.h"
#include "esp_mac.h"
#include "pin_config.h"
#include "sdkconfig.h"

static void output(int pin, int level)
{
    gpio_config_t io = {.pin_bit_mask = 1ULL << pin, .mode = GPIO_MODE_OUTPUT};
    gpio_config(&io);
    gpio_set_level(pin, level);
}

void board_init(void)
{
    output(FL_PIN_VEXT, 1);
    output(FL_PIN_TFT_BL, CONFIG_FL_TFT_BL_ACTIVE_HIGH ? 0 : 1);
}

void board_vext(bool on)
{
    gpio_set_level(FL_PIN_VEXT, on ? 1 : 0);
}

void board_backlight(bool on)
{
    gpio_set_level(FL_PIN_TFT_BL, (on == (CONFIG_FL_TFT_BL_ACTIVE_HIGH != 0)) ? 1 : 0);
}

uint8_t board_sender_id(void)
{
    uint8_t mac[6] = {0};
    esp_read_mac(mac, ESP_MAC_BASE);
    return mac[5];
}
