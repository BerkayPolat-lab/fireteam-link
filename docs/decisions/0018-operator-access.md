# 0018: Operator access control

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Pi and browser plan, section 8 (P5)](../phase1-pi-browser-plan.md#8-p5-operator-access-control)
- **Answers:** "operator access"

## Context

Only the team leader should see the team picture and send commands, and the proposal requires that ingest sends only authorized downlinks.
The dashboard runs on one laptop over the Pi's own Wi-Fi ([0017](0017-network-and-time.md)), offline, where certificates and browser warnings would get in the way.

## Decision

Access control has five layers ([`deploy/network/README.md`](../../deploy/network/README.md#operator-access)):

| Layer | Rule |
| --- | --- |
| Network admission | Only devices with the access point passphrase reach the Pi |
| Operator login | One operator passphrase, sent once to `POST /api/v1/session`; the Pi stores only a `hashlib.scrypt` hash in `/etc/fireteam-link/api.toml` (owner `fl-api`, mode `0600`) |
| Session | A random 256-bit token in an `HttpOnly`, `SameSite=Strict`, `Path=/` cookie, stored hashed in `sessions`; 12 h idle or 24 h total |
| Request checks | State-changing requests must be JSON with an `Origin` matching the Pi; the WebSocket handshake checks the cookie and `Origin` |
| Throttling | After 5 failed logins in 60 s from one address, 429 for 60 s, doubling up to 900 s |

- **One operator, one screen**: there is one role, at most one operator session, and one `/live` connection; a new login ends the previous session, and a newer `/live` connection closes the older with code 4409.
- A strict Content Security Policy (`default-src 'self'` and no outside sources) doubles as a guarantee that the dashboard makes no outside request.
- **No TLS**: traffic stays inside the team's WPA2 or WPA3 network.
  Plain HTTP is not a secure context, so the dashboard uses `crypto.getRandomValues` for `client_ref` and no service worker.
- Downlinks are authorized by the operator session for every action, the broker ACL ([0014](0014-mqtt-bus.md)), and ingest's check against committed rows.

## Alternatives considered

| Aspect | HTTP inside the team's Wi-Fi (chosen) | HTTPS with a private certificate authority |
| --- | --- | --- |
| Setup on the leader's laptop | None | Install and trust the CA |
| Someone who knows the Wi-Fi passphrase | Can read traffic, including the passphrase at login | Cannot |
| Secure-context browser features | Unavailable | Available |
| Certificate expiry offline | Not applicable | Must be managed |

| Aspect | One session and one live connection (chosen) | Several sessions and screens |
| --- | --- | --- |
| Configuration | One passphrase, no roles | Roles or per-screen rights |
| Concurrent edits | Impossible, so no version checks | Need optimistic concurrency |
| A second screen | Not supported | Supported |

## Consequences

- Geofence edits need no conflict handling, because only one screen can edit.
- The Wi-Fi passphrase is a real secret: anyone holding it can observe the operator passphrase at login.
- Moving to a replacement laptop needs only a new login.

## Departures

- The session cookie is named `fl_session` and has no `Secure` flag, because the dashboard is served over plain HTTP.
- Sessions store the SHA-256 hash of the token, and the scrypt parameters are `n = 16384`, `r = 8`, `p = 1` with a 16-byte salt.
- Without a valid session the WebSocket handshake is accepted and closed at once with code 4401, so the browser can read the reason.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_session_is_required_except_login_and_health`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_login_throttle_and_outbox_timeout_are_documented`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_live_route_documents_close_codes_and_schema`
- Phase 1: `commandpost/tests/protocol/test_live_sync.py::test_sync_case` (cases SC-12 and SC-13 for close codes 4409 and 4401)
- Phase 1: `commandpost/tests/protocol/test_retention_estimate.py::test_network_procedure_uses_constants` (the CSP in the procedure)
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above, and `tools/ci/secret_scan.py` fails if an `api.toml` is committed.
- Phase 8 bench: unauthenticated requests and cross-origin writes are refused.
- Phase 10 bench: a device without the Wi-Fi passphrase cannot reach the Pi.
