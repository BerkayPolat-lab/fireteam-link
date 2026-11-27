# 0037: Security state in its own NVS partition

- **Status:** Accepted
- **Date:** 2026-11-27
- **Plan:** [Phase 3 plan, T6](../phase3-tracker-firmware-plan.md#t6-security-state-in-its-own-nvs-partition)
- **Answers:** "Where the counters and windows are kept, and what happens when they cannot be read"

## Context

No counter or event ID may ever be reused and a replayed downlink must stay rejected across any restart ([decisions 0008](0008-nonces-and-counters.md), [0009](0009-replay-window.md), and [0011](0011-logical-message-ids.md)).
ESP-IDF warns that NVS cannot ensure consistency in out-of-spec power environments such as battery power.

## Decision

- The tracker's changing security state lives in the NVS partition `fl_state` (`0x213000`, 20 KiB), separate from the read-only `fl_keys` and from ESP-IDF's default `nvs`.
- `firmware/tracker/main/state_kv.c` is the core's key-value port on it, with blobs under the keys `key_ver`, `up_mark`, `ev_key_ver`, `ev_mark`, `dl_win`, and `cmd_win`.
- `store.c` follows Phase 1 exactly: a counter or event ID block is committed before any value from it is used, refills run below the thresholds, and the downlink and `cmd_id` windows are committed before the tracker acts on or acknowledges a downlink.
- If `fl_state` cannot be read, its `key_ver` is newer than the provisioned one, or a refill cannot be committed, the tracker transmits nothing (`state_error` and `tx_blocked` in the log) and shows "State error".
  The firmware never erases `fl_state` to recover; re-provisioning does.
- A `key_ver` higher than the stored one resets the marks and windows, as [spec section 4.3](../../protocol/spec.md#43-counters) requires.
- The brownout detector resets at level 3, about 2.98 V on the 3.3 V rail (`CONFIG_ESP_BROWNOUT_DET_LVL_SEL_3`), so flash writes stop before the supply sags further.
  The levels at 3.19 V and above would trip on a healthy rail under radio load, and level 3 is the highest below the usual 3.0 V cut-off of a single-cell LiPo protection circuit.

## Alternatives considered

| Option | Why not |
| --- | --- |
| The default `nvs` partition | Shared with ESP-IDF components and their write patterns |
| Erasing and restarting on a read error | Could reuse a nonce, the one failure the design must never allow |

## Consequences

- One flash write per 256 transmissions and one per 16 events.
- A tracker with damaged state is visibly out of service until it is re-provisioned, never silently insecure.

## Departures

- The plan sets the brownout level from the LiPo cut-off measured in Phase 2.
  That measurement (the `battery_life` bench check of [decision 0026](0026-lipo-pack.md)) is not recorded yet, so level 3 is provisional and is revisited when it is.

## Verified by

- Phase 3: `p3_persistence.c::test_power_cut_at_every_storage_step`, `test_counter_blocks_are_committed_before_use`, `test_new_key_version_resets_state`, `test_newer_stored_key_version_stops_transmission`, `test_unreadable_state_stops_transmission`, and `test_failed_block_commit_blocks_transmission_instead_of_reusing`
- Phase 3: `p3_commands.c::test_an_unsaved_window_never_acts`
- Phase 3: `commandpost/tests/bench/test_phase3.py::test_reboot_criteria` and `test_a_relayed_copy_is_not_a_reused_counter_but_a_new_body_is`
- CI: the Firmware host tests job.
- Phase 3 bench: `tools/bench/reboot_persistence.py`, 20 reboots during live traffic (check `reboot_persistence`, P3-R09).
