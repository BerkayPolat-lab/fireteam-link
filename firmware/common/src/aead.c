/* AES-128-GCM over Mbed TLS (decision 0035). */
#include "fl/aead.h"

#include <string.h>

#include "mbedtls/gcm.h"

#define KEY_BITS (FL_PACKET_KEY_LEN * 8u)

bool fl_aead_seal(const uint8_t key[FL_PACKET_KEY_LEN], const uint8_t nonce[FL_PACKET_NONCE_LEN],
                  const uint8_t *aad, size_t aad_len, const uint8_t *plaintext, size_t len,
                  uint8_t *out, uint8_t tag[FL_PACKET_TAG_LEN])
{
    mbedtls_gcm_context gcm;
    mbedtls_gcm_init(&gcm);
    int rc = mbedtls_gcm_setkey(&gcm, MBEDTLS_CIPHER_ID_AES, key, KEY_BITS);
    if (rc == 0) {
        rc = mbedtls_gcm_crypt_and_tag(&gcm, MBEDTLS_GCM_ENCRYPT, len, nonce, FL_PACKET_NONCE_LEN,
                                       aad, aad_len, plaintext, out, FL_PACKET_TAG_LEN, tag);
    }
    mbedtls_gcm_free(&gcm);
    return rc == 0;
}

bool fl_aead_open(const uint8_t key[FL_PACKET_KEY_LEN], const uint8_t nonce[FL_PACKET_NONCE_LEN],
                  const uint8_t *aad, size_t aad_len, const uint8_t *ciphertext, size_t len,
                  const uint8_t tag[FL_PACKET_TAG_LEN], uint8_t *out)
{
    mbedtls_gcm_context gcm;
    mbedtls_gcm_init(&gcm);
    int rc = mbedtls_gcm_setkey(&gcm, MBEDTLS_CIPHER_ID_AES, key, KEY_BITS);
    if (rc == 0) {
        /* Compares the tag in constant time and zeroes `out` when it does not match. */
        rc = mbedtls_gcm_auth_decrypt(&gcm, len, nonce, FL_PACKET_NONCE_LEN, aad, aad_len, tag,
                                      FL_PACKET_TAG_LEN, ciphertext, out);
    }
    mbedtls_gcm_free(&gcm);
    if (rc != 0 && len > 0) {
        memset(out, 0, len);
    }
    return rc == 0;
}
