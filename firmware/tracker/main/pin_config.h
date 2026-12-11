/*
 * Pin assignments for the Heltec Wireless Tracker V2 (ESP32-S3FN8).
 *
 * Every value is justified, with its source, confidence, and how to verify it, in
 * docs/decisions/0021-pin-assignments.md, and the external parts are wired as in
 * docs/hardware/tracker-wiring.md. A test (commandpost/tests/firmware/test_pin_config.py) fails if
 * this file and those two documents disagree, so change all three together.
 *
 * Format: one `#define FL_PIN_<NAME> <gpio>` per line; the test parses these lines.
 */
#ifndef PIN_CONFIG_H
#define PIN_CONFIG_H

/* SX1262 radio on SPI (on board) */
#define FL_PIN_LORA_NSS 8
#define FL_PIN_LORA_SCK 9
#define FL_PIN_LORA_MOSI 10
#define FL_PIN_LORA_MISO 11
#define FL_PIN_LORA_RST 12
#define FL_PIN_LORA_BUSY 13
#define FL_PIN_LORA_DIO1 14
/* TCXO supply on DIO3, in millivolts */
#define FL_LORA_TCXO_MV 1800

/* KCT8103L RF front end (on board); its CPS input is driven by SX1262 DIO2 */
#define FL_PIN_FEM_POWER 7 /* VFEM_Ctrl, high = front end powered */
#define FL_PIN_FEM_CSD 4   /* high = front end enabled */
#define FL_PIN_FEM_CTX 5   /* high = transmit path, low = receive LNA */

/* UC6580 GNSS on UART1 (on board), powered from Vext */
#define FL_PIN_GNSS_RX 33  /* ESP32-S3 receives: GNSS TX */
#define FL_PIN_GNSS_TX 34  /* ESP32-S3 sends: GNSS RX */
#define FL_PIN_GNSS_RST 35 /* low = reset */
#define FL_PIN_GNSS_PPS 36
#define FL_GNSS_BAUD 115200

/* Switched 3.3 V rail for the GNSS, its LNA, and the display; high = on */
#define FL_PIN_VEXT 3

/* Battery sense (on board): divider into ADC1 channel 0, switched on by ADC_CTRL */
#define FL_PIN_BAT_ADC 1
#define FL_PIN_BAT_ADC_CTRL 2 /* pulled up = divider connected; pulled, never driven */

/* ST7735S 160x80 display on SPI3 (on board), powered from Vext */
#define FL_PIN_TFT_CS 38
#define FL_PIN_TFT_RST 39   /* low = reset */
#define FL_PIN_TFT_DC 40    /* low = command, high = data */
#define FL_PIN_TFT_SCLK 41
#define FL_PIN_TFT_MOSI 42  /* SDA on the panel */
#define FL_PIN_TFT_BL 21    /* backlight, level set by CONFIG_FL_TFT_BL_ACTIVE_HIGH */

/* Onboard user button (cancel / acknowledge); a strapping pin, see the wiring document */
#define FL_PIN_USER_BUTTON 0

/* External parts on the header pins (docs/hardware/tracker-wiring.md) */
#define FL_PIN_IMU_SDA 15
#define FL_PIN_IMU_SCL 16
#define FL_PIN_SOS_BUTTON 17
#define FL_PIN_BUZZER 6
#define FL_BUZZER_ALT_GPIO 47

/* MPU-6050 with AD0 tied low */
#define FL_IMU_I2C_ADDR 0x68
#define FL_IMU_I2C_HZ 400000

#endif /* PIN_CONFIG_H */
