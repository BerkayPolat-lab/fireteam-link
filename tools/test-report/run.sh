#!/usr/bin/env bash
# Runs a plan phase's tests and checks and writes docs/test-reports/phase-<n>.md.
#
# Usage: tools/test-report/run.sh <phase> [--skip CHECK]... [--strict] [--no-write]
# Example: tools/test-report/run.sh 1
#
# Exit status 0 means no requirement failed or lacks evidence; checks that cannot run on this
# machine (no ESP-IDF, no Chromium, uncommitted changes for the CI check) are reported as not
# run. Add --strict to fail on those too.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$root"

if [[ $# -lt 1 ]]; then
  sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
fi

# The dashboard pins its Node version in .nvmrc; use it when nvm is installed.
export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
if [[ -s "$NVM_DIR/nvm.sh" && -f dashboard/.nvmrc ]]; then
  # shellcheck disable=SC1091
  . "$NVM_DIR/nvm.sh" --no-use
  nvm use --silent "$(cat dashboard/.nvmrc)" >/dev/null 2>&1 || true
fi

uv sync --locked --quiet --directory commandpost
exec uv run --project commandpost --locked --quiet python tools/test-report/test_report.py "$@"
