# Tracker evaluation log, format 1

Every tracker keeps an evaluation log on its `fl_log` LittleFS partition ([decision 0041](../docs/decisions/0041-littlefs-log.md)).
The Phase 3 gate and the Phase 12 field evaluation compute delivery, alert latency, relay effectiveness, man-down scoring, and battery life from it.
The tracker core writes the lines (`firmware/tracker/core/src/core.c`), and `fireteam_link.analysis.tracker_log` in the command-post package reads them.
[`test-vectors/tracker-log-sample.csv`](test-vectors/tracker-log-sample.csv) is a sample written by the real core on the host simulator; the host test `p3_log_sample` fails if the core's output drifts from it, and the Python loader is tested against it.

## Files

- The log is a set of files named `L000000.CSV` to `L999999.CSV` in `/log`, numbered in the order they were written.
- A file is at most 256 KiB, and the tracker keeps the newest 20, removing the oldest when it starts a new one.
- Every file starts with the header line `#fl-tracker-log,1`, where `1` is the format version.
- Lines end with `\n` and never contain quotes, backslashes, or commas inside a field.
- A file only ever ends after a complete line.
- The tracker buffers lines in RAM and writes them every 10 s, and at once after a line marked urgent below, so a power cut loses at most 10 s of routine lines and never an urgent one.

## Common fields

Every line starts with five fields, followed by the fields of its kind.

| # | Field | Meaning |
| --- | --- | --- |
| 1 | `boot_id` | 8 lowercase hex digits, random at every boot; groups the lines of one boot |
| 2 | `ms` | Milliseconds since boot (monotonic) |
| 3 | `utc` | GNSS UTC time in seconds of the last valid fix, or `0` before the first fix of this boot |
| 4 | `utc_age_ms` | Milliseconds between that fix arriving and this line, or `0` without a fix |
| 5 | `kind` | One of the kinds below |

The UTC time of a line is `utc + utc_age_ms / 1000`, which aligns tracker and command-post clocks for latency measurements.

## Kinds

Names in capitals are the spec's message types (`STATUS`, `SOS`, `MAN_DOWN`, `EVENT_ACK`, `COMMAND`, `COMMAND_ACK`, or `UNKNOWN`) and state names.

| Kind | Fields after `kind` | Urgent | Written when |
| --- | --- | --- | --- |
| `boot` | `reset_reason`, `fw_version`, `dev_id`, `key_ver`, `relay` (0 or 1), `can_transmit` (0 or 1) | Yes | At boot, after the stored state is read |
| `state_error` | `status`: `unreadable`, `newer_key`, or `write_failed` | Yes | The stored security state cannot be used, so the tracker transmits nothing |
| `state` | `row` (`S1` to `S6`, `M1` to `M18`), `machine` (`sos` or `man_down`), `from`, `to` | Yes, except the retry rows `S3` and `M12` | A row of the state tables in spec section 9.1 fires |
| `fault` | `imu`, `raised` (1 raised, 0 cleared), the man-down state | Yes | The IMU fault changes during a countdown or an alarm (in monitoring it is row `M2` or `M18`) |
| `motion` | `moving` (0 or 1) | No | The motion mode changes |
| `fix` | `valid` (0 or 1), `fix_time` (0 when not valid), `lat_e7`, `lon_e7`, `speed_cms`, `hdop_x10`, `sats` | No | The fix becomes valid or invalid, and every 10 s while it stays the same |
| `bat` | `battery_mv`, `low` (0 or 1) | No | Every battery reading (every 10 s) |
| `tx` | `type`, `counter`, `logical_id` (event ID or `cmd_id`, else 0), `attempt`, `len`, `result` (`ok`, `busy`, or `error`) | For `SOS`, `MAN_DOWN`, and `COMMAND_ACK` | The radio finished one of this tracker's own packets; `busy` means channel activity detection found the channel busy and the packet was not sent |
| `relay` | `type`, `src`, `dst`, `counter`, `hop_count` of the copy sent, `result` | No | The radio finished a relayed copy |
| `tx_blocked` | `type` | Yes | A packet was dropped because no counter could be reserved |
| `rx` | `type`, `src`, `dst`, `counter`, `hop_count`, `last_hop`, `rssi_dbm_x10`, `snr_db_x4`, `result` | No | Every packet received; header fields are 0 if the packet is shorter than a header, and only trustworthy when `result` is not a reject |
| `event_ack` | `event_type`, `event_id`, `matched` (0 or 1) | Yes | An authenticated `EVENT_ACK` for this tracker arrived |
| `md_orientation` | `threshold_deg`, `pre_valid`, `post_valid`, `passed`, `pre_x_mg`, `pre_y_mg`, `pre_z_mg`, `post_x_mg`, `post_y_mg`, `post_z_mg` | Yes | The experimental man-down bench build checked the angle between the two gravity averages |
| `cmd` | `cmd_id`, `attempt`, `ack_result` (0 new, 1 duplicate), `new` (0 or 1) | Yes | An authenticated `COMMAND` for this tracker arrived |

`rx` results:

- `accepted`: for this tracker, authenticated, and acted on.
- A reject reason of spec section 3.4: `truncated`, `trailing_bytes`, `unsupported_version`, `unknown_type`, `reserved_bits`, `hop_fields`, `wrong_network`, `sender_or_direction`, `duplicate`, `stale`, `auth_failed`, or `body_invalid`.
- `persist_failed`: valid, but the replay window could not be saved, so the packet was not acted on.
- `state_error`: the stored state is unusable, so nothing is accepted.
- `relay_only_drop`: heard directly from the command post while the bench forces relay-only mode.
- For packets addressed to someone else, the relay verdict of spec section 5: `relay` (queued for relaying), `relay_off` (relaying disabled or not allowed to transmit), `relay_queue_full`, `header_invalid`, `not_relayable` (own, broadcast, or addressed to this tracker), `hop_limit`, `seen`, or `rate_limited`.

## Example

```text
#fl-tracker-log,1
5eed0001,0,0,0,boot,poweron,0.3.0,2,1,1,1
5eed0001,170000,1794787370,0,state,S1,sos,SOS_IDLE,SOS_ACTIVE
5eed0001,170000,1794787370,0,tx,SOS,8,1,1,42,ok
5eed0001,173000,1794787373,0,rx,EVENT_ACK,0,2,1,0,0,-700,20,accepted
5eed0001,173000,1794787373,0,event_ack,SOS,1,1
```

## Changing the format

A change that adds, removes, or reorders a field increments the version in the header line, and the loader keeps reading every earlier version that field logs may still hold.
Regenerate the sample with `cmake --build build/host-tests --target tracker_log_sample` and update this page and the loader in the same change.
