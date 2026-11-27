# Phase 2 bench checks

These scripts run the Phase 2 hardware checks and record each result as a JSON file in [`docs/test-reports/bench/phase-2/`](../../docs/test-reports/bench/phase-2/).
Every result holds the raw measurements, the boards, the firmware commit, the criteria, and the verdict ([decision 0031](../../docs/decisions/0031-bench-scripts.md)).
`tools/test-report/run.sh 2` judges every result again from its raw measurements, so a mistyped verdict cannot reach the gate report.

## Setup

1. Flash the bring-up firmware to both boards, following [`firmware/CLAUDE.md`](../../firmware/CLAUDE.md).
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

## Checks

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

## The tracker's bench console

The tracker's USB port carries a console with the prompt `fl>`.
Every answer is a record: one line starting with `@` followed by a JSON object whose `"t"` field names it.
Open it with `idf.py -C tracker -p PORT monitor` from `firmware/`, or any serial terminal at 115200 baud.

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
| `mode <load\|echo\|idle>` | `load` is the field load and the boot default; `echo` sends back every packet received; `idle` only receives |
| `inputs` | Button event counts since boot |
| `health` | One health record ([decision 0030](../../docs/decisions/0030-health.md)) |

The gateway has no console on its USB port: its records arrive inside `LOG` frames, and the scripts read them with `fireteam_link.bench.link.GatewayLink`.

## Checking recorded results

```sh
cd commandpost
uv run python -m fireteam_link.bench.verify gnss imu radio_p2p
```

Exit status `0` means every named result exists and passes, `77` that one has not been recorded yet, and `1` that one fails or its recorded verdict does not match its measurements.
