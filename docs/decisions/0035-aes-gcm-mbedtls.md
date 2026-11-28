# 0035: AES-GCM through Mbed TLS on the host and the board

- **Status:** Accepted
- **Date:** 2026-11-27
- **Plan:** [Phase 3 plan, T4](../phase3-tracker-firmware-plan.md#t4-aes-gcm-through-mbed-tls-on-host-and-board)
- **Answers:** "How packets are sealed and opened, and how the hardware AES path is proven"

## Context

Every packet is AES-128-GCM with the nonce of [spec section 4.2](../../protocol/spec.md#42-nonce-and-aad) ([decisions 0007](0007-key-provisioning.md) and [0008](0008-nonces-and-counters.md)).
The ESP32-S3 has an AES peripheral; the host has none.

## Decision

- `firmware/common/src/aead.c` seals and opens through Mbed TLS's GCM interface on both builds.
  Opening uses `mbedtls_gcm_auth_decrypt`, which compares the tag in constant time and clears the output when it is wrong.
- The host build links Mbed TLS 3.6.3, the release ESP-IDF v5.5 ships.
- The tracker image keeps `CONFIG_MBEDTLS_HARDWARE_AES` and `CONFIG_MBEDTLS_HARDWARE_GCM` on in `sdkconfig.defaults`, so the AES block runs on the peripheral.
- `firmware/common/test_apps/crypto_vectors/` is a small ESP-IDF app with a console that runs `fl_aead_seal`, `fl_header_parse` with `fl_packet_open`, the tag check alone, and `fl_nonce_build` on bytes it is given.
  `tools/bench/crypto_vectors.py` sends it every positive, negative, relay-metadata, cross-key, and nonce vector and compares the answers byte for byte.
  CI builds the app.

## Alternatives considered

| Option | Why not |
| --- | --- |
| A separate software AES on the host | The host vectors would not test the calls the board makes |
| The ESP32-S3 AES driver directly | Different code on the host and the board |

## Consequences

- A forged or altered packet fails before any field is used, on both builds.
- The negative vectors whose reason needs the receiver's keystore or windows (`sender_or_direction`, `duplicate`, `stale`, `body_invalid`) are checked on the host only; on the board they would test no crypto.

## Departures

- The plan embedded the vectors in the test app at build time.
  The app instead answers commands and the bench script sends the vectors from `protocol/test-vectors/`, so the vectors live in one place and the image needs neither a JSON parser nor a generated table.
  The board still computes every result; only the comparison happens on the Pi.

## Verified by

- Phase 3: `firmware/common/test/p3_common_vectors.c::test_positive_packets_seal_and_open`, `test_negative_packets_are_rejected_with_their_reason`, `test_relay_metadata_changes_keep_or_break_the_tag`, and `test_every_pair_of_keys_is_separate`
- Phase 3: `commandpost/tests/bench/test_phase3.py::test_every_vector_is_sent_and_judged` and `test_a_wrong_answer_or_the_software_path_fails_the_crypto_check`
- CI: the Firmware host tests job and the Firmware (common/test_apps/crypto_vectors) build.
- Phase 3 bench: `tools/bench/crypto_vectors.py` on a tracker (check `crypto_vectors`, P3-R01).
