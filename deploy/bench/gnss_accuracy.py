"""Interpret the last observation from a stationary, one-minute USB bench test."""

import math
import re
from typing import Optional


def coordinate(value: str, hemisphere: str, latitude: bool) -> float:
    width, limit, directions = (2, 90, "NS") if latitude else (3, 180, "EW")
    if len(hemisphere) != 1 or hemisphere not in directions:
        raise ValueError("Invalid RMC hemisphere")
    if not re.fullmatch(rf"[0-9]{{{width + 2}}}(\.[0-9]+)?", value):
        raise ValueError("Malformed degrees and minutes")
    degrees = int(value[:width])
    minutes = float(value[width:])
    if minutes >= 60 or degrees > limit or (degrees == limit and minutes != 0):
        raise ValueError("RMC coordinate outside its range")
    decimal = degrees + minutes / 60
    return -decimal if hemisphere in "SW" else decimal


def decode_active_rmc(sentence: str) -> tuple[float, float, Optional[float]]:
    match = re.fullmatch(r"\$([^*$]+)\*([0-9a-fA-F]{2})", sentence)
    if not match:
        raise ValueError("Incomplete RMC sentence")
    checksum = 0
    for byte in match[1].encode("ascii"):
        checksum ^= byte
    if checksum != int(match[2], 16):
        raise ValueError("Incorrect RMC checksum")
    fields = match[1].split(",")
    if len(fields) < 10 or not re.fullmatch(r"[A-Z]{2}RMC", fields[0]) or fields[2] != "A":
        raise ValueError("Expected an active RMC sentence")
    lat = coordinate(fields[3], fields[4], True)
    lon = coordinate(fields[5], fields[6], False)
    speed = None
    if fields[7]:
        if not re.fullmatch(r"[0-9]+(\.[0-9]+)?", fields[7]):
            raise ValueError("Invalid RMC speed")
        speed = float(fields[7]) * 1852 / 3600
    return lat, lon, speed


def distance_m(lat: float, lon: float, ref_lat: float, ref_lon: float) -> float:
    lat1, lat2 = math.radians(lat), math.radians(ref_lat)
    h = (math.sin((lat2 - lat1) / 2) ** 2
         + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(ref_lon - lon) / 2) ** 2)
    return 2 * 6371008.8 * math.asin(math.sqrt(min(1, h)))


def summarize_sample(reply: str, reference: Optional[tuple[float, float]]) -> str:
    match = re.fullmatch(
        r"gnss-fix bytes=(\d+) active=(\d+) void=(\d+) first_ms=(-?\d+) last_ms=(-?\d+)(?: (\$.*))?",
        reply,
    )
    if not match:
        raise ValueError("Malformed acquisition response")
    size, active, void, first, last = map(int, match.groups()[:5])
    if not active + void or last < 0:
        raise ValueError(f"No usable RMC report in 60 s ({size} UART bytes)")
    if (active == 0 and first != -1) or (active > 0 and not 0 <= first <= last):
        raise ValueError("Inconsistent acquisition timing")
    result = [f"60 s sample: {size} bytes, {active} active, {void} void."]
    if active:
        result.append(f"First active RMC at {first / 1000:.3f} s.")
    if match[6]:
        if not active:
            raise ValueError("Unexpected position with zero active reports")
        lat, lon, speed = decode_active_rmc(match[6])
        result.append(f"Last report at {last / 1000:.3f} s: active.")
        result.append(f"Speed {speed:.2f} m/s." if speed is not None else "Speed unavailable.")
        if reference is not None:
            error = distance_m(lat, lon, *reference)
            verdict = "within" if error <= 10 else "outside"
            result.append(f"Phone separation {error:.2f} m ({verdict} 10 m).")
            if error > 10:
                raise ValueError(" ".join(result))
    else:
        if not void:
            raise ValueError("Missing final active RMC sentence")
        result.append(f"Last report at {last / 1000:.3f} s: no fix.")
        if reference is not None:
            raise ValueError(" ".join(result) + " Phone comparison unavailable.")
    return " ".join(result)
