# 0017: Local networking and time

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Pi and browser plan, section 7 (P4)](../phase1-pi-browser-plan.md#7-p4-local-networking-and-time)
- **Answers:** "local networking"

## Context

The leader uses a laptop browser in the field with no cellular coverage and no other infrastructure.
Several rules depend on wall-clock time on the Pi: the 10-minute urgent recency rule ([0011](0011-logical-message-ids.md)), receive timestamps for latency, trail retention, and session expiry.
A Raspberry Pi without a powered clock boots offline with the last saved time.

## Decision

The procedure is [`deploy/network/README.md`](../../deploy/network/README.md); values come from the `pi` section of `protocol/constants.json`.

- **Access point**: the Pi's `wlan0` runs a WPA2-PSK access point through NetworkManager shared mode, which provides DHCP and DNS through its built-in dnsmasq; WPA3 (SAE) is used instead if the Pi 5 supports it in AP mode.
- **Addressing**: the Pi is always `10.42.0.1/24`, and local DNS answers `fireteam.lan`; multicast DNS is not relied on.
- **Radio**: 2.4 GHz channel 6, with the regulatory country set first.
- **Interfaces**: `eth0` stays a DHCP client for maintenance; no service needs it or the internet.
- **Firewall**: the API listens on port 80, and nftables allows only DHCP, DNS, and HTTP on `wlan0` and SSH on `eth0`, forwards nothing, and keeps Mosquitto on `127.0.0.1` ([0014](0014-mqtt-bus.md)).
- **Self-contained dashboard**: fonts, scripts, styles, and map styling are bundled, and a CI check fails if the build references an external URL other than attribution links.
- **Time**: the Pi 5's built-in RTC with the official rechargeable ML-2020 backup cell on the `BAT` header, trickle charging enabled with `dtparam=rtc_bbat_vchg=3000000`, and the clock written to the RTC whenever network time is available.
- **Clock check**: ingest compares each authenticated `fix_time` with its receive time and reports the median skew through `GET /api/v1/health`; the dashboard warns above 5 s.
  Interval timers such as communications loss use the monotonic clock.

## Alternatives considered

| Aspect | Pi as access point (chosen) | Pi joins a hotspot on the leader's laptop |
| --- | --- | --- |
| Works with no other device | Yes | Needs the laptop's hotspot, which may need an upstream connection |
| Known dashboard address | Always `10.42.0.1` and `fireteam.lan` | Varies |
| Laptop restarts or sleeps | The Pi keeps running | The Pi loses its network |

| Aspect | Built-in RTC with backup cell (chosen) | Clock from the first GNSS fix |
| --- | --- | --- |
| Correct time at boot | Yes | Only after a tracker reports a fix |
| Clock steps during a deployment | None | One, which the recency rule must tolerate |
| Extra hardware | The backup cell | None |

## Consequences

- The RTC backup cell is the only addition to the proposal's hardware list.
- The leader's laptop needs only the Wi-Fi passphrase and a browser.
- A flat backup cell shows up as a clock-skew warning instead of silently shifting timestamps.

## Departures

The procedure fixes details the plan left open:

- IPv6 is disabled on the access point, and WPA2 is pinned to RSN with CCMP only.
- The nftables `forward` chain drops everything, so Wi-Fi clients cannot reach the `eth0` network through NetworkManager's shared-mode NAT.
- `eth0` additionally accepts its own DHCP replies and IPv6 neighbor discovery, which the plan's "SSH only" did not account for.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_retention_estimate.py::test_network_procedure_uses_constants`
- Phase 1: `commandpost/tests/protocol/test_retention_estimate.py::test_markdown_style`
- Phase 1: review of `deploy/network/README.md` against this record.
- CI: the Command post job runs `uv run pytest --cov`, which includes the tests above.
- Phase 9 bench: the built dashboard references no external URL.
- Phase 10 bench: the dashboard loads at `fireteam.lan` with no upstream connection, and the clock skew is under 5 s after a cold boot offline.
