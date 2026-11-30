"""Attacks and faults fake-tracker can inject (plan Phase 5)."""

import random

from fireteam_link.protocol.constants import ADDR_COMMAND_POST, MsgType, StatusFlag
from fireteam_link.protocol.packet import Header, StatusBody, encode_packet
from fireteam_link.protocol.vectors import NET_ID, test_key


def flip(packet: bytes, index: int, mask: int = 0x01) -> bytes:
    """Changes one bit: index 0 to 7 hits the AAD, 8 and 9 the unauthenticated hop fields,
    10 onwards the ciphertext, and the last 16 bytes the tag."""
    out = bytearray(packet)
    out[index] ^= mask
    return bytes(out)


def unknown_sender(dev_id: int, counter: int = 1, net_id: int = NET_ID) -> bytes:
    """A well-formed STATUS from a tracker that is not in the keystore."""
    header = Header(MsgType.STATUS, net_id, dev_id, ADDR_COMMAND_POST, counter, last_hop=dev_id)
    body = StatusBody(0, 0, 0, 0, 0xFF, 0, 3900, StatusFlag(0))
    return encode_packet(header, body, test_key(dev_id))


def wrong_key(packet_for: int, sealed_with: int, counter: int, net_id: int = NET_ID) -> bytes:
    """A STATUS claiming to be from `packet_for` but sealed with another tracker's key."""
    header = Header(
        MsgType.STATUS, net_id, packet_for, ADDR_COMMAND_POST, counter, last_hop=packet_for
    )
    body = StatusBody(0, 0, 0, 0, 0xFF, 0, 3900, StatusFlag(0))
    return encode_packet(header, body, test_key(sealed_with))


def garbage(length: int, seed: int = 7) -> bytes:
    """Line noise on the serial link (never contains a frame delimiter on purpose)."""
    rng = random.Random(seed)
    return bytes(rng.randrange(1, 256) for _ in range(length))
