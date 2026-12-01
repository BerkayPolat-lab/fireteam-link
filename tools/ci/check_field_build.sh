#!/usr/bin/env bash
# Fails if the tracker's field image could inject events or read state over USB (decision 0042).
#
# The bench console is enabled only by firmware/tracker/sdkconfig.bench. This checks that the
# reviewed field configuration leaves it off, that the generated sdkconfig agrees, and that the
# built field image links none of the console commands.
#
# Usage: tools/ci/check_field_build.sh [path/to/fireteam_tracker.elf]
# Needs the ESP-IDF environment (xtensa-esp32s3-elf-nm on PATH) and a field build.
set -euo pipefail

elf="${1:-firmware/tracker/build/fireteam_tracker.elf}"
defaults="firmware/tracker/sdkconfig.defaults"
generated="firmware/tracker/sdkconfig"
status=0

if grep -qE '^CONFIG_FL_BENCH_CONSOLE=y' "$defaults"; then
  echo "field build check: $defaults enables the bench console; only sdkconfig.bench may" >&2
  status=1
fi
if [[ -f "$generated" ]] && grep -qE '^CONFIG_FL_BENCH_CONSOLE=y' "$generated"; then
  echo "field build check: the generated $generated enables the bench console" >&2
  status=1
fi
if [[ ! -f "$elf" ]]; then
  echo "field build check: $elf not found; build the tracker first" >&2
  exit 2
fi
if ! symbols=$(xtensa-esp32s3-elf-nm "$elf") || [[ -z "$symbols" ]]; then
  echo "field build check: could not read the symbol table from $elf" >&2
  exit 2
fi
if grep -qE ' [Tt] (console_start|cmd_btn|esp_console_init)$' <<< "$symbols"; then
  echo "field build check: the field image links the bench console" >&2
  status=1
fi
if [[ $status -eq 0 ]]; then
  echo "field build check: the field image has no bench console"
fi
exit $status
