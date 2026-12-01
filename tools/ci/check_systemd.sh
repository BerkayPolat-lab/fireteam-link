#!/usr/bin/env bash
# Verify installed unit relationships on Linux without requiring the project venv or a live Pi.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if ! command -v systemd-analyze >/dev/null; then
  echo 'systemd-analyze is unavailable'
  exit 77
fi
work="$(mktemp -d)"
trap 'rm -rf -- "$work"' EXIT
for unit in "$root"/deploy/systemd/fireteam.* "$root"/deploy/systemd/fireteam-*.service; do
  # The verifier checks that the interpreter exists; use the CI Linux interpreter in the copy.
  sed "s|^ExecStart=/opt/fireteam-link/venv/bin/python |ExecStart=$(command -v python3) |"     "$unit" > "$work/${unit##*/}"
done
systemd-analyze verify "$work"/fireteam.target "$work"/fireteam-*.service
