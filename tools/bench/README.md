# Bench checks

These scripts run the hardware checks of Phase 2 and Phase 3 and record each result as a JSON file in [`docs/test-reports/bench/phase-2/`](../../docs/test-reports/bench/phase-2/) or [`docs/test-reports/bench/phase-3/`](../../docs/test-reports/bench/phase-3/).
Every result holds the raw measurements, the boards, the firmware commit, the criteria, and the verdict ([decision 0031](../../docs/decisions/0031-bench-scripts.md)).
`tools/test-report/run.sh <phase>` judges every result again from its raw measurements, so a mistyped verdict cannot reach the gate report.

## Setup

1. Flash the tracker's bench image and the gateway firmware, following [`firmware/CLAUDE.md`](../../firmware/CLAUDE.md).
   The bench console exists only in the tracker's bench image (`sdkconfig.bench`), never in the field image.
   For a V4.2 gateway, select "V4.2 (GC1109 front end)" under "Fireteam Link gateway" in `idf.py -C gateway menuconfig` first ([decision 0021](../../docs/decisions/0021-pin-assignments.md)).
2. Fit both antennas before powering either board.
3. Install the command-post environment once: `uv sync --directory commandpost`.
4. Find the serial ports with `ls /dev/cu.usbmodem*` on macOS or `ls /dev/ttyACM*` on Linux.

Run every script from the repository root as:

```sh
uv run --project commandpost python tools/bench/<script>.py <arguments>
```

Every script needs `--operator <name>`; add `--notes "<text>"` for anything a reader should know, and `--dry-run` to print the result instead of saving it.
A script exits `0` when its check passes and `1` when it fails, and saves the result either way.
Commit the result files with the pull request that reports them.

## Phase 2 checks

| Script | Requirement | Boards | What you do |
| --- | --- | --- | --- |
| `gnss.py --tracker PORT` | P2-R01 | Tracker | Outdoors under open sky for five cold starts and a position, then indoors when asked; have a phone's coordinates ready |
| `imu.py --tracker PORT` | P2-R02 | Tracker | Hold the board still in six orientations, then unplug and replug the IMU's SDA wire |
| `record.py lipo` | P2-R03 | Tracker, pack, multimeter, USB power meter | Answer the questions while doing the checks in [the wiring document](../../docs/hardware/tracker-wiring.md#battery) |
| `battery.py --tracker PORT` | P2-R04 | Tracker, bench supply, multimeter | Three supply voltages on the battery input (for example 3.4, 3.8, and 4.2 V), then the pack |
| `battery_life.py log` and `finish` | P2-R05 | Two trackers, gateway, power profiler | See the script's help: log until both trackers stop, then measure the average current |
| `inputs.py --tracker PORT` | P2-R06 | Tracker, a listener | 20 presses of each button, then a listener names each buzzer pattern without looking |
| `radio_p2p.py --tracker PORT --gateway PORT` | P2-R07 | Both, 5 to 10 m apart, power meter or SDR | Wait for 100 packets each way, then type in the conducted power of each board |
| `gateway_loopback.py --gateway PORT` | P2-R08 | Both; tracker in `mode echo` | Wait for 1000 frames, then unplug and replug the gateway's USB when asked |
| `record.py wiring_rebuild` | P2-R09 | A teammate's rebuilt tracker | Answer the questions after the rebuild and its smoke test |
| `full_run.py --tracker PORT --gateway PORT --on-battery` | P2-G1 | Both; tracker on its pack | 30 minutes; press the buttons now and then |
| `smoke.py --tracker PORT --gateway PORT` | P2-G2 | Both | 5 minutes; rerun by later gates whenever firmware changes |

For the full-phase run the tracker must run on its pack while its console stays connected.
Use a USB data cable with the power line cut (sold as a "USB charge blocker"), so the console works and the pack does not charge.

Measure conducted power through a fixed attenuator of at least 30 dB into an RF power meter, or a calibrated SDR if no meter is available.
Send packets with `radio send 20 1000` on the tracker console while measuring, and note the meter's tolerance; the check needs 20 dBm within it ([decision 0028](../../docs/decisions/0028-radio.md)).

## Phase 3 checks

The Phase 3 checks need provisioned trackers: each tracker carries its own key from [`deploy/provisioning/`](../../deploy/provisioning/README.md), never the public vector keys, and the scripts that talk over the air read the keys from the Pi's keystore (`--keystore`, default `/etc/fireteam-link/keystore.json`) with `--net-id <id>`.
The gateway plays the command post's part: the scripts decode every uplink with the Phase 1 reference, acknowledge SOS and MAN_DOWN, and seal the commands ([decision 0042](../../docs/decisions/0042-bench-build-and-gate.md)).

| Script | Requirement | Boards | What you do |
| --- | --- | --- | --- |
| `crypto_vectors.py --tracker PORT` | P3-R01 | A tracker running the crypto vector app (`common/test_apps/crypto_vectors`) | Nothing; the script sends every vector and compares the answers ([decision 0035](../../docs/decisions/0035-aes-gcm-mbedtls.md)) |
| `reboot_persistence.py --tracker PORT --gateway PORT --net-id ID` | P3-R09 | Tracker, gateway | About an hour; the script reboots the tracker 20 times and replays a command after each ([decision 0037](../../docs/decisions/0037-fl-state-partition.md)) |
| `tracker_log.py --tracker PORT --out DIR` | P3-R10 | A tracker after some traffic | Nothing; the log files are copied into `DIR` and loaded ([decision 0041](../../docs/decisions/0041-littlefs-log.md)) |
| `phase3_gate.py --tracker PORT --tracker PORT --tracker PORT --gateway PORT --net-id ID --logs DIR` | P3-G1 | Three trackers, gateway, all still on the bench | One hour; the last tracker named is relay-only, and every event is scripted |
| `smoke.py --tracker PORT --gateway PORT --phase3` | P3-G2 | Tracker (bench image), gateway | 5 minutes on the Phase 3 firmware |

`phase3_gate.py` keeps every tracker's log in `--logs`; commit them with the result only if the pull request needs them, as they can be large.

## The tracker's bench console

The tracker's USB port carries a console with the prompt `fl>`.
Every answer is a record: one line starting with `@` followed by a JSON object whose `"t"` field names it.
Open it with `idf.py -C tracker -B tracker/build-bench -p PORT monitor` from `firmware/`, or any serial terminal at 115200 baud.

| Command | Answer |
| --- | --- |
| `stream <gnss\|imu\|bat\|radio\|inputs\|health> <on\|off>` | Turns a stream of records on or off; `radio`, `inputs`, and `health` are on at boot |
| `gnss` | One `gnss` record: fix, time, position, speed, HDOP, satellites, parser error counts |
| `gnss types` | Sentence types received since boot, with counts |
| `gnss restart <off_s>` | Switches `Vext` off for `off_s` seconds, resets the receiver, and sends `gnss_ttff` at the first fix |
| `imu` | One `imu` record: acceleration in mg, rotation in mdps, temperature, fault and error counts |
| `bat` | Measures now: `pin_mv`, `raw_mv`, corrected `mv`, `pct`, `low` |
| `bat cal <read_lo> <meter_lo> <read_hi> <meter_hi>` | The per-board correction from two `raw_mv` readings and the meter's values ([decision 0025](../../docs/decisions/0025-battery-reading.md)) |
| `buzz <sos\|message\|countdown\|error> [repeats]` | Plays a pattern |
| `radio dump` | The applied FL1 settings, the sync word registers read back, and the last measured airtime |
| `radio send <count> [interval_ms]` | Sends bench packets |
| `mode <load\|echo\|idle>` | Phase 2 bench traffic, sent only when no protocol packet waits: `load` sends the field load's bench packets, `echo` sends back every bench packet received, and `idle` (the boot default) sends none |
| `inputs` | Button event counts since boot |
| `health` | One health record ([decision 0030](../../docs/decisions/0030-health.md)) |
| `btn <sos\|user> <short\|hold>` | Injects a button event through the app task, like a real press |
| `imu set <ax> <ay> <az> [gx gy gz]` | Replaces live IMU samples with this one (mg and mdps) until `imu live` |
| `imu impact <mg>` | Injects one sample with this acceleration magnitude, then returns to the set sample |
| `imu fail` | Makes every IMU read fail until `imu live` |
| `imu live` | Returns to the real IMU |
| `relay_only <on\|off>` | Ignores downlinks heard directly, so they must arrive through a relay |
| `state` | One `state` record: identity, relay setting, SOS and man-down states, counters, windows, and `cmd_highest` |
| `log ls` | A `log_file` record per file with its size, then one `log_fs` record with the space used and the lines dropped since boot |
| `log dump` | Every log file as `log_line` records, then `log_end` |
| `log clear` | Deletes every log file |
| `log stream <on\|off>` | Echoes every new log line as a `log` record |
| `display test` | Colour bars and a border, to check the panel's offsets and orientation |
| `reboot` | Answers `ok`, then restarts the tracker |

The gateway has no console on its USB port: its records arrive inside `LOG` frames, and the scripts read them with `fireteam_link.bench.link.GatewayLink`.

## Checking recorded results

```sh
cd commandpost
uv run python -m fireteam_link.bench.verify gnss imu radio_p2p
```

Exit status `0` means every named result exists and passes, `77` that one has not been recorded yet, and `1` that one fails or its recorded verdict does not match its measurements.
