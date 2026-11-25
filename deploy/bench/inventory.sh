#!/bin/sh
# Take a snapshot without opening a serial port or resetting an attached board.
set -eu

if [ -r /proc/device-tree/model ]; then
    tr -d '\000' < /proc/device-tree/model
    printf '\n'
fi
uname -sm
printf '\nUSB devices\n'
lsusb

printf '\nUSB serial ports available to %s\n' "$(id -un)"
found=false
for port in /dev/ttyUSB* /dev/ttyACM*; do
    [ -c "$port" ] || continue
    found=true
    printf '%s\n' "$port"
    if [ -r "$port" ] && [ -w "$port" ]; then
        echo '  Current user has read/write access'
    else
        echo '  Current user needs serial port access'
    fi
    for link in /dev/serial/by-id/* /dev/serial/by-path/*; do
        [ -L "$link" ] && [ "$(readlink -f "$link")" = "$port" ] || continue
        printf '  %s\n' "$link"
    done
done
if [ "$found" = false ]; then
    echo 'No USB serial ports detected.'
fi
