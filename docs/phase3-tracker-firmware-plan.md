# Phase 3 Plan: Tracker Firmware

This document plans the eleven milestones and the gate of Phase 3 in [`plan.md`](plan.md#phase-3-tracker-firmware).
It assumes Phase 2 is complete: the tracker drivers for GNSS, the MPU-6050, the battery, the buttons, and the buzzer work on the bench, the radio exchanges packets at the FL1 settings, the gateway bring-up firmware forwards frames to the Pi, the wiring document matches the pin configuration, and the LiPo pack met the battery milestones.
Phase 1 already fixed what goes on the wire and how the tracker behaves ([`protocol/spec.md`](../protocol/spec.md) and [decisions 0001 to 0020](decisions/README.md)).
This plan therefore decides only how the tracker firmware is built, structured, and tested so that it meets those contracts.

For each decision it states the decision, its source, why it was made, and how it serves the project's targets and metrics.
The work breakdown and the tests follow the decisions.
Each decision becomes a record in [`decisions/`](decisions/), numbered from 0032, after the Phase 2 records 0021 to 0031.

## Contents

1. [Targets and metrics](#1-targets-and-metrics)
2. [Decisions](#2-decisions)
3. [Work breakdown](#3-work-breakdown)
4. [Tests](#4-tests)

## 1. Targets and metrics

These are the targets the tracker firmware must serve.
The decisions in section 2 refer to them by name.

| Target | Metric | Source |
| --- | --- | --- |
| Alert latency | Median SOS-to-dashboard time under 3 s direct and under 6 s relayed | Proposal section 05; [decision 0005](decisions/0005-retry-timing.md) |
| Packet delivery | At least 90% at 300 m line of sight | Proposal section 05 |
| Relay effectiveness | At least 90% of packets delivered from a tracker beyond direct range | Proposal section 05 |
| Man-down detection | At least 90% of 20 simulated falls detected, at most 1 false alert in 40 normal activities | Proposal section 05; tuned in Phase 11 |
| Battery life | At least 12 h on the team's LiPo pack at normal update rates | Proposal section 05; measured in Phase 2 |
| Security | No nonce is ever reused, replayed or forged packets cause no reaction, keys never leave the device | [Decisions 0007 to 0011](decisions/README.md) |
| Conformance | The firmware produces and accepts exactly the bytes in the shared vectors and uses exactly the values in `constants.json` | [Decision 0001](decisions/0001-protocol-definition.md) |
| Measurability | Every Phase 12 target can be computed from tracker logs and command-post records | [`plan.md` Phase 12](plan.md#phase-12-field-evaluation) |

## 2. Decisions

| Number | Decision | Milestones it serves |
| --- | --- | --- |
| [T1](#t1-portable-core-with-injected-ports) | Portable core with injected ports | All |
| [T2](#t2-host-test-toolchain-and-traceability) | Host test toolchain and traceability | All, CI |
| [T3](#t3-generated-c-constants) | Generated C constants | Shared code, gate conformance |
| [T4](#t4-aes-gcm-through-mbed-tls-on-host-and-board) | AES-GCM through Mbed TLS on host and board | Shared code, status reports |
| [T5](#t5-one-radio-owner-with-a-priority-transmit-queue) | One radio owner with a priority transmit queue | Status, cadence, SOS, commands, relay |
| [T6](#t6-security-state-in-its-own-nvs-partition) | Security state in its own NVS partition | Restarts, SOS, commands |
| [T7](#t7-integer-man-down-detector-driven-by-sample-count) | Integer man-down detector driven by sample count | Man-down detector |
| [T8](#t8-state-machines-keyed-to-the-spec-table) | State machines keyed to the spec table | Cancel and expiry, SOS |
| [T9](#t9-relay-enabled-by-provisioning) | Relay enabled by provisioning | Relay |
| [T10](#t10-evaluation-log-in-littlefs) | Evaluation log in LittleFS | Local logs |
| [T11](#t11-bench-build-and-gate-harness) | Bench build and gate harness | Gate, bench checks |

### T1: Portable core with injected ports

#### T1 decision

- All protocol and behavior logic is plain C11 with no ESP-IDF, FreeRTOS, or RadioLib headers.
- Logic shared with the gateway lives in `firmware/common/`: the codec, AES-GCM, nonces, the replay window, framing, and constants.
- Tracker-only logic lives in a new `firmware/tracker/core/` component: the status scheduler, the SOS and man-down machines, the detector, command handling, relay, counter and ID reservation, and log record formatting.
- The core reaches the outside world only through small port interfaces: monotonic clock, random words, radio transmit, persistent storage, display, buzzer, and log sink.
- `firmware/tracker/main/` holds the ESP-IDF adapters that implement those ports, plus the tasks that feed events in: inputs, GNSS, IMU, and radio receive.
- One app task owns all core state.
  The other tasks post events to its queue, and the app task processes one event or expired deadline at a time and then performs the resulting actions.
  No core state is shared between tasks, so the core needs no locks.

#### T1 source

- `plan.md` Phase 3: "All host tests in this phase replace the radio, clock, GNSS, IMU, buttons, and storage with fakes, so timing is exact and repeatable."
- [Decision 0001](decisions/0001-protocol-definition.md): `firmware/common/` is C11 without ESP-IDF dependencies so it builds on the board and on the host.
- The radio and firmware plan's task layout (inputs, GNSS, IMU, radio, app, and LVGL tasks) and the reference example's rule that interrupts only set flags.

#### T1 why

- Fakes for every port make every host test deterministic: a fake clock decides exactly when a deadline expires, and a fake random source decides every jitter draw.
- A single owner of protocol state removes the races that would otherwise exist between the radio, the inputs, and the scheduler over counters, retry timers, and the active event.
- The same core binary logic runs on the host and on the board, so a host test result predicts board behavior.

#### T1 how it meets the targets

- Alert latency: an SOS event is handled on the app task's next pass, and its transmission is queued in the same pass, so the host tests can prove "first scheduler pass after the press" exactly.
- Security: counter and ID reservation run in one task in a fixed order, so the power-cut simulation in the host tests covers every real interleaving.
- Conformance: the shared code is the same object code the gateway will use in Phase 4.

### T2: Host test toolchain and traceability

#### T2 decision

- Host tests are built with CMake and run with CTest using Unity, at a pinned release fetched by the build, with the host's GCC or Clang.
- Host builds use warnings as errors, AddressSanitizer, and UndefinedBehaviorSanitizer.
- Every Phase 3 test executable is named with the `p3_` prefix, so `ctest -R ^p3_` selects the phase.
- Tests read `protocol/test-vectors/*.json` directly at run time with cJSON, at a pinned release, so the committed vector files remain the only contract and no intermediate copy can drift.
- Line and branch coverage of `firmware/common/` and `firmware/tracker/core/` is measured with gcovr.
  The floor is 90% of lines, and every state-table row, relay rule, and message type must be hit.
- The host test runner writes one JSON result per test case with its Phase 3 requirement ID and decision numbers.
  `tools/test-report/` reads these results next to pytest's, so `tools/test-report/run.sh 3` reports C and Python tests together.
- A new CI job, Firmware host tests, builds and runs every `p3_` test with the sanitizers and publishes coverage, without ESP-IDF.

#### T2 source

- [Decision 0001](decisions/0001-protocol-definition.md) and the radio and firmware plan: Unity tests built and run on the host, with no ESP-IDF needed in CI.
- `plan.md`, "Isolating tests by phase": firmware suites carry a phase prefix and logic is compiled for the host.
- `plan.md` Phase 3 milestone: "CI runs every `p3_` host test on each pull request."
- ESP-IDF v5.5 [unit testing guide](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-guides/unit-tests.html): Unity is ESP-IDF's test framework, so the same assertion style serves host and on-board tests.
- The Phase 1 test report tool ([`tools/test-report/README.md`](../tools/test-report/README.md)).

#### T2 why

- A plain host build runs on Linux and macOS and in CI without an ESP-IDF installation, which keeps the tests fast and runnable by every teammate.
- Sanitizers turn the out-of-bounds reads and integer overflows that malformed radio packets could trigger into test failures.
- Per-case requirement tags keep the Phase 3 report automatic, as Phase 1's is.

#### T2 how it meets the targets

- Conformance and security: every vector runs on every pull request, and a codec bug cannot merge.
- Measurability of the gate: the Phase 3 report shows every milestone with its evidence, as the gate requires.

### T3: Generated C constants

#### T3 decision

- `firmware/common/include/fl/constants.h` is generated from `protocol/constants.json` by a generator in the Python reference package, committed, and checked in CI the same way as the vectors: regenerating it must produce no diff.
- The C code never writes a protocol value as a literal.
  It uses the generated names, and derived sizes (body lengths, maximum packet length) are checked against the generated values by compile-time assertions.

#### T3 source

- `plan.md` Phase 1 milestone: one machine-readable constants file "that firmware, Python, and the conformance tests read or check against".
- `plan.md` Phase 3 gate: "the constants conformance test passes for tracker firmware".
- [Decision 0001](decisions/0001-protocol-definition.md) and [`protocol/constants.json`](../protocol/constants.json).

#### T3 why

- Generation makes it impossible for the header and the JSON to disagree, and the CI check makes it impossible to forget to regenerate.
- Phase 11 changes the detector thresholds; with a generated header that change is one edit to `constants.json`.

#### T3 how it meets the targets

- Conformance: the tracker uses the same timing, size, and threshold values as the spec, the Pi, and the simulation that showed the latency targets are met.
- Man-down detection: the Phase 11 tuning reaches the firmware without hand copying.

### T4: AES-GCM through Mbed TLS on host and board

#### T4 decision

- All sealing and opening goes through Mbed TLS's GCM interface, on the host and on the board.
- The host build links the Mbed TLS release line that ESP-IDF v5.5 ships, pinned.
- On the board, hardware AES stays enabled (`CONFIG_MBEDTLS_HARDWARE_AES`), so Mbed TLS uses the ESP32-S3 AES peripheral, with partially accelerated GCM where the chip supports it (`CONFIG_MBEDTLS_HARDWARE_GCM`, GHASH in software).
- Opening always uses Mbed TLS's authenticated decrypt, which compares the tag in constant time and releases no plaintext when the tag is wrong.
- An on-board test app in `firmware/common/test_apps/crypto_vectors/` embeds every crypto and nonce vector at build time, runs them on a tracker, and prints one result per vector; the bench script records the run.

#### T4 source

- Proposal sections 03 and 04: AES-GCM via mbedTLS on the firmware.
- `plan.md` Phase 3 milestone: "The crypto vectors also run on the board to prove the hardware AES path gives identical results."
- ESP-IDF v5.5 [Kconfig reference](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-reference/kconfig-reference.html) for `CONFIG_MBEDTLS_HARDWARE_AES` and `CONFIG_MBEDTLS_HARDWARE_GCM`.
- [Decisions 0007 and 0008](decisions/0008-nonces-and-counters.md) and [spec section 4.2](../protocol/spec.md#42-nonce-and-aad).

#### T4 why

- One API on both builds means the host vectors test the very calls the board makes; only the AES block underneath changes, and the on-board run covers that difference.
- Hardware AES keeps the processor time per packet small, which matters on the SOS path and for battery use.

#### T4 how it meets the targets

- Security: a forged or altered packet fails authentication before any field is used, and the board is proven to produce the same ciphertext and tags as the Pi.
- Alert latency and battery life: sealing a 42-byte SOS takes a negligible share of the time budget and of the energy per transmission.

### T5: One radio owner with a priority transmit queue

#### T5 decision

- The radio task is the only code that touches the SX1262, through RadioLib behind the C interface from Phase 1.
- Between transmissions the radio stays in continuous receive, with DIO1 setting a flag that the radio task services.
- Every packet to send goes through one transmit queue with four priority classes, highest first: urgent events (`SOS`, `MAN_DOWN`), acknowledgments (`COMMAND_ACK`), relayed packets, and `STATUS`.
- Before each transmission the radio task runs channel activity detection, with up to 3 retries after a random 50 to 150 ms wait.
  If the channel stays busy, it reports the attempt as skipped to the app task, which keeps its schedule, as [spec section 8](../protocol/spec.md#8-timing) requires.
- All deadlines come from the monotonic `esp_timer` clock, and every random wait comes from `esp_random()` mapped onto its range as in [spec section 1](../protocol/spec.md#1-conventions).
- The app task drops a queued urgent attempt when its matching `EVENT_ACK` arrives before it is sent.

#### T5 source

- [Spec sections 7 and 8](../protocol/spec.md#7-radio-profile-fl1), [decision 0004](decisions/0004-lora-settings.md), and [decision 0005](decisions/0005-retry-timing.md).
- RadioLib's SX126x interrupt-driven receive and `scanChannel` channel activity detection (RadioLib documentation and examples).
- `plan.md` Phase 3 milestones on SOS ("transmits on the first scheduler pass after the press") and relay.

#### T5 why

- A single owner of a half-duplex radio is the simplest way to guarantee that receive, transmit, and channel activity detection never interleave.
- Priority classes keep an SOS from waiting behind a status report or a relayed packet.
- Continuous receive is required because any tracker may need to relay or receive an acknowledgment at any time.

#### T5 how it meets the targets

- Alert latency: an SOS is never queued behind lower-priority traffic, and the retry schedule matches the one the Phase 1 channel simulation showed meets the 3 s and 6 s medians.
- Packet delivery and relay effectiveness: channel activity detection and random waits reduce collisions between the three trackers and the relay copies.
- Battery life: the radio transmits only what the schedule requires; continuous receive is the load already measured in Phase 2's battery test.

### T6: Security state in its own NVS partition

#### T6 decision

- The tracker keeps its changing security state in a dedicated NVS partition, `fl_state`, separate from the read-only `fl_keys` partition and from the default `nvs` partition used by ESP-IDF components.
- `fl_state` holds the uplink counter mark, the event ID mark, the `key_ver` they belong to, the downlink replay window, and the `cmd_id` window.
- Writes follow Phase 1 exactly:
  - a counter or event ID block is committed before any value from it is used;
  - refills run in the background below the decided thresholds;
  - the downlink window and the `cmd_id` window are committed before the tracker acts on or acknowledges a downlink.
- If `fl_state` cannot be read, or its `key_ver` is newer than the provisioned one, the tracker transmits nothing and shows a re-provisioning error instead of guessing a counter.
- The brownout detector stays enabled, at the highest level below the LiPo cut-off voltage measured in Phase 2.

#### T6 source

- [Decisions 0008 and 0011](decisions/0008-nonces-and-counters.md), [spec sections 4.3 to 4.6](../protocol/spec.md#43-counters).
- ESP-IDF v5.5 [NVS documentation](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-reference/storage/nvs_flash.html): a power cut loses at most the key-value pair being written.
- ESP-IDF v5.5 [file system considerations](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-guides/file-system-considerations.html):
  - data with different update rates belongs in separate NVS partitions;
  - application data belongs outside the default partition;
  - NVS cannot ensure consistency in out-of-spec power environments such as battery power.
- ESP-IDF v5.5 [brownout detector](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-guides/fatal-errors.html) options.

#### T6 why

- Separate partitions keep frequently written state away from the provisioning data, and away from writes by other components.
- Committing before use is what makes the Phase 1 power-cut proof hold on real flash.
- Refusing to transmit when the state is unreadable is the only response that can never reuse a nonce, given ESP-IDF's warning about battery-powered systems.
- Holding the brownout reset above the point where flash writes become unreliable keeps that case rare.

#### T6 how it meets the targets

- Security: no counter or event ID is reused across any restart, power cut, or brownout, and a replayed downlink stays rejected after a reboot.
- Alert latency: taking a counter or an event ID never waits for flash, because the next block is already committed, so an SOS is not delayed by storage.
- Battery life and flash wear: one write per 256 transmissions and one per 16 events keep flash activity negligible.

### T7: Integer man-down detector driven by sample count

#### T7 decision

- The detector works in integer units only: milli-g for acceleration and milli-degrees per second for rotation, matching the integer thresholds in `constants.json`.
- Time inside the detector is counted in IMU samples at the fixed 50 Hz rate, not read from a clock, so 30 s of stillness is exactly 1,500 samples and a 15 s countdown is exactly 750 samples.
- Means and standard deviations over the decided windows come from running sums over ring buffers, so each sample costs constant time.
- The orientation change is decided by comparing the dot product of the mean gravity vectors before and after the impact with a precomputed integer threshold for 60 degrees, so no trigonometry or floating point is needed.
- Missing samples (failed reads) count toward the `IMU_FAULT` rule and never advance the stillness count.
- Recorded traces from the Phase 2 IMU bench work are stored as test fixtures next to synthetic traces.

#### T7 source

- [Decision 0006](decisions/0006-tracker-interaction.md) and [spec section 9.4](../protocol/spec.md#94-man-down-detector): impact of at least 2.5 g, orientation change of at least 60 degrees, 30 s of stillness, then a 15 s countdown.
- `plan.md` Phase 3 milestone: boundary cases just under and just over 30 s and 15 s.
- `plan.md` Phase 11: "a host test replays the full labeled dataset through the firmware detector and matches the notebook's predictions exactly."

#### T7 why

- Integer arithmetic gives bit-identical results on the host, the board, and a Python replay, which is what Phase 11's "exactly" requires.
- Counting samples makes the 30 s and 15 s boundaries exact in tests and immune to scheduling jitter on the board.
- Constant cost per sample keeps the 50 Hz IMU task well inside its period.

#### T7 how it meets the targets

- Man-down detection: Phase 11 can tune thresholds against labeled data and know the firmware decides exactly as the analysis does, so the 90% detection and 1-in-40 false alert targets measured in analysis carry over to the board.
- Alert latency: the man-down event is queued on the sample that ends the countdown.

### T8: State machines keyed to the spec table

#### T8 decision

- The SOS machine and the man-down machine are implemented as transition tables that mirror [spec section 9.3](../protocol/spec.md#93-state-transition-table).
- Each transition carries its row ID (S1 to S6, M1 to M18).
- Every transition the tracker takes is written to the evaluation log with its row ID.
- Message presentation follows [decision 0006](decisions/0006-tracker-interaction.md): the display priority order, queuing during a countdown, the last 5 messages in RAM, and `?` for any byte outside printable ASCII.

#### T8 source

- [Spec section 9.3](../protocol/spec.md#93-state-transition-table) and [decision 0006](decisions/0006-tracker-interaction.md).
- `plan.md` Phase 1 milestone: "Phase 3 turns each row into a firmware test case."
- `plan.md` Phase 3 milestone: "host tests implement every row of the Phase 1 state transition table".

#### T8 why

- A table that mirrors the spec row for row makes review a direct comparison and lets a test prove that every row exists and is reachable.
- Row IDs in the log let the Phase 3 gate and Phase 12 explain every alarm and every cancel after the fact.

#### T8 how it meets the targets

- Man-down detection: cancel, rearm, and cool-down behave exactly as decided, so a wearer getting up does not raise a second false alert.
- Alert latency: an SOS pressed during a countdown goes straight to row S1 and is sent at once.
- Measurability: Phase 12 scores falls and false alerts against logged transitions rather than against memory.

### T9: Relay enabled by provisioning

#### T9 decision

- Relaying is a per-device setting written into `fl_keys` at provisioning and reported in every `STATUS` through the `RELAY_ENABLED` flag.
- It is on for all three trackers by default.
- The relay rules of [spec section 5](../protocol/spec.md#5-relay-rules) run in the core on every packet not addressed to the tracker, using only the header, and an eligible packet joins the transmit queue in the relay class after the 100 to 400 ms wait.

#### T9 source

- Proposal section 03: relay rebroadcasts once with a seen cache and a hop limit of two, in both directions, preserving origin and destination.
- [Decision 0010](decisions/0010-relay-metadata.md), [spec section 5](../protocol/spec.md#5-relay-rules), and the `RELAY_ENABLED` flag in [spec section 3.3](../protocol/spec.md#33-bodies).
- [Decision 0007](decisions/0007-key-provisioning.md): per-device settings live in the read-only `fl_keys` partition, so every tracker runs the same image.

#### T9 why

- Any tracker may be the one between an out-of-range teammate and the gateway, so all of them relay unless the team decides otherwise for a device.
- Keeping the setting in `fl_keys` keeps one firmware image for every tracker, and the flag tells the Pi which trackers can carry relayed traffic.

#### T9 how it meets the targets

- Relay effectiveness: every tracker in range of an isolated teammate forwards its traffic once, in both directions, within the hop limit.
- Packet delivery and battery life: the seen cache and the per-pair rate limit stop relay storms that would cost airtime and energy.

### T10: Evaluation log in LittleFS

#### T10 decision

- The tracker writes its evaluation log to a dedicated `fl_log` partition formatted with LittleFS, through the `joltwallet/littlefs` component from the ESP Component Registry, pinned.
- Records are one line each in a documented, versioned CSV format, with a header line naming the format version.
- Every record carries `boot_id`, milliseconds since boot, and the last GNSS UTC time with its age, so tracker and command-post clocks can be aligned in Phase 12.
- Record kinds:
  - every transmission and its channel activity detection result;
  - every received packet with RSSI, SNR, and hop fields, and every rejection with its spec reason;
  - every state transition with its row ID;
  - every fix, battery reading, and reset reason.
- Records are buffered in RAM and flushed every 10 s, and immediately after any urgent event or state transition.
- The log rotates across a fixed set of files, and the partition is sized from the measured application size to hold at least two 12 h sessions.
- Logs are copied to the Pi over USB by the bench script.
  A Python loader in the command-post package (`fireteam_link.analysis.tracker_log`), which Phase 12 reuses, parses them.

#### T10 source

- `plan.md` Phase 3 milestone: logs "suitable for the evaluation in Phase 12", and a loader that parses a bench log.
- `plan.md` Phase 12: delivery from tracker send logs, latency from synchronized timestamps, relay effectiveness from hop metadata, and battery life from the last logged packet.
- ESP-IDF v5.5 [file system considerations](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-guides/file-system-considerations.html): LittleFS has integrated power-failure protection and wear leveling, it is recommended for general use, and NVS is not suitable for logging.

#### T10 why

- A power-safe file system keeps everything up to the last flush when a battery runs flat, which is exactly when the battery-life test reads the last logged packet.
- Text lines with a version header are easy to inspect by hand and simple to parse in Python.
- Flushing on urgent events guarantees that SOS and man-down evidence is never lost to the buffer.

#### T10 how it meets the targets

- Measurability: every Phase 12 metric is computable:
  - delivery, from transmissions compared with command-post receptions;
  - alert latency, from the press time on the tracker's UTC-aligned clock compared with the dashboard time;
  - relay effectiveness, from hop fields;
  - man-down scoring, from state transitions;
  - battery life, from the last record.
- Battery life: batched flushes keep flash writes to a few per minute.

### T11: Bench build and gate harness

#### T11 decision

- A bench build variant adds an `sdkconfig` overlay that enables a USB console with commands to:
  - inject button events and IMU traces;
  - force relay-only mode, in which the tracker ignores packets heard directly from the gateway;
  - dump the evaluation log;
  - show the scheduler and security state.
- The development and field builds exclude the console, and a CI check fails if the field configuration enables it.
- The Phase 3 gate harness, `tools/bench/phase3_gate.py`, runs on the Pi against the Phase 2 gateway bring-up firmware.
  It decodes every frame with the Phase 1 Python reference, answers urgent events with `EVENT_ACK`, sends scripted commands, replays captured packets, drives the bench consoles, and writes its results for the Phase 3 gate report.
- In forced relay-only mode, the harness also discards uplinks heard directly from that tracker, so its traffic in both directions must go through a relay.
- Bench trackers are provisioned with fresh per-device keys following [`deploy/provisioning/README.md`](../deploy/provisioning/README.md), never with the public test-vector keys.

#### T11 source

- `plan.md` Phase 3 gate: a one-hour run of three trackers and the gateway with scripted SOS, man-down with cancel and to expiry, commands, forced relay, and a replay check.
- `plan.md` testing strategy: bench checks are scripted from the Pi where possible, with scripts in `tools/bench/`.
- `plan.md` Phase 2 gate: the bench smoke test that later gates reuse.
- [Decision 0007](decisions/0007-key-provisioning.md): per-device keys and the secret scan.

#### T11 why

- Injected inputs make the hour-long gate repeatable and scriptable instead of depending on someone dropping a board at the right moment.
- Forced relay-only mode makes "a tracker forced out of direct range" exact on a desk, without relying on shielding that leaks.
- Keeping the console out of the field build removes a way to trigger alarms or read state over USB in the field.

#### T11 how it meets the targets

- Every target: the gate exercises the real firmware on real radios against the reference decoder, so the latency, relay, delivery, and security behavior shown on the host is confirmed on hardware before the Pi services exist.
- Security: the replay step proves on hardware that a captured packet causes no reaction.

## 3. Work breakdown

Requirement IDs `P3-R01` to `P3-R11` follow the order of the milestones in `plan.md`, and the gate items are `P3-G1` to `P3-G4`.

| Step | Work | Requirement | Decisions | Depends on |
| --- | --- | --- | --- | --- |
| 1 | Host test toolchain: CMake, CTest, Unity, cJSON, sanitizers, coverage, per-case JSON results, the CI job, and `docs/test-reports/requirements/phase-3.toml` with the report reading C results | P3-R11 | T2 | None |
| 2 | Constants generator, generated header, compile-time size checks, and the CI drift check | P3-R01 | T3 | 1 |
| 3 | Shared code in `firmware/common/`: codec, AES-GCM, nonces, replay window, framing, consuming every vector | P3-R01 | T1, T4 | 1, 2 |
| 4 | On-board crypto vector test app and its bench script | P3-R01 | T4 | 3 |
| 5 | Core ports and fakes (clock, random, radio, storage, display, buzzer, log sink), and the app task event loop | All | T1 | 1 |
| 6 | Persistent security state: `fl_state` partition, counter and event ID reservation, downlink and `cmd_id` windows, unreadable-state handling, brownout level | P3-R09 | T6 | 5 |
| 7 | Status reports: tracker state to `STATUS` body, flags, sealing | P3-R02 | T1, T4 | 3, 6 |
| 8 | Status cadence and motion mode, with jitter and state-change reports | P3-R03 | T5 | 5, 7 |
| 9 | Radio task, priority transmit queue, channel activity detection, and skip handling | P3-R03, P3-R04 | T5 | 5 |
| 10 | SOS machine with retries and `EVENT_ACK` matching | P3-R04 | T5, T8 | 6, 9 |
| 11 | Man-down detector with synthetic and recorded trace fixtures | P3-R05 | T7 | 5 |
| 12 | Man-down machine, cancel, expiry, rearm, cool-down, and the 3 s clear, for every table row | P3-R06 | T8 | 10, 11 |
| 13 | Command handling: window, acknowledgments, presentation, and display priority | P3-R07 | T6, T8 | 6, 9 |
| 14 | Relay: rules, seen cache, rate limit, provisioning setting, relay class in the queue | P3-R08 | T5, T9 | 3, 9 |
| 15 | Evaluation log: LittleFS partition, record format, flushing, rotation, USB dump, and the Python loader with its tests | P3-R10 | T10 | 5 |
| 16 | ESP-IDF adapters for every port and the full tracker image; update `firmware/CLAUDE.md` with build, test, and bench commands | All | T1 | 6 to 15 |
| 17 | Bench build variant, console commands, the field-build CI check, and `tools/bench/phase3_gate.py` | Gate | T11 | 16 |
| 18 | Bench checks, the one-hour gate run, decision records 0032 to 0042, and the Phase 3 report | Gate | All | 17 |

Steps 6 to 15 can run in parallel once steps 1 to 5 are done, because each depends only on the core ports and fakes.

## 4. Tests

Host tests are Unity suites named `p3_*` that run in CI with the sanitizers.
Bench checks run with the scripts in `tools/bench/` and are recorded in the gate report.
Python tests carry `pytest.mark.phase3`, and every test carries its requirement ID and decision numbers for the test report.

| Requirement | Host tests | Bench checks |
| --- | --- | --- |
| P3-R01 Shared code passes the vectors | `p3_common_vectors`: every positive and negative packet vector, every nonce, framing, replay window, relay metadata, cross-key, and message ID vector, with byte-identical output and the named reject reason; generated constants match `constants.json` and the derived sizes | `crypto_vectors` app on a tracker gives a pass for every crypto and nonce vector on the hardware AES path |
| P3-R02 Encrypted status reports | `p3_status`: tracker states encode to the matching `STATUS` vectors, including no fix, low battery, IMU fault, relay enabled, and maximum values; `FIX_VALID` is set exactly when `fix_time` is not 0 | The Pi reference decoder opens every captured packet, and every field matches the tracker's own log |
| P3-R03 Cadence follows motion mode | `p3_cadence`: with a fake clock, 10 s moving and 60 s still intervals, switching in both directions, state-change reports within 0 to 500 ms, and jitter inside ±10% that varies from draw to draw | A 30 minute log shows interval distributions within the decided bounds for both modes |
| P3-R04 SOS retries until acknowledged | `p3_sos`: SOS transmits on the first scheduler pass after the hold, retry waits match 2, 4, 8, then 15 s with ±25% jitter, every attempt has a new counter and the same `event_id`, only an `EVENT_ACK` matching `event_id` and `event_type` from the command post stops retries, and acknowledgments with another ID, another type, another sender, a bad tag, or a replayed counter are ignored; a queued attempt is dropped when its acknowledgment arrives first, and a busy channel skips an attempt without shifting the schedule | Covered by the gate run |
| P3-R05 Man-down detector | `p3_man_down_detector`: impact alone, impact with orientation change then movement, and the full sequence on synthetic and recorded traces; stillness at 1,499 and 1,500 samples, the countdown at 749 and 750 samples, orientation just under and over 60 degrees, impact just under and over 2.5 g, and failed reads that set `IMU_FAULT` and never count as stillness | Covered by the gate run with injected traces |
| P3-R06 Cancel, expiry, and the state table | `p3_state_table`: one test per row S1 to S6 and M1 to M18; cancel on the first and last sample of the countdown, rearming after cancel, SOS pressed during a countdown, the 3 s hold clearing SOS, man-down, or both, movement never clearing a latched alarm, and cool-down ignoring a second impact; every row ID appears in the log | Covered by the gate run |
| P3-R07 Commands accepted once | `p3_commands`: a new command is acknowledged with result 0 and presented once, every repeat is acknowledged with result 1 and not presented, an ID below the window is acknowledged as a duplicate, a command for another tracker is not presented or acknowledged, forged and replayed commands are ignored, non-printable bytes show as `?`, and a command during a countdown is shown after it | Covered by the gate run |
| P3-R08 Relay | `p3_relay`: one test per rule in spec section 5 (header validity, own packets, broadcast, hop limit, seen cache with its 32 entries and 30 s expiry, rate limit of 6 tokens refilled at 1 per second under a flood); origin, destination, counter, and body unchanged; `hop_count` incremented and `last_hop` set; relaying off when not provisioned | Covered by the gate run in forced relay-only mode |
| P3-R09 Security state survives restarts | `p3_persistence`: a power cut at every storage step of counter, event ID, downlink window, and `cmd_id` window updates never reuses a counter or ID and never accepts a replayed downlink; a new `key_ver` resets them; unreadable state stops all transmission | 20 reboots during live traffic, after which the Pi reference decoder accepts every new packet and sees no reused counter |
| P3-R10 Evaluation log | `p3_log`: every record kind formats to the documented line, flushing happens on urgent events and state transitions, and rotation keeps the newest records; pytest: the Python loader parses a recorded bench log and rejects a malformed line with its line number | A bench log copied over USB loads without errors |
| P3-R11 Unit tests in CI | The Firmware host tests job runs every `p3_` suite on each pull request, with coverage of at least 90% of lines in `firmware/common/` and `firmware/tracker/core/`, and every state-table row, relay rule, and message type hit | None |

### Phase 3 gate

| Gate item | Test |
| --- | --- |
| P3-G1 Full-phase test | `tools/bench/phase3_gate.py` runs three trackers and the gateway for one hour and checks cadence, counter monotonicity, and status fields for every packet. It injects SOS, man-down with cancel, and man-down to expiry, sends a command to each tracker, and forces one tracker into relay-only mode. Each step must produce the expected packets, acknowledgments, and log rows. Replaying a captured packet must cause no reaction on any tracker. |
| P3-G2 Regression | The Phase 1 and Phase 2 suites pass, CI is green, and the Phase 2 bench smoke test passes on the Phase 3 firmware. |
| P3-G3 Decision conformance | The generated constants check passes, and every test tagged with decisions 0004, 0005, 0008, 0009, 0010, and 0011 passes in C and in Python; decision records 0032 to 0042 each have a Verified by section. |
| P3-G4 Gate report | `tools/test-report/run.sh 3` writes `docs/test-reports/phase-3.md` with no failure or gap. |
