/*
 * LoRa packet codec, nonce, and the receive checks of spec section 3.4 (decisions 0001, 0002,
 * 0008, 0009, 0010).
 *
 * Byte-identical with commandpost/src/fireteam_link/protocol/packet.py and crypto.py, and checked
 * against every vector in protocol/test-vectors/packets.json and nonces.json by the
 * p3_common_vectors host test. Every field is written and read one by one, little-endian; no
 * structure is ever copied onto the wire.
 */
#ifndef FL_PACKET_H
#define FL_PACKET_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "fl/constants.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    FL_MSG_STATUS = FL_MESSAGE_TYPES_STATUS,
    FL_MSG_SOS = FL_MESSAGE_TYPES_SOS,
    FL_MSG_MAN_DOWN = FL_MESSAGE_TYPES_MAN_DOWN,
    FL_MSG_EVENT_ACK = FL_MESSAGE_TYPES_EVENT_ACK,
    FL_MSG_COMMAND = FL_MESSAGE_TYPES_COMMAND,
    FL_MSG_COMMAND_ACK = FL_MESSAGE_TYPES_COMMAND_ACK,
} fl_msg_type_t;

/* Status flag bits (spec section 3.3). */
#define FL_FLAG_FIX_VALID (1u << FL_STATUS_FLAGS_FIX_VALID)
#define FL_FLAG_MOVING (1u << FL_STATUS_FLAGS_MOVING)
#define FL_FLAG_SOS_ACTIVE (1u << FL_STATUS_FLAGS_SOS_ACTIVE)
#define FL_FLAG_MAN_DOWN_COUNTDOWN (1u << FL_STATUS_FLAGS_MAN_DOWN_COUNTDOWN)
#define FL_FLAG_MAN_DOWN_ACTIVE (1u << FL_STATUS_FLAGS_MAN_DOWN_ACTIVE)
#define FL_FLAG_LOW_BATTERY (1u << FL_STATUS_FLAGS_LOW_BATTERY)
#define FL_FLAG_RELAY_ENABLED (1u << FL_STATUS_FLAGS_RELAY_ENABLED)
#define FL_FLAG_IMU_FAULT (1u << FL_STATUS_FLAGS_IMU_FAULT)

#define FL_LAT_E7_LIMIT 900000000
#define FL_LON_E7_LIMIT 1800000000
#define FL_HDOP_UNKNOWN 0xFFu

/* Result of a receive step; FL_RX_OK or the reject reason of spec section 3.4. */
typedef enum {
    FL_RX_OK = 0,
    FL_REJECT_TRUNCATED,
    FL_REJECT_TRAILING_BYTES,
    FL_REJECT_UNSUPPORTED_VERSION,
    FL_REJECT_UNKNOWN_TYPE,
    FL_REJECT_RESERVED_BITS,
    FL_REJECT_HOP_FIELDS,
    FL_REJECT_WRONG_NETWORK,
    FL_REJECT_SENDER_OR_DIRECTION,
    FL_REJECT_DUPLICATE,
    FL_REJECT_STALE,
    FL_REJECT_AUTH_FAILED,
    FL_REJECT_BODY_INVALID,
    FL_REJECT_COUNT
} fl_rx_result_t;

/* The spec's name for a result ("ok", "truncated", ...). */
const char *fl_rx_result_name(fl_rx_result_t result);

typedef struct {
    uint8_t version;
    uint8_t type;
    uint8_t net_id;
    uint8_t src;
    uint8_t dst;
    uint32_t counter;
    uint8_t hop_count;
    uint8_t hop_limit;
    uint8_t last_hop;
} fl_header_t;

typedef struct {
    uint32_t fix_time;
    int32_t lat_e7;
    int32_t lon_e7;
    uint16_t speed_cms;
    uint8_t hdop_x10;
    uint8_t sats;
    uint16_t battery_mv;
    uint8_t flags;
} fl_status_body_t;

/* Body of SOS and MAN_DOWN. */
typedef struct {
    uint16_t event_id;
    uint8_t attempt;
    uint32_t fix_time;
    int32_t lat_e7;
    int32_t lon_e7;
    uint8_t flags;
} fl_urgent_body_t;

typedef struct {
    uint16_t event_id;
    uint8_t event_type;
} fl_event_ack_body_t;

typedef struct {
    uint16_t cmd_id;
    uint8_t attempt;
    uint8_t text_len;
    uint8_t text[FL_PACKET_MAX_COMMAND_TEXT];
} fl_command_body_t;

typedef struct {
    uint16_t cmd_id;
    uint8_t result;
} fl_command_ack_body_t;

typedef struct {
    uint8_t type; /* fl_msg_type_t */
    union {
        fl_status_body_t status;
        fl_urgent_body_t urgent;
        fl_event_ack_body_t event_ack;
        fl_command_body_t command;
        fl_command_ack_body_t command_ack;
    } u;
} fl_body_t;

/* Largest plaintext body, a COMMAND with 48 characters. */
#define FL_BODY_MAX FL_BODY_LEN_COMMAND_MAX

bool fl_msg_type_known(uint8_t type);
bool fl_msg_is_uplink(uint8_t type);
/* FL_DIRECTIONS_UPLINK or FL_DIRECTIONS_DOWNLINK for a known type. */
uint8_t fl_msg_direction(uint8_t type);
/* Body length of a fixed-size type, or 0 for COMMAND and unknown types. */
size_t fl_msg_body_len(uint8_t type);

/* Writes the 10 header bytes. The fields must be in range (hop_count and hop_limit 0 to 3). */
void fl_header_encode(const fl_header_t *header, uint8_t out[FL_PACKET_HEADER_LEN]);

/* Step 1: structure, version, type, hop bits, network, and the length for the type. Never
 * needs a key. `expected_net_id` below 0 skips the network check. Whenever the 10 header bytes
 * are present, `out` holds their decoded fields, even on a reject, so a receiver can log what it
 * rejected; the fields are valid only when the result is FL_RX_OK. */
fl_rx_result_t fl_header_parse(const uint8_t *packet, size_t len, int expected_net_id,
                               fl_header_t *out);

/* Step 2 without a keystore: uplink types go from a tracker to the command post, downlink
 * types the other way, and broadcast is never valid. */
fl_rx_result_t fl_check_addressing(const fl_header_t *header);

/* Step 2 for one receiver: on the command post (`self_id` 0) an uplink type from a tracker to
 * 0x00; on a tracker a downlink type from 0x00 to `self_id`. The Pi also checks its keystore. */
fl_rx_result_t fl_check_receiver(const fl_header_t *header, uint8_t self_id);

/* 12-byte GCM nonce of spec section 4.2. */
void fl_nonce_build(uint8_t direction, uint8_t net_id, uint8_t src, uint8_t dst, uint32_t counter,
                    uint8_t out[FL_PACKET_NONCE_LEN]);

/* Encodes a body. Returns its length, or 0 if a field cannot be encoded (COMMAND text longer
 * than 48 bytes or not printable ASCII, or an unknown type). */
size_t fl_body_encode(const fl_body_t *body, uint8_t out[FL_BODY_MAX]);

/* Step 6: parses and range-checks an authenticated body of `type`. */
fl_rx_result_t fl_body_decode(uint8_t type, const uint8_t *plaintext, size_t len, fl_body_t *out);

/* Encodes the header and body, seals the body with AES-128-GCM, and appends the tag. Returns the
 * packet length, or 0 if the body does not match the header type or cannot be encoded. */
size_t fl_packet_seal(const uint8_t key[FL_PACKET_KEY_LEN], const fl_header_t *header,
                      const fl_body_t *body, uint8_t out[FL_PACKET_MAX_PACKET_LEN]);

/* Step 4: verifies the tag with the direction implied by the header's type and writes the
 * plaintext body. `header` comes from fl_header_parse on the same bytes. Returns FL_RX_OK or
 * FL_REJECT_AUTH_FAILED; no plaintext is released on failure. */
fl_rx_result_t fl_packet_open(const uint8_t key[FL_PACKET_KEY_LEN], const uint8_t *packet,
                              size_t len, const fl_header_t *header, uint8_t *plaintext,
                              size_t *plaintext_len);

/* The copy a relay transmits: hop_count plus one and last_hop set to the relay; every other byte
 * unchanged. `packet` must have passed fl_header_parse with hop_count below hop_limit. */
void fl_packet_relayed_copy(const uint8_t *packet, size_t len, uint8_t relay_id, uint8_t *out);

#ifdef __cplusplus
}
#endif

#endif /* FL_PACKET_H */
