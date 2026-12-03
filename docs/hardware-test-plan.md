# Hardware test plan

This plan covers one field session that demonstrates the working system for the project video and produces a small set of measured results for the project report.
The team records the video; this plan only says what to demonstrate and what to measure.
There is no backup date, so the plan front-loads the essential features and measurements, rehearses everything indoors the day before, and names a fallback for each likely failure.

## What the session delivers

### Features demonstrated

| # | Feature | What is demonstrated |
| --- | --- | --- |
| F1 | Off-grid command post | The Pi and gateway powered in the field, the laptop joining the Pi's hotspot, signing in, and the offline basemap loading with no internet |
| F2 | Live team picture | Both trackers on the map with trails, GNSS fix, battery voltage, and last-seen time updating as the walker moves |
| F3 | SOS | A held SOS button, the alert on the dashboard, the acknowledgment on the tracker, and the wearer clearing it ("I am OK") |
| F4 | Messages | The operator sends a message, the tracker beeps and shows it, and the dashboard marks it acknowledged |
| F5 | Geofence | The operator draws a geofence on the map, and alerts appear as the walker enters and leaves it |
| F6 | Relay | A tracker hidden from the gateway behind an obstacle stays live on the dashboard through a teammate's tracker, and its SOS and a message get through |
| F7 | Man-down | A fall followed by stillness starts the countdown; one countdown is cancelled by the wearer, another runs out and raises the alert |

### Experiments for the report

| # | Metric | Criterion | Sample |
| --- | --- | --- | --- |
| E1 | Packet delivery against distance | ≥ 90% delivered at 300 m line of sight | 4 distance bands, about 60 packets each |
| E2 | SOS round trip, press to acknowledgment on the tracker | Median < 3 s direct, < 6 s relayed | 10 direct trials, 10 relayed trials |
| E3 | Relay delivery from a tracker out of direct range | ≥ 90% delivered | 5 minutes, about 30 packets |
| E4 | Position accuracy against a phone GPS reference | Median error ≤ 5 m | 6 points × 2 trackers |
| E5 | Man-down detection | ≥ 9 of 10 falls detected, ≤ 1 false alert in 20 activities | 10 bag drops, 20 activities |
| E6 | Battery life, estimated from average current | ≥ 12 hours | 1 tracker, 10 minutes of current, measured during the rehearsal |

Not covered: the Meshtastic comparison, a full overnight battery run (optional, see [E6](#e6-battery-life-during-the-rehearsal)), and flash encryption.

## People and roles

| Role | Does |
| --- | --- |
| Operator | Stays at the command post: runs the Pi and laptop, sends messages, draws the geofence, keeps the session sheet, and does the bag drops |
| Walker | Carries the trackers and the reference phone, presses the buttons, and performs the activities |

Keep a phone call open between the two whenever the walker is away from the command post.

## Equipment

| Item | Quantity |
| --- | --- |
| Heltec Wireless Tracker V2, provisioned, with LoRa and GNSS antennas | 2 |
| Team LiPo pack per tracker, plus one charged spare | 3 |
| Heltec WiFi LoRa 32 V4 gateway with antenna, and a tripod or pole to hold it about 1.5 m high | 1 |
| Raspberry Pi 5 with the command-post install and its RTC cell | 1 |
| Power station or battery able to run the Pi and gateway for 6 hours | 1 |
| Laptop, charged | 1 |
| Phone with a GPS logging app for the reference positions | 1 |
| Stand or pole to hold the relay tracker at chest height | 1 |
| Padded bag sized for one tracker, and a foam mat | 1 each |
| Stakes or chalk, and a measuring wheel or the phone's map for distances | 1 set |
| USB cables for every board, and a USB hub | 1 set |
| Power profiler or logging ammeter, for the rehearsal | 1 |
| Metal tin (relay fallback) | 1 |

## Before the session

### Choose the site (any day before, 1 hour on foot)

The site needs four things within walking distance:

1. A command-post spot with room for the Pi, gateway tripod, and laptop.
2. A straight line-of-sight path of at least 400 m from it.
3. A building, hill, or dense tree line that blocks the direct path to a "far spot", and a "relay spot" with line of sight to both the far spot and the command post.
4. Six points with open sky for the position test, and a patch of grass for the man-down test.

Note all of these on a map, and write the distances to the 100, 200, 300, and 400 m markers.

### Prepare the tooling

1. **Session sheet**: one CSV per experiment, with the columns listed under each experiment, kept in `analysis/templates/`.
2. **Analysis script**: one script in `analysis/` that reads the tracker logs, a copy of the Pi database, and the session sheets, and prints every result in the [results table](#results-for-the-report).
   Run it on the rehearsal data before the session.

### Rehearse indoors (the day before, about 3 hours)

The rehearsal must prove that the whole chain works and that the data needed for every result is captured, because nothing can be repeated later.

1. Charge all packs, flash the bench image on both trackers, and confirm each is provisioned.
   The bench image is needed because the field image cannot dump its log over USB; it behaves the same otherwise ([decision 0042](decisions/0042-bench-build-and-gate.md)).
2. Run the full system for 30 minutes and go through every feature F1 to F7 once, in the session order.
3. Do two SOS trials and two bag drops onto the mat.
4. Do the battery measurement in [E6](#e6-battery-life-during-the-rehearsal).
5. Transfer and store the rehearsal data by following [Data transfer and storage](#data-transfer-and-storage) with the folder name `rehearsal`, and run the analysis script on it; every metric must produce a number.
6. Clear the trackers' logs as in [After the rehearsal only](#after-the-rehearsal-only-clear-the-tracker-logs), so the session's logs start clean.
7. Sync the Pi's clock to network time while it still has internet, and confirm the RTC keeps it.
8. Charge every pack to full again overnight.

## The session

The session takes just under 4 hours plus breaks.
Blocks are in priority order: if time runs out, the later blocks are the ones lost.

| Block | Time | Demonstrates | Measures |
| --- | --- | --- | --- |
| [1. Setup](#block-1-setup-45-min) | 45 min | F1, F2 | |
| [2. SOS and messages](#block-2-sos-and-messages-30-min) | 30 min | F3, F4 | E2 direct |
| [3. Walk-out](#block-3-walk-out-45-min) | 45 min | F2, F5 | E1, E4 |
| [4. Relay](#block-4-relay-35-min) | 35 min | F6 | E3, E2 relayed |
| [5. Man-down](#block-5-man-down-45-min) | 45 min | F7 | E5 |
| [6. Wrap up](#block-6-wrap-up-30-min) | 30 min | | Data for all |

Write each block's start and end time on the sheet.

### Block 1: Setup (45 min)

1. Set up the gateway on its tripod, the Pi, and the power station at the command post; fit every antenna before powering a board.
2. **F1**: the laptop joins the hotspot, signs in, and shows the basemap and "Gateway connected" with no internet.
3. Power both trackers and wait until each shows a valid fix on the dashboard.
4. Check that the dashboard shows no clock-skew warning ([decision 0017](decisions/0017-network-and-time.md)).
5. **F2**: both trackers on the map with fix and battery shown.

If a tracker will not get a fix or appear, swap its pack, then reboot it; if it still fails, see [If something goes wrong](#if-something-goes-wrong).

### Block 2: SOS and messages (30 min)

**F3 and E2 direct.**

1. The walker, a few meters from the gateway, holds SOS on a tracker until it confirms the SOS.
2. Wait for the alert on the dashboard and the acknowledgment on the tracker, then clear it by holding the user button for 3 s ([decision 0006](decisions/0006-tracker-interaction.md)).
3. Wait 30 s, then repeat, for 10 trials, 5 on each tracker.
4. The operator writes each trial's tracker and time on the sheet.

**F4.**
Send one message from the dashboard to each tracker, and check that each tracker shows it and the dashboard marks it acknowledged.

### Block 3: Walk-out (45 min)

**F5, before leaving**: the operator draws a geofence around one stretch of the route and saves it.

**E4 position accuracy.**

1. The walker carries both trackers at chest height along the route, stopping on each of the six points for 90 s.
2. On each point, the walker logs the phone's position for the same 90 s, holding it just above the trackers.
3. The operator writes each point's arrival and departure time.

**F5 geofence**: the route crosses the geofence, and the dashboard raises the enter and exit alerts.

**E1 packet delivery against distance.**

1. The walker walks the line-of-sight path to the 100, 200, 300, and 400 m markers in turn.
2. At each marker, the walker paces slowly back and forth within 10 m of it for 5 minutes, so the trackers stay in moving mode and report every 10 s.
3. The operator writes each band's start and end time.

### Block 4: Relay (35 min)

**F6 relay and E3 relay delivery.**

1. One tracker is the far tracker and the other the relay; the walker carries both, with the relay tracker switched off.
2. The walker takes the far tracker to the far spot and paces there for 2 minutes.
3. The operator confirms the dashboard received nothing from it in that time; if it did, the walker moves further behind the obstacle and repeats.
4. The walker places the relay tracker on its stand at the relay spot, switches it on, and returns to the far spot.
5. The walker paces at the far spot for 5 minutes while the dashboard shows the far tracker live.
   Pacing keeps the tracker in moving mode, where it reports every 10 s instead of every 60 s, so 5 minutes gives about 30 packets.

If no obstacle blocks the direct path, put the far tracker in the metal tin with its antenna attached, and note it on the sheet.

**E2 relayed.**
After the 5 minutes, the walker presses SOS on the far tracker 10 times, telling the operator each time, clearing each after its acknowledgment and waiting 30 s between trials.
Then the operator sends one message to the far tracker, which completes F6.
The walker collects the relay tracker on the way back.

### Block 5: Man-down (45 min)

The falls and the activities run at the same time near the command post, one tracker each, so that each tracker's alerts belong to one kind of trial.
Nobody cancels a countdown during the scored trials.

**E5 falls**: the operator does 10 bag drops with one tracker.

1. Put the tracker in the padded bag and drop it from waist height onto the mat so it lands on its side.
2. Leave it untouched for 90 s: the detector needs 30 s of stillness, then a 15 s countdown.
3. Write the drop time on the sheet and whether the man-down alert appeared, then clear the alarm with a 3 s hold of the user button and wait 30 s.

**E5 activities**: the walker wears the other tracker in its normal carrying position and does 20 activities in mixed order, 5 each of:

- Sit down on the ground and stay seated for 60 s.
- Kneel and stay kneeling for 60 s.
- Run 20 m, then walk and stand normally for 60 s.
- Jump in place, then stand normally for 60 s.

The walker does not touch the buttons during these trials, since a short press cancels a countdown.
The walker notes each activity's start time on the phone, with any countdown buzzer heard, and copies it to the sheet afterwards.

**F7 man-down demo**, after the scored trials:

1. Drop the bag; when the countdown starts on the tracker, cancel it with a short press of the user button.
2. Drop it again and let the countdown run out, so the tracker raises the alarm and the dashboard shows the alert, then clear it.

### Block 6: Wrap up (30 min)

1. Repeat any feature that did not work as expected while everything still runs.
2. Check that every session sheet is filled in.
3. Shut everything down as in [Step 1 of Data transfer and storage](#step-1-at-the-end-of-the-session-5-min).

## How each result is computed

### E1: Packet delivery against distance

Delivery in a band is the number of each tracker's `STATUS` packets received by the Pi with `hop_count` 0, divided by the number the tracker sent (`tx` lines with result `ok` in its log) in that band's time window.
Counting only direct receptions keeps copies relayed by the other tracker out of the figure.
The report plots delivery against distance and states whether the 300 m band reaches 90%.

**Sheet**: `band_m`, `start_utc`, `end_utc`, `notes`.

### E2: SOS round trip

The round trip runs from the start of the SOS hold to the acknowledgment arriving at the tracker, so it includes the 1.5 s hold ([decision 0005](decisions/0005-retry-timing.md)).
Both ends come from the tracker's own log on one monotonic clock, so no clock synchronization is needed:

- The start is the `ms` of the SOS `state` line (row `S1`, written when the hold completes) minus 1,500 ms.
- The end is the `ms` of the matching `event_ack` line with `matched` 1.

The round trip covers the path to the command post and back, so it is a conservative stand-in for the time until the operator is alerted.
From the Pi's own clock, the report adds the time from the SOS reaching the Pi (`first_received_at_ms` in `urgent_events`) to the alert being raised (`raised_at_ms` in `alerts`); the dashboard shows a raised alert within the API's 500 ms change poll.
A relayed trial counts only if its `urgent_events` and `packets` rows show `hop_count` 1.
The report gives the median and the range for each path.

**Sheet**: `trial`, `tracker`, `path` (direct or relayed), `approx_utc`, `notes`.

### E3: Relay delivery

Delivery is the far tracker's unique `STATUS` counters received by the Pi, divided by its `tx` lines with result `ok`, over the 5 minute window.
With about 30 packets, each lost packet moves the result by about 3 points, so meeting 90% allows at most 3 losses; the report states the count alongside the percentage.
The run counts only if none of the far tracker's packets in that window reached the Pi with `hop_count` 0, which proves it was out of direct range.

**Sheet**: `phase` (range check or relay run), `start_utc`, `end_utc`, `obstacle`, `notes`.

### E4: Position accuracy

A tracker's position at a point is the median of its `fix` lines over the last 60 s of the stop, and the reference is the mean of the phone's positions over the same stop.
The error is the distance between them.
The report gives the median error per tracker and over all 12 measurements, and states the limit that the phone's own accuracy, usually 3 to 5 m, puts on this comparison.

**Sheet**: `point`, `arrive_utc`, `leave_utc`, `notes`.

### E5: Man-down detection

A fall is detected if a `MAN_DOWN` alert for that tracker appears in the Pi's `alerts` table within 120 s of the drop.
A false alert is a `MAN_DOWN` alert during an activity.
The tracker log's `state` lines show how far each trial went through the detector (impact, stillness, countdown), which explains each miss and each false alert in the report.

**Sheet**: `trial`, `label` (fall, sit, kneel, run, or jump), `start_utc`, `countdown_heard`, `alert`, `notes`.

### E6: Battery life (during the rehearsal)

1. Put a fully charged tracker on its pack with the power profiler, in ammeter mode, on the battery lead.
2. Send `mode load` on its console, which adds a packet every 10 s like a moving tracker, and record the average current for 10 minutes ([decision 0026](decisions/0026-lipo-pack.md)).
3. The estimated runtime is the pack's rated capacity divided by the average current, with the capacity and its source stated in the report.

Optional: the night after the session, run one tracker on a full pack until it stops, and report the time to its last packet at the Pi next to the estimate.

## Data transfer and storage

The session's data ends up in four places:

| Data | Where it is after the session | How it gets to the laptop |
| --- | --- | --- |
| Tracker logs: every packet sent and received, every fix, every SOS and man-down step | Each tracker's flash memory | [Step 3](#step-3-copy-each-trackers-log-5-min-per-tracker), over USB |
| Command-post records: every packet received, every alert, every message delivery | The Pi's database, `/var/lib/fireteam-link/fireteam.db` | [Step 4](#step-4-copy-the-pis-database-10-min), over Ethernet |
| Session sheets | The laptop | [Step 5](#step-5-collect-the-sheets-and-the-gps-log-5-min) |
| Reference GPS log | The walker's phone | [Step 5](#step-5-collect-the-sheets-and-the-gps-log-5-min) |

None of it is lost when the boards are switched off: the tracker logs stay in flash, and the Pi writes every change to disk as it happens.
So at the field you only shut things down safely (Step 1), and the copying happens at home the same evening (Steps 2 to 8).

### What you need at home

- The laptop with the repository cloned and the command-post environment installed (`uv sync --directory commandpost`), as for the rehearsal.
- A USB cable for the trackers.
- An Ethernet cable and a free port on your home router: the Pi accepts SSH only on its Ethernet port, not on its hotspot ([deploy/network](../deploy/network/README.md)).
- The Pi's login user name and password, set when its SD card was prepared.

### Step 1: At the end of the session (5 min)

Do this at the field, after Block 6's other steps.

1. **Let the trackers finish writing.**
   Wait 15 s after the last button press.
   A tracker writes its log to flash every 10 s, so this makes sure the last lines are saved.
2. **Switch off both trackers** by disconnecting their packs.
   Their logs stay in flash until you copy them.
3. **Stop the GPS logging app** on the phone and save the recording.
4. **Shut down the Pi**: press its power button once, wait until its LED stops blinking and the fan stops, then disconnect its power and the gateway.
   If the button does nothing, unplugging the power is also safe for the data.
5. **Save the session sheets** on the laptop.

Until Step 3 is done, never type `log clear` on a tracker, never flash it, and never leave it switched on for hours: each of these erases or overwrites part of its log.

### Step 2: Create a folder for the session (1 min)

Keep the session's data together in one folder outside the repository, because it contains locations.
On the laptop, open a terminal and run (use the session's date):

```sh
mkdir -p ~/fireteam-field/2026-12-10
```

Every command below writes into this folder; replace `2026-12-10` with your date each time.
For the rehearsal, use `~/fireteam-field/rehearsal` instead.

### Step 3: Copy each tracker's log (5 min per tracker)

Do these steps once for each tracker, one tracker at a time.

1. **Find the tracker's port.**
   With the tracker unplugged, run `ls /dev/cu.usbmodem*` and note what is listed (maybe nothing).
   Plug the tracker into the laptop with the USB cable; it starts from USB power even with its pack disconnected.
   Run `ls /dev/cu.usbmodem*` again: the new entry, for example `/dev/cu.usbmodem1101`, is the tracker's port.
2. **Copy the log.**
   From the repository root, run the command below, replacing `PORT` with the port from step 1, `t1` with `t2` for the second tracker, and `NAME` with your name:

   ```sh
   uv run --project commandpost python tools/bench/tracker_log.py \
     --tracker PORT --out ~/fireteam-field/2026-12-10/t1 --operator NAME --dry-run
   ```

   The script asks the tracker for every log file and writes each one into the folder given with `--out`.
   `--dry-run` only prints the check's result, so nothing is written into the repository.
3. **Check it worked.**
   The script prints a line like `14203 lines in 3 files copied to /Users/.../t1`, and the printed result has an empty `errors` list.
   Run `ls ~/fireteam-field/2026-12-10/t1`: it lists files named like `L0001.CSV`.
   If the script stops with an error, unplug the tracker, plug it in again, and repeat from step 1; the log stays on the tracker until it is cleared.
4. **Unplug the tracker**, and repeat for the other tracker.

### Step 4: Copy the Pi's database (10 min)

1. **Connect the Pi to the router** with the Ethernet cable, power it on, and wait 2 minutes for it to start.
2. **Find the Pi's address.**
   Try its host name first: `ping -c 1 HOSTNAME.local`, where `HOSTNAME` is the name set on its SD card (for example `raspberrypi`).
   If that answers, the address is `HOSTNAME.local`.
   If not, open your router's admin page, find the Raspberry Pi in its list of connected devices, and use the IP address shown there.
3. **Log in once to check access**: `ssh USER@ADDRESS`, with the Pi's user name and the address from step 2.
   Answer `yes` if asked to trust the host, enter the password, then type `exit`.
4. **Stop the Fireteam services**:

   ```sh
   ssh USER@ADDRESS 'sudo systemctl stop fireteam.target'
   ```

   The Pi started them again when it powered on.
   Stopping them makes sure the database is fully written to its files and nothing changes while you copy it.
5. **Copy the database**:

   ```sh
   scp 'USER@ADDRESS:/var/lib/fireteam-link/fireteam.db*' ~/fireteam-field/2026-12-10/
   ```

   The `*` also copies a `fireteam.db-wal` file if one exists; it holds the latest changes and must stay next to `fireteam.db`.
   If `scp` reports "Permission denied", copy it through your home folder on the Pi instead:

   ```sh
   ssh USER@ADDRESS 'sudo cp /var/lib/fireteam-link/fireteam.db* ~/ && sudo chown $USER ~/fireteam.db*'
   scp 'USER@ADDRESS:~/fireteam.db*' ~/fireteam-field/2026-12-10/
   ```

6. **Check the copy** on the laptop:

   ```sh
   sqlite3 ~/fireteam-field/2026-12-10/fireteam.db \
     "SELECT type, count(*) FROM packets GROUP BY type; SELECT kind, count(*) FROM alerts GROUP BY kind;"
   ```

   You should see hundreds of `STATUS` packets, a few dozen `SOS` and `MAN_DOWN` packets, and `sos`, `man_down`, `geofence_enter`, and `geofence_exit` alerts.
   An error or empty output means the copy is incomplete: repeat step 5.
7. **Shut the Pi down**: `ssh USER@ADDRESS 'sudo shutdown -h now'`.

### Step 5: Collect the sheets and the GPS log (5 min)

1. Copy the filled session sheets (one CSV per experiment) into `~/fireteam-field/2026-12-10/sheets/`.
2. In the GPS logging app, export the session's recording as a GPX file, send it to the laptop (for example by AirDrop or email to yourself), and save it as `~/fireteam-field/2026-12-10/gps.gpx`.
3. If anyone took handwritten notes, photograph them into the same folder.

### Step 6: Check the folder (2 min)

Run `ls -R ~/fireteam-field/2026-12-10`; the folder should hold:

```text
t1/L0001.CSV ...     the first tracker's log files
t2/L0001.CSV ...     the second tracker's log files
fireteam.db          the Pi's database (and fireteam.db-wal, if there was one)
sheets/              the session sheets
gps.gpx              the reference GPS log
```

If anything is missing, go back to its step now, while the trackers and the Pi still hold the originals.

### Step 7: Seal and back up the folder (3 min)

1. **Record a checksum of every file**, so you can later prove a copy is identical to the original:

   ```sh
   cd ~/fireteam-field/2026-12-10
   find . -type f ! -name SHA256SUMS -exec shasum -a 256 {} + > SHA256SUMS
   ```

2. **Copy the whole folder** to the team's shared storage, for example a shared drive.
3. **Check the copy**: in the copied folder, run `shasum -a 256 -c SHA256SUMS`; every line must end in `OK`.

Keep this folder out of the repository: the logs, the database, and the GPS log contain locations.

### Step 8: Run the analysis (5 min)

1. Run the analysis script on `~/fireteam-field/2026-12-10`.
2. Add its per-trial results, which contain no coordinates, and the `SHA256SUMS` file to the repository with the report, so every number in the report can be traced to the stored data.

Only after this succeeds may the trackers' logs be cleared.

### After the rehearsal only: clear the tracker logs

After Steps 2 to 8 have worked on the rehearsal data, clear both trackers' logs so the session's logs start clean.
For each tracker:

1. Plug it in and find its port as in Step 3.
2. From the repository's `firmware/` folder, with ESP-IDF set up, open its console:

   ```sh
   idf.py -C tracker -B tracker/build-bench -p PORT monitor
   ```

   Opening the console restarts the tracker, which is harmless.
3. At the `fl>` prompt, type `log clear` and press Enter.
4. Type `log ls`: it should list at most one small file, which the tracker started after the restart.
5. Leave the console with Ctrl+].

## If something goes wrong

| Problem | What to do |
| --- | --- |
| A tracker dies or will not start | Swap in the spare pack; if the board itself has failed, continue with one tracker, skip Block 4 (relay), and run the falls and activities of Block 5 one after the other |
| The gateway or Pi fails | Reboot it; check `systemctl --failed` on the Pi; the trackers keep retrying urgent events, so nothing is lost while it restarts |
| No obstacle blocks the direct path | Use the metal tin on the far tracker, and say so in the report |
| Rain | Bag the trackers in thin plastic, which does not block LoRa or GNSS, and keep the Pi and laptop under cover |
| Running out of time or light | Cut the activities to 3 of each kind first, keeping the falls and the man-down demo |

## Results for the report

| Metric | Criterion | Sample | Result | Met |
| --- | --- | --- | --- | --- |
| Packet delivery at 300 m line of sight | ≥ 90% | About 60 packets per band | | |
| SOS round trip, direct | Median < 3 s | 10 trials | | |
| SOS round trip, relayed | Median < 6 s | 10 trials | | |
| Relay delivery | ≥ 90% | About 30 packets | | |
| Position accuracy | Median error ≤ 5 m | 12 measurements | | |
| Man-down falls detected | ≥ 9 of 10 | 10 drops | | |
| Man-down false alerts | ≤ 1 | 20 activities | | |
| Estimated battery life | ≥ 12 hours | 1 tracker | | |
