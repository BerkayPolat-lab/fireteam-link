/*
 * Crypto vector service (P3-R01, decision 0035).
 *
 * The bench script sends the vectors of protocol/test-vectors/ over the USB console and compares
 * the answers byte for byte; this image only runs firmware/common's code on the board, so the
 * vectors live in one place. Every answer is one "@{...}" record, like the tracker's console.
 *
 *   info                                          the configured AES path
 *   nonce <direction> <net_id> <src> <dst> <counter>
 *   seal <key> <nonce> <aad> <plaintext>          ciphertext followed by the tag (hex)
 *   open <expected_net_id or -1> <key> <packet>   header check and authenticated decrypt
 *   tag <direction> <key> <packet>                the tag alone, with the nonce from the header
 *                                                 bytes as they are (relay-metadata vectors)
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "esp_console.h"
#include "fl/aead.h"
#include "fl/packet.h"
#include "sdkconfig.h"

#define MAX_BYTES 128

#if CONFIG_MBEDTLS_HARDWARE_AES
#define HW_AES 1
#else
#define HW_AES 0
#endif
#if CONFIG_MBEDTLS_HARDWARE_GCM
#define HW_GCM 1
#else
#define HW_GCM 0
#endif

static int error(const char *what)
{
    printf("@{\"t\":\"error\",\"err\":\"%s\"}\n", what);
    return 1;
}

/* Hex to bytes; returns the length or -1. */
static int unhex(const char *s, uint8_t *out, size_t cap)
{
    size_t n = strlen(s);
    if (n % 2 != 0 || n / 2 > cap) {
        return -1;
    }
    for (size_t i = 0; i < n / 2; i++) {
        char pair[3] = {s[2 * i], s[2 * i + 1], '\0'};
        char *end = NULL;
        long v = strtol(pair, &end, 16);
        if (*end != '\0') {
            return -1;
        }
        out[i] = (uint8_t)v;
    }
    return (int)(n / 2);
}

static void hex(const uint8_t *data, size_t len, char *out)
{
    static const char DIGITS[] = "0123456789abcdef";
    for (size_t i = 0; i < len; i++) {
        out[2 * i] = DIGITS[data[i] >> 4];
        out[2 * i + 1] = DIGITS[data[i] & 0x0F];
    }
    out[2 * len] = '\0';
}

static int cmd_info(int argc, char **argv)
{
    (void)argc;
    (void)argv;
    printf("@{\"t\":\"crypto_info\",\"hw_aes\":%d,\"hw_gcm\":%d}\n", HW_AES, HW_GCM);
    return 0;
}

static int cmd_nonce(int argc, char **argv)
{
    if (argc != 6) {
        return error("usage: nonce <direction> <net_id> <src> <dst> <counter>");
    }
    uint8_t nonce[FL_PACKET_NONCE_LEN];
    fl_nonce_build((uint8_t)atoi(argv[1]), (uint8_t)atoi(argv[2]), (uint8_t)atoi(argv[3]),
                   (uint8_t)atoi(argv[4]), (uint32_t)strtoul(argv[5], NULL, 10), nonce);
    char text[2 * FL_PACKET_NONCE_LEN + 1];
    hex(nonce, sizeof(nonce), text);
    printf("@{\"t\":\"nonce\",\"nonce\":\"%s\"}\n", text);
    return 0;
}

static int cmd_seal(int argc, char **argv)
{
    static uint8_t key[FL_PACKET_KEY_LEN], nonce[FL_PACKET_NONCE_LEN], aad[MAX_BYTES];
    static uint8_t plain[MAX_BYTES], out[MAX_BYTES + FL_PACKET_TAG_LEN];
    static char text[2 * (MAX_BYTES + FL_PACKET_TAG_LEN) + 1];
    if (argc != 5) {
        return error("usage: seal <key> <nonce> <aad> <plaintext>");
    }
    int aad_len = unhex(argv[3], aad, sizeof(aad));
    int len = unhex(argv[4], plain, sizeof(plain));
    if (unhex(argv[1], key, sizeof(key)) != (int)sizeof(key) ||
        unhex(argv[2], nonce, sizeof(nonce)) != (int)sizeof(nonce) || aad_len < 0 || len < 0) {
        return error("bad hex");
    }
    if (!fl_aead_seal(key, nonce, aad, (size_t)aad_len, plain, (size_t)len, out, &out[len])) {
        return error("seal failed");
    }
    hex(out, (size_t)len + FL_PACKET_TAG_LEN, text);
    printf("@{\"t\":\"seal\",\"out\":\"%s\"}\n", text);
    return 0;
}

static int cmd_open(int argc, char **argv)
{
    static uint8_t key[FL_PACKET_KEY_LEN], packet[MAX_BYTES], plain[MAX_BYTES];
    static char text[2 * MAX_BYTES + 1];
    if (argc != 4) {
        return error("usage: open <expected_net_id or -1> <key> <packet>");
    }
    int len = unhex(argv[3], packet, sizeof(packet));
    if (unhex(argv[2], key, sizeof(key)) != (int)sizeof(key) || len < 0) {
        return error("bad hex");
    }
    fl_header_t h;
    size_t plain_len = 0;
    fl_rx_result_t r = fl_header_parse(packet, (size_t)len, atoi(argv[1]), &h);
    if (r == FL_RX_OK) {
        r = fl_packet_open(key, packet, (size_t)len, &h, plain, &plain_len);
    }
    hex(plain, r == FL_RX_OK ? plain_len : 0, text);
    printf("@{\"t\":\"open\",\"result\":\"%s\",\"plaintext\":\"%s\"}\n", fl_rx_result_name(r), text);
    return 0;
}

static int cmd_tag(int argc, char **argv)
{
    static uint8_t key[FL_PACKET_KEY_LEN], packet[MAX_BYTES], plain[MAX_BYTES];
    if (argc != 4) {
        return error("usage: tag <direction> <key> <packet>");
    }
    int len = unhex(argv[3], packet, sizeof(packet));
    if (unhex(argv[2], key, sizeof(key)) != (int)sizeof(key) ||
        len < (int)(FL_PACKET_HEADER_LEN + FL_PACKET_TAG_LEN)) {
        return error("bad hex");
    }
    uint32_t counter = (uint32_t)packet[4] | ((uint32_t)packet[5] << 8) |
                       ((uint32_t)packet[6] << 16) | ((uint32_t)packet[7] << 24);
    uint8_t nonce[FL_PACKET_NONCE_LEN];
    fl_nonce_build((uint8_t)atoi(argv[1]), packet[1], packet[2], packet[3], counter, nonce);
    size_t body = (size_t)len - FL_PACKET_HEADER_LEN - FL_PACKET_TAG_LEN;
    bool ok = fl_aead_open(key, nonce, packet, FL_PACKET_AAD_LEN, &packet[FL_PACKET_HEADER_LEN],
                           body, &packet[FL_PACKET_HEADER_LEN + body], plain);
    printf("@{\"t\":\"tag\",\"result\":\"%s\"}\n", ok ? "ok" : "auth_failed");
    return 0;
}

void app_main(void)
{
    const esp_console_cmd_t cmds[] = {
        {.command = "info", .help = "the configured AES path", .func = cmd_info},
        {.command = "nonce", .help = "nonce <direction> <net_id> <src> <dst> <counter>",
         .func = cmd_nonce},
        {.command = "seal", .help = "seal <key> <nonce> <aad> <plaintext>", .func = cmd_seal},
        {.command = "open", .help = "open <expected_net_id or -1> <key> <packet>", .func = cmd_open},
        {.command = "tag", .help = "tag <direction> <key> <packet>", .func = cmd_tag},
    };
    esp_console_repl_t *repl = NULL;
    esp_console_repl_config_t config = ESP_CONSOLE_REPL_CONFIG_DEFAULT();
    config.prompt = "fl>";
    config.max_cmdline_length = 512;
    config.task_stack_size = 8192;
    esp_console_dev_usb_serial_jtag_config_t dev = ESP_CONSOLE_DEV_USB_SERIAL_JTAG_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_console_new_repl_usb_serial_jtag(&dev, &config, &repl));
    for (size_t i = 0; i < sizeof(cmds) / sizeof(cmds[0]); i++) {
        ESP_ERROR_CHECK(esp_console_cmd_register(&cmds[i]));
    }
    printf("@{\"t\":\"boot\",\"board\":\"crypto_vectors\",\"hw_aes\":%d,\"hw_gcm\":%d}\n", HW_AES,
           HW_GCM);
    ESP_ERROR_CHECK(esp_console_start_repl(repl));
}
