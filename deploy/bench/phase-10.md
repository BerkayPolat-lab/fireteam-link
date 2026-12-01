# Phase 10 bench and reboot checklist

Record the Pi model, repository commit, both firmware build identifiers, device IDs, antenna setup, start time and operator laptop before the run.
Keep raw location data and keys outside the repository.

| Step | Action | Evidence |
| --- | --- | --- |
| Cold boot | Reboot the Pi ten times. Use `systemctl --failed` and `journalctl -b -u 'fireteam-*'` after each boot. | All four services and migration active each time, with migration first. |
| Offline access | Disconnect the Pi upstream, join its private AP and visit `http://fireteam.lan`. Try a separate device without the AP passphrase and an unauthenticated request from the AP. | Authorized laptop loads the dashboard and local tiles. Other device cannot join. Unauthenticated API returns 401. |
| Tracker events | For each of three trackers, collect valid fixes and trail points, exercise SOS and a bench man-down event, clear them, then submit a message. | Record trigger, authenticated ingest time, visible dashboard time, and one event/delivery identity. |
| Relay | Use a passive shield or attenuator to prevent one tracker from reaching the gateway directly with antennas attached. Verify status, SOS, and an incoming message with the relay enabled. | Gateway records the expected hop metadata. Tracker acknowledges the message. |
| Recovery | Restart one component at a time while generating traffic. Include gateway, tracker, state, ingest, outbox, API and broker. | Record start/end time and service presence. Confirm urgent retries settle, the dashboard reconnects and its final view matches a fresh snapshot. |
| Re-key | With the selected tracker physically connected to the Pi, follow the provisioning guide to allocate the next key version and restart ingest. Disable a separate test device. | New version sends from its new counter/ID state. Ingest refuses disabled-device traffic. |
| Dress rehearsal | Run for one hour with three devices, exercising every feature and repeating relay and recovery. | Save the dashboard log, tracker logs and Pi records. Compare event identities and timelines during analysis. |

For each trial record the trigger UTC time, device ID, observed alert or message ID, Pi receive UTC time, dashboard UTC time, and pass/fail.
Record any missing timestamp as missing rather than estimating it.
