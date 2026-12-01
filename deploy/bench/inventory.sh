#!/bin/sh
# Take a snapshot without opening a serial port or resetting an attached board.
set -eu

if [ "$#" -gt 1 ]; then
    echo "Usage: sh inventory.sh [expected-serial-port]" >&2
    exit 2
fi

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

if [ "$#" -eq 1 ]; then
    expected=$1
    if [ ! -c "$expected" ]; then
        printf 'Expected serial port is missing: %s\n' "$expected" >&2
        exit 1
    fi
    for port in /dev/ttyUSB* /dev/ttyACM*; do
        [ -c "$port" ] && [ "$(readlink -f "$expected")" = "$port" ] || continue
        if [ -r "$port" ] && [ -w "$port" ]; then
            printf 'Verified USB serial port: %s -> %s\n' "$expected" "$port"
            exit 0
        fi
        printf 'Missing read/write access: %s\n' "$port" >&2
        exit 1
    done
    printf 'Expected a USB serial port: %s\n' "$expected" >&2
    exit 1
fi
