// ------ ESP-IDF and LVGL includes ------
#include "driver/gpio.h"
#include "esp_attr.h" // IRAM_ATTR
#include "esp_err.h"
#include "esp_lcd_panel_io.h"
#include "esp_lcd_panel_ops.h"
#include "esp_log.h"
#include "esp_lvgl_port.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lvgl.h"
#include "pin_config.h"
#include <inttypes.h>
#include <math.h>
#include <stdbool.h>
#include <stdio.h>

// MPU6050
#include "mpu6050.h"
#include "unity.h"

// Board-specific pin and display configuration
#include "esp32s3_box_lcd_config.h"

static const char *TAG = "lab3_task3";

#define I2C_MASTER_NUM I2C_NUM_0  /*!< I2C port number for master dev */
#define I2C_MASTER_FREQ_HZ 400000 /*!< I2C master clock frequency */

// ------ Task configuration ------

#define BUTTON_PIN BUTTON_PIN0 // GPIO 40

// The button is wired between BUTTON_PIN and GND with the internal pull-up
// enabled, so the pin idles high and reads low while the button is held.
#define BUTTON_PRESSED_LEVEL 0

// How often the main loop looks at the flag the ISR sets.
#define POLL_MS 10

// A press is only acted on once the line has held low for this long, and the
// flag is only cleared once the line has held high for this long after the
// release, which filters out contact bounce on both edges.
#define DEBOUNCE_MS 20

// Montserrat 14 is the only face LVGL compiles in by default, so the larger
// one the readings use has to be requested in sdkconfig.defaults.
#if !LV_FONT_MONTSERRAT_20
#error "Enable CONFIG_LV_FONT_MONTSERRAT_20 (see sdkconfig.defaults)"
#endif
#define VALUE_FONT (&lv_font_montserrat_20)
#define STATUS_FONT (&lv_font_montserrat_14)

// Gap kept clear at the edges of the panel so no glyph is clipped by the bezel.
#define MARGIN_PX 20

// Distance between the midlines of neighbouring reading rows.
#define ROW_PITCH_PX 36

// "X_acc -4.0, X_gyro -500.0" is 26 bytes with the terminator, the widest a
// row can get at the configured +-4 g and +-500 °/s full scales.
#define TEXT_LEN 40

// "Reading #4294967295  •  acc in g, gyro in °/s" is 49 bytes with the
// three-byte bullet, the two-byte degree sign and the terminator.
#define STATUS_LEN 64

#define AXIS_COUNT 3

static mpu6050_handle_t mpu6050_dev = NULL;
static lv_disp_t *disp;

// One row per axis, plus a muted line at the bottom that says what the board
// is waiting for and which units the rows are in.
static lv_obj_t *axis_labels[AXIS_COUNT];
static lv_obj_t *status_label;

// Set by the button ISR, polled and cleared by the loop in app_main.
static volatile bool read_requested = false;

// Presses served since reset, so the serial log and the panel agree on how
// many readings have been taken.
static uint32_t press_count;

static void i2c_bus_init(void) {
  i2c_config_t conf;
  conf.mode = I2C_MODE_MASTER;
  conf.sda_io_num = (gpio_num_t)MPU6050_SDA_PIN;
  conf.sda_pullup_en = GPIO_PULLUP_ENABLE;
  conf.scl_io_num = (gpio_num_t)MPU6050_SCL_PIN;
  conf.scl_pullup_en = GPIO_PULLUP_ENABLE;
  conf.master.clk_speed = I2C_MASTER_FREQ_HZ;
  conf.clk_flags = I2C_SCLK_SRC_FLAG_FOR_NOMAL;

  esp_err_t ret = i2c_param_config(I2C_MASTER_NUM, &conf);
  TEST_ASSERT_EQUAL_MESSAGE(ESP_OK, ret, "I2C config returned error");

  ret = i2c_driver_install(I2C_MASTER_NUM, conf.mode, 0, 0, 0);
  TEST_ASSERT_EQUAL_MESSAGE(ESP_OK, ret, "I2C install returned error");
}

// MPU6050 sensor setup function
//
// A missing or miswired sensor is reported rather than treated as fatal, so
// the panel can say what is wrong and every press retries the I2C transfer.
static esp_err_t mpu6050_setup(void) {
  i2c_bus_init();
  mpu6050_dev = mpu6050_create(I2C_MASTER_NUM, MPU6050_I2C_ADDRESS);
  if (mpu6050_dev == NULL) {
    return ESP_ERR_NO_MEM;
  }

  esp_err_t ret = mpu6050_config(mpu6050_dev, ACCE_FS_4G, GYRO_FS_500DPS);
  if (ret == ESP_OK) {
    ret = mpu6050_wake_up(mpu6050_dev);
  }
  if (ret != ESP_OK) {
    ESP_LOGE(TAG, "MPU6050 not responding on SDA %d / SCL %d: %s",
             MPU6050_SDA_PIN, MPU6050_SCL_PIN, esp_err_to_name(ret));
    return ret;
  }

  ESP_LOGI(TAG, "MPU6050 sensor initialized");
  return ESP_OK;
}

// GUI setup function
static lv_disp_t *gui_setup(void) {
  ESP_LOGI(TAG, "Turn off LCD backlight");
  gpio_config_t bk_gpio_config = {.mode = GPIO_MODE_OUTPUT,
                                  .pin_bit_mask = 1ULL
                                                  << EXAMPLE_PIN_NUM_BK_LIGHT};
  ESP_ERROR_CHECK(gpio_config(&bk_gpio_config));

  ESP_LOGI(TAG, "Initialize SPI bus");
  spi_bus_config_t bus_config = {
      .sclk_io_num = EXAMPLE_PIN_NUM_SCLK,
      .mosi_io_num = EXAMPLE_PIN_NUM_MOSI,
      .miso_io_num = EXAMPLE_PIN_NUM_MISO,
      .quadwp_io_num = -1,
      .quadhd_io_num = -1,
      .max_transfer_sz = EXAMPLE_LCD_H_RES * 80 * sizeof(uint16_t),
  };
  ESP_ERROR_CHECK(spi_bus_initialize(LCD_HOST, &bus_config, SPI_DMA_CH_AUTO));

  ESP_LOGI(TAG, "Install panel IO");
  esp_lcd_panel_io_handle_t io_handle = NULL;
  esp_lcd_panel_io_spi_config_t io_config = {
      .dc_gpio_num = EXAMPLE_PIN_NUM_LCD_DC,
      .cs_gpio_num = EXAMPLE_PIN_NUM_LCD_CS,
      .pclk_hz = EXAMPLE_LCD_PIXEL_CLOCK_HZ,
      .lcd_cmd_bits = EXAMPLE_LCD_CMD_BITS,
      .lcd_param_bits = EXAMPLE_LCD_PARAM_BITS,
      .spi_mode = 0,
      .trans_queue_depth = 10,
  };
  ESP_ERROR_CHECK(esp_lcd_new_panel_io_spi((esp_lcd_spi_bus_handle_t)LCD_HOST,
                                           &io_config, &io_handle));

  ESP_LOGI(TAG, "Install ILI9341 panel driver");
  esp_lcd_panel_handle_t panel_handle = NULL;
  esp_lcd_panel_dev_config_t panel_config = {
      .reset_gpio_num = EXAMPLE_PIN_NUM_LCD_RST,
      .flags.reset_active_high = 1,
      .rgb_ele_order = LCD_RGB_ELEMENT_ORDER_BGR,
      .bits_per_pixel = 16,
  };
  ESP_ERROR_CHECK(
      esp_lcd_new_panel_ili9341(io_handle, &panel_config, &panel_handle));
  ESP_ERROR_CHECK(esp_lcd_panel_reset(panel_handle));
  ESP_ERROR_CHECK(esp_lcd_panel_init(panel_handle));
  ESP_ERROR_CHECK(esp_lcd_panel_disp_on_off(panel_handle, true));

  ESP_LOGI(TAG, "Turn on LCD backlight");
  gpio_set_level(EXAMPLE_PIN_NUM_BK_LIGHT, EXAMPLE_LCD_BK_LIGHT_ON_LEVEL);

  ESP_LOGI(TAG, "Initialize LVGL library");
  const lvgl_port_cfg_t lvgl_cfg = ESP_LVGL_PORT_INIT_CONFIG();
  lvgl_port_init(&lvgl_cfg);

  const lvgl_port_display_cfg_t disp_cfg = {
      .io_handle = io_handle,
      .panel_handle = panel_handle,
      .buffer_size = EXAMPLE_LCD_H_RES * EXAMPLE_LVGL_DRAW_BUF_LINES,
      .double_buffer = true,
      .hres = EXAMPLE_LCD_H_RES,
      .vres = EXAMPLE_LCD_V_RES,
      .monochrome = false,
      .flags = {.swap_bytes = true},
      .rotation = {
          .swap_xy = false,
          .mirror_x = true,
          .mirror_y = true,
      }};
  lv_disp_t *disp = lvgl_port_add_disp(&disp_cfg);
  return disp;
}

// Build the three reading rows and the status line under them.
//
// The rows are left-aligned to the same margin rather than centred, so the
// "X_acc", "Y_acc" and "Z_acc" labels line up and only the numbers move as the
// readings change.
static void display_setup(void) {
  static const char *const placeholders[AXIS_COUNT] = {
      "X_acc --, X_gyro --",
      "Y_acc --, Y_gyro --",
      "Z_acc --, Z_gyro --",
  };

  lvgl_port_lock(0);

  lv_obj_t *screen = lv_disp_get_scr_act(disp);
  lv_obj_clean(screen);
  lv_obj_set_style_bg_color(screen, lv_color_black(), 0);
  lv_obj_set_style_bg_opa(screen, LV_OPA_COVER, 0);

  for (int axis = 0; axis < AXIS_COUNT; axis++) {
    lv_obj_t *label = lv_label_create(screen);
    lv_obj_set_style_text_font(label, VALUE_FONT, 0);
    lv_obj_set_style_text_color(label, lv_color_white(), 0);
    lv_obj_align(label, LV_ALIGN_LEFT_MID, MARGIN_PX,
                 (axis - 1) * ROW_PITCH_PX);
    lv_label_set_text(label, placeholders[axis]);
    axis_labels[axis] = label;
  }

  status_label = lv_label_create(screen);
  lv_obj_set_style_text_font(status_label, STATUS_FONT, 0);
  lv_obj_set_style_text_color(status_label, lv_palette_main(LV_PALETTE_GREY),
                              0);
  lv_obj_align(status_label, LV_ALIGN_BOTTOM_MID, 0, -MARGIN_PX);
  lv_label_set_text(status_label, "Press the button to read the MPU-6050");

  lvgl_port_unlock();
}

// Values that round to zero at one decimal are shown as 0.0, so a sensor at
// rest does not flicker between "0.0" and "-0.0".
static float display_value(float value) {
  return fabsf(value) < 0.05f ? 0.0f : value;
}

// Put one finished reading on the panel, in the format the task asks for.
//
// LVGL's own snprintf is compiled without float support, so
// lv_label_set_text_fmt() cannot render %f. Formatting with the C library
// first and handing LVGL a finished string avoids that entirely.
static void show_reading(const mpu6050_acce_value_t *acce,
                         const mpu6050_gyro_value_t *gyro) {
  const char axis_names[AXIS_COUNT] = {'X', 'Y', 'Z'};
  const float acce_values[AXIS_COUNT] = {acce->acce_x, acce->acce_y,
                                         acce->acce_z};
  const float gyro_values[AXIS_COUNT] = {gyro->gyro_x, gyro->gyro_y,
                                         gyro->gyro_z};
  char text[TEXT_LEN];
  char status[STATUS_LEN];

  lvgl_port_lock(0);

  for (int axis = 0; axis < AXIS_COUNT; axis++) {
    snprintf(text, sizeof(text), "%c_acc %.1f, %c_gyro %.1f", axis_names[axis],
             display_value(acce_values[axis]), axis_names[axis],
             display_value(gyro_values[axis]));
    lv_label_set_text(axis_labels[axis], text);
  }

  snprintf(status, sizeof(status),
           "Reading #%" PRIu32 "  •  acc in g, gyro in °/s", press_count);
  lv_label_set_text(status_label, status);

  lvgl_port_unlock();
}

// Leave the last good reading on screen and say what went wrong underneath it,
// so a single failed transfer does not wipe the numbers the reader was looking
// at.
static void show_error(const char *reason) {
  char text[STATUS_LEN];

  lvgl_port_lock(0);
  snprintf(text, sizeof(text), "%s  •  press again", reason);
  lv_label_set_text(status_label, text);
  lvgl_port_unlock();
}

// One button press: read the accelerometer and gyroscope over I2C and draw
// both on the panel.
static void handle_button_press(void) {
  press_count++;

  mpu6050_acce_value_t acce;
  mpu6050_gyro_value_t gyro;

  esp_err_t ret = mpu6050_get_acce(mpu6050_dev, &acce);
  if (ret == ESP_OK) {
    ret = mpu6050_get_gyro(mpu6050_dev, &gyro);
  }
  if (ret != ESP_OK) {
    show_error("I2C read failed");
    ESP_LOGE(TAG, "Press #%" PRIu32 ": I2C read failed: %s", press_count,
             esp_err_to_name(ret));
    return;
  }

  show_reading(&acce, &gyro);

  ESP_LOGI(TAG,
           "Press #%" PRIu32 ": acc (g) x=%.2f y=%.2f z=%.2f, "
           "gyro (°/s) x=%.2f y=%.2f z=%.2f",
           press_count, acce.acce_x, acce.acce_y, acce.acce_z, gyro.gyro_x,
           gyro.gyro_y, gyro.gyro_z);
}

// ISR handler - only raises the flag, so it never blocks. The I2C transfer and
// the LVGL redraw both need to wait on other tasks, which is illegal in
// interrupt context. Kept in IRAM so it does not depend on the flash cache.
static void IRAM_ATTR button_isr_handler(void *arg) { read_requested = true; }

void app_main(void) {
  // Initialize GUI and get display handle
  disp = gui_setup();
  display_setup();

  // Initialize MPU6050 sensor
  if (mpu6050_setup() != ESP_OK) {
    show_error("MPU-6050 not found");
  }

  // Interrupt on the falling edge only, which is the press. The loop below
  // ignores the edges the release bounces produce.
  gpio_config_t button_config = {
      .pin_bit_mask = 1ULL << BUTTON_PIN,
      .mode = GPIO_MODE_INPUT,
      .pull_up_en = GPIO_PULLUP_ENABLE,
      .pull_down_en = GPIO_PULLDOWN_DISABLE,
      .intr_type = GPIO_INTR_NEGEDGE,
  };
  ESP_ERROR_CHECK(gpio_config(&button_config));

  ESP_ERROR_CHECK(gpio_install_isr_service(0));
  ESP_ERROR_CHECK(gpio_isr_handler_add(BUTTON_PIN, button_isr_handler, NULL));

  ESP_LOGI(TAG, "Ready: MPU-6050 on SDA %d / SCL %d, trigger button on GPIO %d",
           MPU6050_SDA_PIN, MPU6050_SCL_PIN, BUTTON_PIN);

  while (1) {
    if (read_requested) {
      // Let the contacts settle, then trust the level rather than the edge
      // that raised the flag, so a noise spike is not taken for a press.
      vTaskDelay(pdMS_TO_TICKS(DEBOUNCE_MS));
      if (gpio_get_level(BUTTON_PIN) == BUTTON_PRESSED_LEVEL) {
        handle_button_press();

        // One press is one reading, however long the button is held.
        while (gpio_get_level(BUTTON_PIN) == BUTTON_PRESSED_LEVEL) {
          vTaskDelay(pdMS_TO_TICKS(POLL_MS));
        }
        vTaskDelay(pdMS_TO_TICKS(DEBOUNCE_MS));
      }

      // Cleared only now, so the falling edges that the press and release
      // bounces raise in the meantime are absorbed rather than read as more
      // presses.
      read_requested = false;
    }
    vTaskDelay(pdMS_TO_TICKS(POLL_MS));
  }
}
