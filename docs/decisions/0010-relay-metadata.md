# 0010: Relay metadata protection

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Security and ordering plan, section 7 (S4)](../phase1-security-ordering-plan.md#7-s4-relay-metadata-protection)
- **Answers:** "relay metadata protection"

## Context

Relays rebroadcast other trackers' packets once, with a seen cache and a hop limit of two, in both directions, and must preserve origin and destination.
Each tracker holds only its own key ([0007](0007-key-provisioning.md)), so a relay can neither verify nor re-protect a packet it forwards, yet it must change the hop count and the last-hop ID.

## Decision

- Protection is split by field ([spec 4.5](../../protocol/spec.md#45-relay-metadata)):

| Field | Protection | Who may change it |
| --- | --- | --- |
| `ver_type`, `net_id`, `src`, `dst`, `counter` | AAD, verified end to end | Nobody |
| Body | Encrypted and authenticated | Nobody |
| `hop` (`hop_count`, `hop_limit`) | None | Relays increment `hop_count` |
| `last_hop` | None | Each transmitter writes its own ID |

- Because `src`, `dst`, and `counter` are authenticated, a relay cannot change who sent a message or whom it is for.
- **Relay eligibility** ([spec section 5](../../protocol/spec.md#5-relay-rules)), on the header only, in order:
  1. The header passes structural checks for this network.
  2. `src` and `dst` are not this tracker, and `dst` is not `0xFF`.
  3. `hop_count < hop_limit` and `hop_limit <= 2`.
  4. `(src, counter)` is not in the seen cache (32 entries, 30 s each).
  5. The `(src, dst)` token bucket (6 tokens, refilled at one per second) has a token.
- An eligible packet is rebroadcast once after a random 100 to 400 ms wait and channel activity detection, with `hop_count + 1` and `last_hop` set to the relay's ID; relays never decrypt or re-encrypt.
- The Pi records `hop_count` and `last_hop` as untrusted path diagnostics (`"trusted": false` on the bus) and never uses them for state, alerts, or acknowledgments.

Bounded effects of tampering with the hop fields:

| Tampering | Effect | Bound |
| --- | --- | --- |
| Raise `hop_count` to the limit | That copy is not relayed further | Same as jamming that copy |
| Lower `hop_count` | One extra rebroadcast | The seen cache allows one per `(src, counter)` |
| Change `last_hop` | Wrong diagnostics | Never used for decisions |
| Inject junk with a valid-looking header | Each relay rebroadcasts it once | Rate limit; the Pi rejects it at the tag check |

## Alternatives considered

| Aspect | Unauthenticated hop fields with structural limits (chosen) | Team relay key with an 8-byte MAC over the hop fields |
| --- | --- | --- |
| Bytes on air | None extra | 8 more, about 10 ms more per `STATUS` |
| Relays drop forgeries before rebroadcast | No; bounded by seen cache and rate limit | Yes |
| Keys on every tracker | Own key only | Plus a shared key that one captured tracker breaks |
| Hop counts trustworthy at the Pi | No | Yes, unless a tracker is captured |
| Relay processing time | Microseconds | One MAC check and update per packet |

## Consequences

- Every retry, with its new counter, is eligible for relay, which the relay-effectiveness metric needs.
- An outsider can cost at most one extra rebroadcast per forged copy and the bucket's tokens; the Pi never acts on a forgery.
- Hop counts in the evaluation are reported as observed, not proven.

## Departures

None.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_crypto.py::test_relay_metadata_vector`
- Phase 1: `commandpost/tests/protocol/test_crypto.py::test_relay_metadata_vectors_cover_every_end_to_end_field`
- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_relay_vector`
- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_relay_vectors_cover_every_rule`
- Phase 1: vectors in `protocol/test-vectors/packets.json` (`relay_metadata`: `relayed_copy_authenticates`, `forged_hop_fields_authenticate`, and one failing vector per protected byte) and `protocol/test-vectors/relay.json`.
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 3 bench: the tracker's relay module passes `relay.json` on the host.
- Phase 12 bench: relay effectiveness of at least 90% with one tracker out of direct range.
