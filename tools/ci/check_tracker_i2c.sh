#!/usr/bin/env bash
# Fails if the tracker image links ESP-IDF's new I2C master driver.
#
# espressif/mpu6050 uses the legacy driver, and the legacy driver aborts at boot when the new one
# is linked too. Decision 0006 and docs/phase1-radio-firmware-plan.md section 8 turn that boot
# loop into a build-time error. The symbol table is used rather than the linker map, because the
# map also lists the legacy driver's weak reference to the same name.
#
# Usage: tools/ci/check_tracker_i2c.sh [path/to/fireteam_tracker.elf]
# Needs the ESP-IDF environment (xtensa-esp32s3-elf-nm on PATH).
set -euo pipefail

elf="${1:-firmware/tracker/build/fireteam_tracker.elf}"
if [[ ! -f "$elf" ]]; then
  echo "tracker I2C check: $elf not found; build the tracker first" >&2
  exit 2
fi
if ! symbols=$(xtensa-esp32s3-elf-nm "$elf") || [[ -z "$symbols" ]]; then
  echo "tracker I2C check: could not read the symbol table from $elf" >&2
  exit 2
fi
if grep -qE ' [Tt] i2c_acquire_bus_handle$' <<< "$symbols"; then
  echo "tracker I2C check: the new I2C driver is linked; it aborts at boot next to espressif/mpu6050" >&2
  exit 1
fi
echo "tracker I2C check: only the legacy I2C driver is linked"
