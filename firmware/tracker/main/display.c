/*
 * ST7735S display (decision 0021 pins, decision 0039 screens).
 *
 * The display task owns the panel: it draws each requested screen into one RGB565 frame in DMA
 * memory and sends it in a single transfer of 25,600 bytes (about 8 ms at 26 MHz). The app task
 * only overwrites a one-slot queue, so drawing never delays the radio or the state machines.
 * The panel is 80x160 and used in landscape; the address offsets and the memory access control
 * byte are Kconfig options because they differ between panel batches (bench check: display test).
 */
#include "display.h"

#include <stdio.h>
#include <string.h>

#include "board.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_heap_caps.h"
#include "esp_lcd_io_spi.h"
#include "esp_lcd_panel_io.h"
#include "esp_log.h"
#include "font5x7.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "pin_config.h"
#include "records.h"
#include "sdkconfig.h"

static const char *TAG = "display";

#define W 160
#define H 80
#define TFT_HOST SPI3_HOST
#define PIXEL_CLOCK_HZ (26 * 1000 * 1000)

/* RGB565 */
#define BLACK 0x0000u
#define WHITE 0xFFFFu
#define RED 0xF800u
#define GREEN 0x07E0u
#define BLUE 0x001Fu
#define AMBER 0xFC00u
#define GREY 0x8410u
#define YELLOW 0xFFE0u

typedef enum { REQ_SCREEN, REQ_TEST } req_kind_t;

typedef struct {
    req_kind_t kind;
    fl_screen_t screen;
} request_t;

static esp_lcd_panel_io_handle_t s_io;
static uint16_t *s_frame; /* byte-swapped RGB565: the panel takes the high byte first */
static SemaphoreHandle_t s_done;
static QueueHandle_t s_queue;

/* ---- Drawing into the frame ---- */

static inline uint16_t swap(uint16_t c)
{
    return (uint16_t)((c >> 8) | (c << 8));
}

static void fill_rect(int x, int y, int w, int h, uint16_t color)
{
    uint16_t c = swap(color);
    for (int j = y < 0 ? 0 : y; j < y + h && j < H; j++) {
        for (int i = x < 0 ? 0 : x; i < x + w && i < W; i++) {
            s_frame[j * W + i] = c;
        }
    }
}

/* One character cell is 6 by 8 pixels at scale 1. */
static void draw_char(int x, int y, char ch, int scale, uint16_t color)
{
    unsigned code = (unsigned char)ch;
    if (code < FONT5X7_FIRST || code >= FONT5X7_FIRST + FONT5X7_COUNT) {
        code = '?';
    }
    const uint8_t *g = FONT5X7[code - FONT5X7_FIRST];
    for (int col = 0; col < FONT5X7_WIDTH; col++) {
        for (int row = 0; row < FONT5X7_HEIGHT; row++) {
            if (g[col] & (1u << row)) {
                fill_rect(x + col * scale, y + row * scale, scale, scale, color);
            }
        }
    }
}

static int text_width(size_t chars, int scale)
{
    return chars == 0 ? 0 : (int)chars * 6 * scale - scale;
}

static void draw_text(int x, int y, const char *s, int scale, uint16_t color)
{
    for (; *s != '\0'; s++, x += 6 * scale) {
        draw_char(x, y, *s, scale, color);
    }
}

static void draw_centered(int y, const char *s, int scale, uint16_t color)
{
    draw_text((W - text_width(strlen(s), scale)) / 2, y, s, scale, color);
}

/* Word-wraps `text` at `cols` characters per line; returns the number of lines, or -1 if more
 * than `max_lines` would be needed. */
static int wrap(const char *text, size_t cols, char lines[][32], int max_lines)
{
    int n = 0;
    size_t len = strlen(text);
    size_t pos = 0;
    while (pos < len) {
        while (pos < len && text[pos] == ' ') {
            pos++;
        }
        if (pos >= len) {
            break;
        }
        if (n == max_lines) {
            return -1;
        }
        size_t take = len - pos <= cols ? len - pos : cols;
        if (pos + take < len && text[pos + take] != ' ') {
            /* Break at the last space in the line; a word longer than a line is split. */
            size_t space = take;
            while (space > 0 && text[pos + space] != ' ') {
                space--;
            }
            if (space > 0) {
                take = space;
            }
        }
        memcpy(lines[n], &text[pos], take);
        lines[n][take] = '\0';
        n++;
        pos += take;
    }
    return n;
}

static void status_line(const fl_screen_t *s, int y, uint16_t color)
{
    char left[16];
    char right[20];
    snprintf(left, sizeof(left), "T%02u", s->dev_id);
    if (s->battery_mv == 0) {
        snprintf(right, sizeof(right), "SAT %u BAT --", s->sats);
    } else {
        snprintf(right, sizeof(right), "SAT %u %u.%02uV", s->sats, s->battery_mv / 1000u,
                 (s->battery_mv % 1000u) / 10u);
    }
    draw_text(2, y, left, 1, color);
    draw_text(W - 2 - text_width(strlen(right), 1), y, right, 1, color);
}

static void render(const fl_screen_t *s)
{
    char buf[32];
    switch (s->kind) {
    case FL_SCREEN_IDLE: {
        fill_rect(0, 0, W, H, BLACK);
        snprintf(buf, sizeof(buf), "T%02u", s->dev_id);
        draw_centered(6, buf, 4, WHITE);
        bool fix = s->flags & (1u << FL_STATUS_FLAGS_FIX_VALID);
        snprintf(buf, sizeof(buf), "%s  %u SATS", fix ? "GPS FIX" : "NO FIX", s->sats);
        draw_centered(44, buf, 1, fix ? GREEN : AMBER);
        if (s->battery_mv == 0) {
            snprintf(buf, sizeof(buf), "BATTERY --");
        } else {
            snprintf(buf, sizeof(buf), "BATTERY %u.%02u V%s", s->battery_mv / 1000u,
                     (s->battery_mv % 1000u) / 10u,
                     (s->flags & (1u << FL_STATUS_FLAGS_LOW_BATTERY)) ? " LOW" : "");
        }
        draw_centered(56, buf, 1,
                      (s->flags & (1u << FL_STATUS_FLAGS_LOW_BATTERY)) ? RED : WHITE);
        snprintf(buf, sizeof(buf), "%s%s",
                 (s->flags & (1u << FL_STATUS_FLAGS_RELAY_ENABLED)) ? "RELAY " : "",
                 (s->flags & (1u << FL_STATUS_FLAGS_IMU_FAULT)) ? "IMU FAULT" : "");
        draw_centered(68, buf, 1, (s->flags & (1u << FL_STATUS_FLAGS_IMU_FAULT)) ? RED : GREY);
        break;
    }
    case FL_SCREEN_MESSAGE: {
        fill_rect(0, 0, W, H, BLACK);
        fill_rect(0, 0, W, 11, WHITE);
        draw_text(2, 2, "MESSAGE", 1, BLACK);
        snprintf(buf, sizeof(buf), "T%02u", s->dev_id);
        draw_text(W - 2 - text_width(strlen(buf), 1), 2, buf, 1, BLACK);
        char lines[8][32];
        /* Large text when it fits in four lines of 13, small text (8 lines of 26) otherwise. */
        int n = wrap(s->text, 13, lines, 4);
        if (n >= 0) {
            for (int i = 0; i < n; i++) {
                draw_text(2, 14 + i * 16, lines[i], 2, WHITE);
            }
        } else {
            n = wrap(s->text, 26, lines, 8);
            for (int i = 0; i < n && i < 8; i++) {
                draw_text(2, 14 + i * 8, lines[i], 1, WHITE);
            }
        }
        break;
    }
    case FL_SCREEN_ALARM: {
        fill_rect(0, 0, W, H, RED);
        if (s->sos_active && s->man_down_active) {
            draw_centered(8, "SOS", 2, WHITE);
            draw_centered(28, "MAN DOWN", 2, WHITE);
        } else {
            draw_centered(14, s->sos_active ? "SOS" : "MAN DOWN", s->sos_active ? 4 : 2, WHITE);
        }
        draw_centered(56, "ALARM SENT", 1, WHITE);
        draw_centered(68, "HOLD USER 3 S TO CLEAR", 1, WHITE);
        break;
    }
    case FL_SCREEN_COUNTDOWN: {
        fill_rect(0, 0, W, H, AMBER);
        draw_centered(4, "MAN DOWN?", 2, BLACK);
        snprintf(buf, sizeof(buf), "%u", s->seconds_left);
        draw_centered(24, buf, 5, BLACK);
        draw_centered(68, "PRESS USER TO CANCEL", 1, BLACK);
        break;
    }
    case FL_SCREEN_NOT_PROVISIONED:
        fill_rect(0, 0, W, H, BLACK);
        draw_centered(10, "NOT", 2, YELLOW);
        draw_centered(30, "PROVISIONED", 2, YELLOW);
        draw_centered(60, "NEVER TRANSMITS", 1, WHITE);
        break;
    case FL_SCREEN_STATE_ERROR:
        fill_rect(0, 0, W, H, BLACK);
        draw_centered(10, "STATE", 2, RED);
        draw_centered(30, "ERROR", 2, RED);
        draw_centered(60, "RE-PROVISION", 1, WHITE);
        break;
    }
    if (s->kind != FL_SCREEN_IDLE && s->kind != FL_SCREEN_MESSAGE && s->kind != FL_SCREEN_ALARM &&
        s->kind != FL_SCREEN_COUNTDOWN) {
        status_line(s, H - 9, GREY);
    }
}

static void render_test(void)
{
    static const uint16_t BARS[] = {RED, GREEN, BLUE, WHITE, YELLOW, AMBER, GREY, BLACK};
    for (int i = 0; i < 8; i++) {
        fill_rect(i * (W / 8), 0, W / 8, H, BARS[i]);
    }
    /* A one-pixel border: all four edges visible means the offsets are right. */
    fill_rect(0, 0, W, 1, WHITE);
    fill_rect(0, H - 1, W, 1, WHITE);
    fill_rect(0, 0, 1, H, WHITE);
    fill_rect(W - 1, 0, 1, H, WHITE);
    draw_centered(36, "R G B W", 1, BLACK);
}

/* ---- Panel ---- */

static bool on_done(esp_lcd_panel_io_handle_t io, esp_lcd_panel_io_event_data_t *data, void *ctx)
{
    (void)io;
    (void)data;
    (void)ctx;
    BaseType_t woken = pdFALSE;
    xSemaphoreGiveFromISR(s_done, &woken);
    return woken == pdTRUE;
}

static esp_err_t cmd(uint8_t c, const uint8_t *params, size_t len)
{
    return esp_lcd_panel_io_tx_param(s_io, c, params, len);
}

static esp_err_t push_frame(void)
{
    const uint8_t xs = CONFIG_FL_TFT_X_OFFSET, ys = CONFIG_FL_TFT_Y_OFFSET;
    const uint8_t caset[4] = {0, xs, 0, (uint8_t)(xs + W - 1)};
    const uint8_t raset[4] = {0, ys, 0, (uint8_t)(ys + H - 1)};
    esp_err_t err = cmd(0x2A, caset, sizeof(caset));
    if (err == ESP_OK) {
        err = cmd(0x2B, raset, sizeof(raset));
    }
    if (err == ESP_OK) {
        err = esp_lcd_panel_io_tx_color(s_io, 0x2C, s_frame, W * H * sizeof(uint16_t));
    }
    if (err == ESP_OK) {
        /* The frame must not change until the transfer is done. */
        xSemaphoreTake(s_done, pdMS_TO_TICKS(200));
    }
    return err;
}

static esp_err_t panel_init(void)
{
    gpio_set_level(FL_PIN_TFT_RST, 0);
    vTaskDelay(pdMS_TO_TICKS(10));
    gpio_set_level(FL_PIN_TFT_RST, 1);
    vTaskDelay(pdMS_TO_TICKS(120));
    esp_err_t err = cmd(0x01, NULL, 0); /* software reset */
    vTaskDelay(pdMS_TO_TICKS(150));
    if (err == ESP_OK) {
        err = cmd(0x11, NULL, 0); /* sleep out */
    }
    vTaskDelay(pdMS_TO_TICKS(120));
    const uint8_t colmod = 0x05; /* 16 bits per pixel */
    const uint8_t madctl = CONFIG_FL_TFT_MADCTL;
    if (err == ESP_OK) {
        err = cmd(0x3A, &colmod, 1);
    }
    if (err == ESP_OK) {
        err = cmd(0x36, &madctl, 1);
    }
    if (err == ESP_OK) {
#if CONFIG_FL_TFT_INVERT
        err = cmd(0x21, NULL, 0); /* inversion on */
#else
        err = cmd(0x20, NULL, 0); /* inversion off */
#endif
    }
    if (err == ESP_OK) {
        err = cmd(0x13, NULL, 0); /* normal display mode */
    }
    if (err == ESP_OK) {
        fill_rect(0, 0, W, H, BLACK);
        err = push_frame();
    }
    if (err == ESP_OK) {
        err = cmd(0x29, NULL, 0); /* display on */
    }
    return err;
}

static void display_task(void *arg)
{
    (void)arg;
    esp_err_t err = panel_init();
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "panel init failed: %s", esp_err_to_name(err));
        records_emit("\"t\":\"error\",\"what\":\"display\",\"err\":\"%s\"", esp_err_to_name(err));
    }
    request_t req;
    for (;;) {
        if (xQueueReceive(s_queue, &req, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        if (req.kind == REQ_TEST) {
            render_test();
            board_backlight(true);
        } else {
            render(&req.screen);
            board_backlight(req.screen.lit);
        }
        if (push_frame() != ESP_OK) {
            ESP_LOGW(TAG, "frame transfer failed");
        }
    }
}

esp_err_t display_start(void)
{
    const gpio_config_t rst = {.pin_bit_mask = 1ULL << FL_PIN_TFT_RST, .mode = GPIO_MODE_OUTPUT};
    esp_err_t err = gpio_config(&rst);
    if (err != ESP_OK) {
        return err;
    }
    const spi_bus_config_t bus = {
        .sclk_io_num = FL_PIN_TFT_SCLK,
        .mosi_io_num = FL_PIN_TFT_MOSI,
        .miso_io_num = -1,
        .quadwp_io_num = -1,
        .quadhd_io_num = -1,
        .max_transfer_sz = W * H * (int)sizeof(uint16_t),
    };
    err = spi_bus_initialize(TFT_HOST, &bus, SPI_DMA_CH_AUTO);
    if (err != ESP_OK) {
        return err;
    }
    const esp_lcd_panel_io_spi_config_t io = {
        .cs_gpio_num = FL_PIN_TFT_CS,
        .dc_gpio_num = FL_PIN_TFT_DC,
        .spi_mode = 0,
        .pclk_hz = PIXEL_CLOCK_HZ,
        .trans_queue_depth = 4,
        .on_color_trans_done = on_done,
        .lcd_cmd_bits = 8,
        .lcd_param_bits = 8,
    };
    err = esp_lcd_new_panel_io_spi((esp_lcd_spi_bus_handle_t)TFT_HOST, &io, &s_io);
    if (err != ESP_OK) {
        return err;
    }
    s_frame = heap_caps_malloc(W * H * sizeof(uint16_t), MALLOC_CAP_DMA);
    s_done = xSemaphoreCreateBinary();
    s_queue = xQueueCreate(1, sizeof(request_t));
    if (s_frame == NULL || s_done == NULL || s_queue == NULL ||
        xTaskCreate(display_task, "display", 4096, NULL, 2, NULL) != pdPASS) {
        return ESP_ERR_NO_MEM;
    }
    return ESP_OK;
}

void display_show(const fl_screen_t *screen)
{
    if (s_queue != NULL) {
        request_t req = {.kind = REQ_SCREEN, .screen = *screen};
        xQueueOverwrite(s_queue, &req);
    }
}

void display_test(void)
{
    if (s_queue != NULL) {
        request_t req = {.kind = REQ_TEST};
        xQueueOverwrite(s_queue, &req);
    }
}
