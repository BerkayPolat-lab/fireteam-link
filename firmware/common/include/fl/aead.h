/*
 * AES-128-GCM through Mbed TLS's GCM interface, on the host and on the boards (decision 0035).
 *
 * On the ESP32-S3, ESP-IDF's Mbed TLS runs the AES block on the AES peripheral
 * (CONFIG_MBEDTLS_HARDWARE_AES and CONFIG_MBEDTLS_HARDWARE_GCM); the host build links the same
 * Mbed TLS release in software. Opening uses Mbed TLS's authenticated decrypt, which compares the
 * tag in constant time and clears the output when the tag is wrong.
 */
#ifndef FL_AEAD_H
#define FL_AEAD_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "fl/constants.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Encrypts `len` bytes into `out` and writes the 16-byte tag. False on an internal error. */
bool fl_aead_seal(const uint8_t key[FL_PACKET_KEY_LEN], const uint8_t nonce[FL_PACKET_NONCE_LEN],
                  const uint8_t *aad, size_t aad_len, const uint8_t *plaintext, size_t len,
                  uint8_t *out, uint8_t tag[FL_PACKET_TAG_LEN]);

/* Decrypts and verifies; false when the tag does not match, with `out` cleared. */
bool fl_aead_open(const uint8_t key[FL_PACKET_KEY_LEN], const uint8_t nonce[FL_PACKET_NONCE_LEN],
                  const uint8_t *aad, size_t aad_len, const uint8_t *ciphertext, size_t len,
                  const uint8_t tag[FL_PACKET_TAG_LEN], uint8_t *out);

#ifdef __cplusplus
}
#endif

#endif /* FL_AEAD_H */
