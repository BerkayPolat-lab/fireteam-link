# Network, time, and operator access

This procedure sets up the Pi's local network and clock (decision 0017, plan P4) and summarizes operator access control (decision 0018, plan P5).
The Pi is its own Wi-Fi access point, so the leader's laptop needs no other device or upstream connection.
Values such as the address, name, channel, and port come from the `pi` section of [`protocol/constants.json`](../../protocol/constants.json).

## Addresses

| Item | Value |
| --- | --- |
| Access point interface | `wlan0`, WPA2-PSK (WPA3 SAE if the Pi 5 firmware supports it in AP mode, checked in Phase 10) |
| Pi address on the access point | `10.42.0.1/24` |
| Local DNS name | `fireteam.lan` |
| Band and channel | 2.4 GHz, channel 6 |
| Dashboard and API | `http://fireteam.lan` on port 80 |
| Maintenance interface | `eth0`, a normal DHCP client, SSH only |
| MQTT broker | `127.0.0.1:1883` only (see [`deploy/mosquitto/`](../mosquitto/README.md)) |

## Access point

Set the regulatory country first, because the access point may not start on a channel the default regulatory domain does not allow.
Replace `US` with the country of operation.

```sh
sudo raspi-config nonint do_wifi_country US
```

Create the access point with NetworkManager in shared mode, which runs DHCP and DNS through its built-in dnsmasq.
The SSID and passphrase are generated at provisioning and never committed.

```sh
sudo nmcli connection add type wifi ifname wlan0 con-name fireteam-ap autoconnect yes \
  ssid "<team SSID>" 802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
  ipv4.method shared ipv4.addresses 10.42.0.1/24 ipv6.method disabled \
  wifi-sec.key-mgmt wpa-psk wifi-sec.proto rsn wifi-sec.pairwise ccmp wifi-sec.group ccmp \
  wifi-sec.psk "<generated at provisioning, never committed>"
sudo nmcli connection up fireteam-ap
```

Add the local DNS name to the shared-mode dnsmasq, then restart the connection so dnsmasq reads it.

```sh
echo 'address=/fireteam.lan/10.42.0.1' | sudo tee /etc/NetworkManager/dnsmasq-shared.d/fireteam.conf
sudo nmcli connection down fireteam-ap && sudo nmcli connection up fireteam-ap
```

Multicast DNS (`.local`) is not relied on, so the name works the same on every laptop operating system.

## Firewall

The API listens on port 80 on all interfaces, and this nftables policy decides what can reach it.
`wlan0` accepts DHCP and allows DNS and HTTP at the hotspot address.
`eth0` accepts SSH and its own DHCP replies.
Nothing is forwarded between interfaces.
NetworkManager's shared mode adds its own NAT and forwarding table, but a packet must be accepted by every base chain on a hook, so the `forward` chain below keeps Wi-Fi clients off the `eth0` network.

Install this as `/etc/nftables.conf` and enable it with `sudo systemctl enable --now nftables`.

```nft
#!/usr/sbin/nft -f
# Fireteam Link host firewall (decision 0017).

table inet fireteam
delete table inet fireteam

table inet fireteam {
    chain input {
        type filter hook input priority filter; policy drop;

        ct state established,related accept
        ct state invalid drop
        iifname "lo" accept

        # Access point: DHCP, DNS, and the dashboard only.
        iifname "wlan0" udp dport 67 accept
        iifname "wlan0" ip daddr 10.42.0.1 udp dport 53 accept
        iifname "wlan0" ip daddr 10.42.0.1 tcp dport 53 accept
        iifname "wlan0" ip daddr 10.42.0.1 tcp dport 80 accept

        # Maintenance: SSH, DHCP client replies, and IPv6 neighbor discovery.
        iifname "eth0" tcp dport 22 accept
        iifname "eth0" udp sport 67 udp dport 68 accept
        iifname "eth0" icmpv6 type { nd-neighbor-solicit, nd-neighbor-advert, nd-router-advert } accept
    }

    chain forward {
        type filter hook forward priority filter; policy drop;
    }

    chain output {
        type filter hook output priority filter; policy accept;
    }
}
```

Check the result from a laptop on the access point.

```sh
curl -sI http://fireteam.lan/api/v1/health   # expect HTTP 200
nc -zv -w 2 10.42.0.1 1883                    # expect a refused or timed-out connection
nc -zv -w 2 10.42.0.1 22                      # expect a refused or timed-out connection
```

## Time

The Raspberry Pi 5 has a real-time clock in its power-management chip.
Fit the official RTC backup battery, a rechargeable Panasonic ML-2020 cell, to the board's `BAT` header.
Charging is off by default, so enable trickle charging in `/boot/firmware/config.txt` and reboot.

```ini
dtparam=rtc_bbat_vchg=3000000
```

Confirm the charger setting and the clock after the reboot.

```sh
cat /sys/devices/platform/soc/soc:rpi_rtc/rtc/rtc0/charging_voltage   # expect 3000000
sudo hwclock --show
timedatectl
```

Whenever the Pi has network time, for example over `eth0` before a deployment, write it into the RTC with `sudo hwclock --systohc`.
The RTC then keeps time while the Pi is unpowered between deployments.

### Clock skew check

Ingest compares each authenticated `fix_time` with its own receive time and reports the median skew in seconds through `GET /api/v1/health`.
The dashboard warns when the skew exceeds 5 s, which points to a failed RTC or a flat backup battery.
Check it by hand after a cold boot with no network.

```sh
curl -s http://fireteam.lan/api/v1/health | python3 -c 'import json, sys; print(json.load(sys.stdin)["clock_skew_s"])'
```

Phase 10 requires the skew to stay under 5 s after a cold boot offline.
Interval timers such as communications loss use the monotonic clock and are not affected by wall-clock steps.

## Operator access

Access control has five layers, and the API enforces the last four.

| Layer | Rule |
| --- | --- |
| Network admission | Only devices with the access point passphrase reach the Pi |
| Operator login | One operator passphrase, sent once to `POST /api/v1/session` |
| Session | A random 256-bit token in a cookie, stored only as a SHA-256 hash in the `sessions` table |
| Request checks | State-changing requests must be JSON with an `Origin` matching the Pi's host; the WebSocket handshake checks the cookie and `Origin` |
| Throttling | After 5 failed logins in 60 s from one address, 429 for 60 s, doubling up to 900 s |

### Passphrase storage

The Pi stores only a scrypt hash of the operator passphrase, computed with Python's `hashlib.scrypt`.
The hash lives in `/etc/fireteam-link/api.toml`, owned by the `fl-api` user with mode `0600`, and the provisioning tool writes it.

```toml
[operator]
# hashlib.scrypt(passphrase, salt=salt, n=16384, r=8, p=1, dklen=32), base64 encoded
scrypt_n = 16384
scrypt_r = 8
scrypt_p = 1
salt = "<16 random bytes, base64>"
digest = "<32 bytes, base64>"
```

### Sessions

The session cookie is `fl_session` with the flags `HttpOnly`, `SameSite=Strict`, and `Path=/`.
It has no `Secure` flag, because the dashboard is served over plain HTTP inside the team's protected Wi-Fi.
A session expires after 12 hours idle or 24 hours in total, and it survives an API restart because it lives in SQLite.
The API keeps at most one operator session, so a new login ends the previous one.
It also keeps one `/live` connection, and a newer one closes the older with code 4409.

### Content Security Policy

The API sends this header with every response, which also guarantees that the dashboard makes no outside request.

```text
Content-Security-Policy: default-src 'self'; connect-src 'self'; img-src 'self' data: blob:; worker-src 'self' blob:; style-src 'self'; script-src 'self'; frame-ancestors 'none'
```

TLS is deliberately not used.
Plain HTTP is not a secure context, so the dashboard generates `client_ref` values with `crypto.getRandomValues` and does not use a service worker.
