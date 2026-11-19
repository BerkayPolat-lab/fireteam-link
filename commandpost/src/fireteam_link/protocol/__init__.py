"""Reference implementation of the Fireteam Link wire protocol (Phase 1).

These modules are the executable form of `protocol/spec.md`: the packet codec, AES-GCM sealing,
serial framing, replay window, logical IDs, relay rules, sample ordering, and the radio
calculations. They generate `protocol/test-vectors/`, and the Pi services reuse them from Phase 4.
"""
