/*
 * Pin assignments for the Heltec WiFi LoRa 32 V4 (ESP32-S3R2), the gateway.
 *
 * Every value is justified, with its source, confidence, and how to verify it, in
 * docs/decisions/0021-pin-assignments.md. A test (commandpost/tests/firmware/test_pin_config.py)
 * fails if this file and the decision record disagree, so change both together.
 * The front end differs by board revision; Kconfig option FL_GATEWAY_REVISION picks it.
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

/* RF front end (on board): GC1109 on V4.2, KCT8103L on V4.3 */
#define FL_PIN_FEM_POWER 7      /* front-end supply switch, high = on (both revisions) */
#define FL_PIN_FEM_ENABLE 2     /* GC1109 EN or KCT8103L CSD, high = on (both revisions) */
#define FL_PIN_FEM_CPS_V4_2 46  /* GC1109 CPS, held high for full PA gain; CTX is on DIO2 */
#define FL_PIN_FEM_CTX_V4_3 5   /* KCT8103L CTX, high = transmit; CPS is on DIO2 */

/* Vext: OLED and antenna-path supply, low = on */
#define FL_PIN_VEXT 36

/* Onboard user button (not used by the gateway; listed so it is never reassigned) */
#define FL_PIN_USER_BUTTON 0

#endif /* PIN_CONFIG_H */
