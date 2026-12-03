# Fake tracker

`fake_tracker.py` plays the gateway and its trackers on a pseudo-terminal, so the real ingest service can run without hardware.
Ingest opens the tool's port exactly as it opens the gateway's USB port.
The tool answers `HELLO_REQ` and `RADIO_TX`, and sends `RADIO_RX` frames built with the Phase 1 reference encoder.
Nothing is sent until ingest asks for `HELLO`.

The simulation lives in `fireteam_link.fake_tracker` (`scenario.py`), which the Phase 5 tests also drive.
Every run is reproducible from its `--seed`.

## Run it

From the repository root, start the tool, which writes a keystore with the public test keys:

```sh
uv run --project commandpost python tools/fake-tracker/fake_tracker.py \
  --link /tmp/fl-gateway --keystore-out /tmp/fl-keystore.json \
  --relay 3:1 --sos 2@30 --man-down 3@90 \
  --attack replay@20 --attack tamper@25 --attack unknown@40
```

Then point ingest at the link in a second terminal, with a migrated database and the broker settings from [`commandpost/CLAUDE.md`](../../commandpost/CLAUDE.md):

```sh
uv run --project commandpost python -m fireteam_link.ingest \
  --port /tmp/fl-gateway --net-id 1 --keystore /tmp/fl-keystore.json --db /tmp/fl.db
```

Press Ctrl-C in the tool's terminal to stop; it prints a JSON summary of what it sent, what it injected, and which urgent events were acknowledged.

## Options

| Option | Effect |
| --- | --- |
| `--trackers 1,2,3` | Tracker IDs to simulate |
| `--relay DEV:RELAY` | Tracker `DEV` is heard only through tracker `RELAY`, in both directions |
| `--still DEV` | Tracker `DEV` reports at the still cadence (60 s) instead of the moving cadence (10 s) |
| `--sos DEV@S`, `--man-down DEV@S` | Start an event `S` seconds after `HELLO`; it is retried with the urgent backoff until acknowledged |
| `--attack KIND@S` | Inject `KIND` every `S` seconds: `replay`, `tamper`, `unknown`, `wrong_key`, or `noise` |
| `--downlink-loss P` | Lose each downlink on air with probability `P`, to force retries |
| `--time-scale X` | Run every interval `X` times faster |
| `--duration S` | Stop `S` seconds after `HELLO`; by default the tool runs until stopped |
| `--link PATH` | Create a symlink to the port at `PATH` |
| `--keystore-out PATH` | Write ingest's keystore (test keys only, mode `0600`) |
| `--summary PATH` | Also write the JSON summary to `PATH` |
| `--seed N` | Seed for jitter, attacks, and losses |

The test keys are public, so never use this keystore with real trackers.
