"""AES-GCM nonce construction, sealing, and opening (decisions 0007, 0008, 0010).

The 12-byte nonce is never sent: it is rebuilt from the header and the direction.
The first 8 header bytes are the AAD; `hop` and `last_hop` are not authenticated, so relays
can change them without the origin's key.
"""

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fireteam_link.protocol.constants import AAD_LEN, HEADER_LEN, KEY_LEN, NONCE_LEN, Direction


def build_nonce(direction: Direction, net_id: int, src: int, dst: int, counter: int) -> bytes:
    """[direction, net_id, src, dst, 0, 0, 0, 0, counter little-endian]."""
    if not 0 <= counter <= 0xFFFFFFFF:
        raise ValueError("counter out of range")
    nonce = bytes((direction, net_id, src, dst, 0, 0, 0, 0)) + counter.to_bytes(4, "little")
    assert len(nonce) == NONCE_LEN
    return nonce


def nonce_for_packet(direction: Direction, packet: bytes) -> bytes:
    """Builds the nonce from an encoded header (bytes 1 to 7)."""
    counter = int.from_bytes(packet[4:8], "little")
    return build_nonce(direction, packet[1], packet[2], packet[3], counter)


def _aead(key: bytes) -> AESGCM:
    if len(key) != KEY_LEN:
        raise ValueError("AES-128 key must be 16 bytes")
    return AESGCM(key)


def seal(key: bytes, direction: Direction, header: bytes, plaintext: bytes) -> bytes:
    """Returns header + ciphertext + 16-byte tag. `header` is the 10 encoded header bytes."""
    if len(header) != HEADER_LEN:
        raise ValueError("header must be 10 bytes")
    nonce = nonce_for_packet(direction, header)
    return header + _aead(key).encrypt(nonce, plaintext, header[:AAD_LEN])


def open_packet(key: bytes, direction: Direction, packet: bytes) -> bytes:
    """Returns the plaintext body. Raises cryptography.exceptions.InvalidTag on any tampering."""
    nonce = nonce_for_packet(direction, packet)
    return _aead(key).decrypt(nonce, packet[HEADER_LEN:], packet[:AAD_LEN])
