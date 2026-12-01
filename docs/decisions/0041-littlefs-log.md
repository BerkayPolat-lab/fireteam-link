# 0041: Evaluation log in LittleFS

- **Status:** Accepted
- **Date:** 2026-11-27
- **Plan:** [Phase 3 plan, T10](../phase3-tracker-firmware-plan.md#t10-evaluation-log-in-littlefs)
- **Answers:** "How each tracker records what it did, so that Phase 12 can compute every target"

## Context

Phase 12 computes delivery, alert latency, relay effectiveness, man-down scores, and battery life from tracker logs.
ESP-IDF recommends LittleFS for general use and warns that NVS is not suitable for logging.

## Decision

- The log is on the `fl_log` partition (`0x220000`, about 5.9 MiB) with LittleFS from `joltwallet/littlefs` 1.22.3, pinned in `main/idf_component.yml`.
- The format is [`protocol/tracker-log.md`](../../protocol/tracker-log.md): CSV lines under the header `#fl-tracker-log,1`, each with `boot_id`, milliseconds since boot, and the last GNSS UTC time with its age.
  Kinds cover every transmission and its channel activity result, every reception with RSSI, SNR, hop fields, and its result or reject reason, every state row, fixes, battery readings, faults, and the boot with its reset reason.
- The core formats lines; `fl_logfile` buffers them and writes whole lines every 10 s and at once after an urgent line, rotating across 20 files of 256 KiB.
  `firmware/tracker/main/evlog.c` runs it in its own task behind a message buffer, so the app task never waits on flash.
- Logs reach the Pi over USB with `log dump` on the bench console (`tools/bench/tracker_log.py`), and `fireteam_link.analysis.tracker_log` loads them, rejecting a malformed line with its file and line number.
- `protocol/test-vectors/tracker-log-sample.csv` is written by the real core on the host simulator; the host test `p3_log_sample` fails if the core's output drifts from it, and the loader is tested against it.

## Alternatives considered

| Option | Why not |
| --- | --- |
| NVS or a raw partition | No power-safe append, no wear leveling for this write pattern |
| Binary records | Harder to inspect by hand and to version |
| SPIFFS | Not power-fail safe and deprecated in favor of LittleFS |

## Consequences

- At most 10 s of routine lines are lost to a power cut, and never an urgent line.
- 5 MiB holds well over two 12 h sessions at the rate of the sample log.
- The C writer and the Python reader cannot drift apart without a failing test.

## Departures

None.

## Verified by

- Phase 3: `p3_log.c`, including `test_every_line_kind_has_its_documented_fields`, `test_rejected_packets_log_their_header_fields`, `test_urgent_lines_flush_at_once_and_others_within_10_s`, `test_files_rotate_by_size_and_keep_the_newest`, and `test_reopening_continues_the_newest_file`
- Phase 3: the CTest `p3_log_sample`
- Phase 3: `commandpost/tests/analysis/test_tracker_log.py`, including `test_the_sample_written_by_the_core_loads_without_errors`, `test_a_malformed_line_is_rejected_with_its_line_number`, and `test_every_kind_the_core_writes_is_documented_and_parsed`
- CI: the Firmware host tests and Command post jobs.
- Phase 3 bench: `tools/bench/tracker_log.py` (check `tracker_log`, P3-R10).
