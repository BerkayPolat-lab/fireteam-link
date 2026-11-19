"""Protocol constants, mirrored from `protocol/constants.json`.

The values are written out by hand so the installed package does not depend on the repository
layout. `tests/protocol/test_constants.py` fails if any value here differs from the JSON file.
"""

from enum import IntEnum, IntFlag
from typing import Final

# Packet (decisions 0002, 0007, 0008)
PROTOCOL_VERSION: Final = 1
HEADER_LEN: Final = 10
AAD_LEN: Final = 8
TAG_LEN: Final = 16
NONCE_LEN: Final = 12
KEY_LEN: Final = 16
MAX_COMMAND_TEXT: Final = 48
MAX_PACKET_LEN: Final = HEADER_LEN + 4 + MAX_COMMAND_TEXT + TAG_LEN  # 78
ADDR_COMMAND_POST: Final = 0x00
ADDR_BROADCAST: Final = 0xFF
TRACKER_ID_MIN: Final = 0x01
TRACKER_ID_MAX: Final = 0xFD
HOP_LIMIT: Final = 2
COMMAND_TEXT_MIN_BYTE: Final = 0x20
COMMAND_TEXT_MAX_BYTE: Final = 0x7E


class MsgType(IntEnum):
    STATUS = 0x01
    SOS = 0x02
    MAN_DOWN = 0x03
    EVENT_ACK = 0x04
    COMMAND = 0x05
    COMMAND_ACK = 0x06


BODY_LEN: Final[dict[str, int]] = {
    "STATUS": 19,
    "SOS": 16,
    "MAN_DOWN": 16,
    "EVENT_ACK": 3,
    "COMMAND_MIN": 4,
    "COMMAND_MAX": 4 + MAX_COMMAND_TEXT,
    "COMMAND_ACK": 3,
}

UPLINK_TYPES: Final = frozenset(
    {MsgType.STATUS, MsgType.SOS, MsgType.MAN_DOWN, MsgType.COMMAND_ACK}
)
DOWNLINK_TYPES: Final = frozenset({MsgType.EVENT_ACK, MsgType.COMMAND})
URGENT_TYPES: Final = frozenset({MsgType.SOS, MsgType.MAN_DOWN})


class StatusFlag(IntFlag):
    FIX_VALID = 1 << 0
    MOVING = 1 << 1
    SOS_ACTIVE = 1 << 2
    MAN_DOWN_COUNTDOWN = 1 << 3
    MAN_DOWN_ACTIVE = 1 << 4
    LOW_BATTERY = 1 << 5
    RELAY_ENABLED = 1 << 6
    IMU_FAULT = 1 << 7


class CommandAckResult(IntEnum):
    ACCEPTED = 0
    DUPLICATE = 1


class Direction(IntEnum):
    UPLINK = 0x01
    DOWNLINK = 0x02


# Serial framing (decision 0003)
FRAME_MAX_PAYLOAD: Final = 255
FRAME_MAX_ENCODED: Final = 262
FRAME_RX_BUFFER: Final = 512
FRAME_CRC_POLY: Final = 0x1021
FRAME_CRC_INIT: Final = 0xFFFF
SERIAL_BAUD: Final = 115200
GATEWAY_TX_QUEUE_LEN: Final = 8
CAD_RETRIES: Final = 3
CAD_WAIT_MIN_MS: Final = 50
CAD_WAIT_MAX_MS: Final = 150
HEARTBEAT_INTERVAL_MS: Final = 5000


class FrameType(IntEnum):
    RADIO_RX = 0x01
    RADIO_TX = 0x02
    TX_RESULT = 0x03
    HELLO = 0x04
    HEARTBEAT = 0x05
    LOG = 0x06
    HELLO_REQ = 0x07


class TxStatus(IntEnum):
    OK = 0
    CHANNEL_BUSY = 1
    QUEUE_FULL = 2
    TOO_LONG = 3
    RADIO_ERROR = 4


# Radio profile FL1 (decision 0004)
RADIO_PROFILE_NAME: Final = "FL1"
RADIO_PROFILE_ID: Final = 1
RADIO_FREQUENCY_HZ: Final = 915_000_000
RADIO_BANDWIDTH_HZ: Final = 500_000
RADIO_SPREADING_FACTOR: Final = 9
RADIO_CODING_RATE_DENOMINATOR: Final = 5
RADIO_PREAMBLE_SYMBOLS: Final = 8
RADIO_SYNC_WORD: Final = 0x12
RADIO_EXPLICIT_HEADER: Final = True
RADIO_PHY_CRC: Final = True
RADIO_LOW_DATA_RATE_OPTIMIZE: Final = False
RADIO_TX_POWER_DBM_AT_ANTENNA: Final = 20
RADIO_DWELL_LIMIT_MS: Final = 400
RADIO_CHANNEL_LOAD_BUDGET_PCT: Final = 10

# Timing (decision 0005)
STATUS_MOVING_MS: Final = 10_000
STATUS_STILL_MS: Final = 60_000
STATUS_JITTER_PCT: Final = 10
MODE_CHANGE_JITTER_MAX_MS: Final = 500
URGENT_WAITS_MS: Final = (2000, 4000, 8000, 15000)  # the last wait repeats forever
URGENT_JITTER_PCT: Final = 25
COMMAND_WAITS_MS: Final = (3000, 6000, 12000, 24000, 30000, 30000, 30000)
COMMAND_MAX_ATTEMPTS: Final = 8
COMMAND_JITTER_PCT: Final = 20
COMMAND_STAGGER_MS: Final = 300
ACK_JITTER_MAX_MS: Final = 200
RELAY_DELAY_MIN_MS: Final = 100
RELAY_DELAY_MAX_MS: Final = 400
SEEN_CACHE_TTL_MS: Final = 30_000
SEEN_CACHE_ENTRIES: Final = 32
COMMS_LOSS_INTERVALS: Final = 3
COMMS_LOSS_JITTER_PCT: Final = 110
COMMS_LOSS_MARGIN_MS: Final = 2000

# Inputs and display (decision 0006)
SOS_HOLD_MS: Final = 1500
CANCEL_HOLD_MS: Final = 3000
BUTTON_POLL_MS: Final = 10
BUTTON_DEBOUNCE_MS: Final = 20
IMU_PERIOD_MS: Final = 20
IMU_FAULT_AFTER_READS: Final = 25
MESSAGE_DISPLAY_MS: Final = 30_000
MESSAGE_HISTORY: Final = 5

# Man-down detector, provisional until Phase 11 (decision 0006)
MD_IMPACT_THRESHOLD_MG: Final = 2500
MD_ORIENTATION_CHANGE_DEG: Final = 60
MD_ORIENTATION_WINDOW_MS: Final = 2000
MD_PRE_IMPACT_MEAN_MS: Final = 1000
MD_STILLNESS_MS: Final = 30_000
MD_STILLNESS_ACCEL_STD_MG: Final = 50
MD_STILLNESS_GYRO_DPS: Final = 10
MD_COUNTDOWN_MS: Final = 15_000
MD_COOL_DOWN_MS: Final = 10_000
MOTION_MOVING_SPEED_CMS: Final = 70
MOTION_MOVING_ACCEL_STD_MG: Final = 80
MOTION_MOVING_WINDOW_MS: Final = 5000
MOTION_STILL_HOLD_MS: Final = 20_000

# Security (decisions 0008 to 0011)
COUNTER_BLOCK: Final = 256
COUNTER_REFILL_REMAINING: Final = COUNTER_BLOCK // 4
REPLAY_WINDOW: Final = 64
EVENT_ID_BLOCK: Final = 16
EVENT_ID_REFILL_REMAINING: Final = EVENT_ID_BLOCK // 4
EVENT_RETRY_HORIZON_MS: Final = 600_000
COMMAND_ID_WINDOW: Final = 64
RELAY_BUCKET_TOKENS: Final = 6
RELAY_REFILL_PER_S: Final = 1
