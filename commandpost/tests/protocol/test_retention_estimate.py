"""Empirical storage estimate for the trail retention policy (plan P7), plus P4 to P6 procedures."""

import json
import re
import sqlite3
from pathlib import Path

import pytest

pytestmark = [
    pytest.mark.phase1,
    pytest.mark.req("P1-R16"),
    pytest.mark.decision("0017"),
    pytest.mark.decision("0018"),
    pytest.mark.decision("0019"),
    pytest.mark.decision("0020"),
]

REPO = Path(__file__).resolve().parents[3]
SCHEMA = REPO / "protocol" / "storage" / "schema.sql"
ARTIFACT = REPO / "commandpost" / ".pytest-artifacts" / "retention-estimate.json"

TRACKERS = 3
POINT_INTERVAL_S = 10  # highest cadence: moving, one STATUS every 10 s
POINTS_PER_DAY = TRACKERS * 86_400 // POINT_INTERVAL_S  # 25,920
PLAN_TRAIL_CLAIM_BYTES = 80 * 1024 * 1024  # "30 days is under 80 MB"
PI_STORAGE_FLOOR_BYTES = 16 * 1000**3  # conservative 16 GB card
START_S = 1_794_787_200
BATCH = 1000


def file_size(db: sqlite3.Connection, path: Path) -> int:
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return path.stat().st_size


def test_thirty_days_of_trails_fit(tmp_path: Path) -> None:
    pi = json.loads((REPO / "protocol" / "constants.json").read_text())["pi"]
    days = pi["trail_retention_days"]
    assert pi["packet_retention_days"] == days
    assert POINTS_PER_DAY == 25_920

    path = tmp_path / "fireteam.db"
    db = sqlite3.connect(path, isolation_level=None)
    for pragma in ("journal_mode = WAL", "synchronous = FULL", "foreign_keys = ON"):
        db.execute(f"PRAGMA {pragma}")
    db.executescript(SCHEMA.read_text())
    for dev in range(1, TRACKERS + 1):
        db.execute("INSERT INTO devices VALUES (?, ?, 1, 1, 0)", (dev, f"T{dev}"))
    empty = file_size(db, path)

    samples = [
        (dev, START_S + i * POINT_INTERVAL_S + dev, i + 1)
        for i in range(POINTS_PER_DAY // TRACKERS)
        for dev in range(1, TRACKERS + 1)
    ]
    for start in range(0, len(samples), BATCH):
        db.execute("BEGIN")
        db.executemany(
            "INSERT INTO trail_points VALUES (?, ?, ?, ?, ?)",
            [
                (dev, t, 405_000_000 + 37 * n, -740_000_000 - 53 * n, t * 1000 + 870)
                for dev, t, n in samples[start : start + BATCH]
            ],
        )
        db.execute("COMMIT")
    with_trails = file_size(db, path)

    for start in range(0, len(samples), BATCH):
        db.execute("BEGIN")
        db.executemany(
            "INSERT INTO packets VALUES (NULL, ?, ?, 1, ?, 'STATUS', ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    f"{dev}:1:{n}",
                    dev,
                    n,
                    t * 1000 + 870,
                    -874 - n % 300,
                    29 - n % 40,
                    -1200 + n % 500,
                    n * 10_000,
                    n % 2,
                    dev if n % 2 == 0 else 3 - dev % 3,
                )
                for dev, t, n in samples[start : start + BATCH]
            ],
        )
        db.execute("COMMIT")
    with_packets = file_size(db, path)
    db.close()

    trail_bytes_per_row = (with_trails - empty) / POINTS_PER_DAY
    packet_bytes_per_row = (with_packets - with_trails) / POINTS_PER_DAY
    trail_30d = trail_bytes_per_row * POINTS_PER_DAY * days
    total_30d = (trail_bytes_per_row + packet_bytes_per_row) * POINTS_PER_DAY * days
    result = {
        "trackers": TRACKERS,
        "point_interval_s": POINT_INTERVAL_S,
        "rows_per_day": POINTS_PER_DAY,
        "retention_days": days,
        "empty_db_bytes": empty,
        "trail_points_bytes_per_row": round(trail_bytes_per_row, 1),
        "packets_bytes_per_row": round(packet_bytes_per_row, 1),
        "trail_points_30d_mb": round(trail_30d / 1024**2, 1),
        "trail_points_plus_packets_30d_mb": round(total_30d / 1024**2, 1),
        "plan_trail_claim_mb": PLAN_TRAIL_CLAIM_BYTES // 1024**2,
        "pi_storage_floor_gb": PI_STORAGE_FLOOR_BYTES // 1000**3,
        "share_of_storage_floor_pct": round(100 * total_30d / PI_STORAGE_FLOOR_BYTES, 2),
    }
    ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
    ARTIFACT.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))

    assert trail_30d < PLAN_TRAIL_CLAIM_BYTES
    assert total_30d < PI_STORAGE_FLOOR_BYTES / 20, "must stay far under the storage floor"


# Written procedures (P4, P5, P6): constants agree and Markdown keeps one sentence per line.

DOCS = (
    REPO / "deploy" / "network" / "README.md",
    REPO / "deploy" / "basemap" / "README.md",
    REPO / "deploy" / "mosquitto" / "README.md",
    REPO / "protocol" / "mqtt" / "examples" / "README.md",
)


@pytest.mark.parametrize("path", DOCS, ids=lambda p: str(p.relative_to(REPO)))
def test_markdown_style(path: Path) -> None:
    in_code = False
    for line in path.read_text().splitlines():
        assert "\N{EM DASH}" not in line, line
        if line.startswith("```"):
            in_code = not in_code
        if in_code or line.lstrip().startswith("|"):
            continue
        body = re.sub(r"^\s*(\d+\.|-)\s+", "", line)
        assert not re.search(r"[a-z0-9`)]\. +[A-Z`]", body), f"two sentences on one line: {line}"


def test_network_procedure_uses_constants() -> None:
    pi = json.loads((REPO / "protocol" / "constants.json").read_text())["pi"]
    text = (REPO / "deploy" / "network" / "README.md").read_text()
    assert f"ipv4.addresses {pi['access_point_ip']}/24" in text
    assert f"address=/{pi['hostname']}/{pi['access_point_ip']}" in text
    assert f"802-11-wireless.channel {pi['wifi_channel']}" in text
    # DNS and the dashboard are reachable only at the hotspot address, not through it.
    hotspot_only = (
        f'iifname "wlan0" ip daddr {pi["access_point_ip"]} '
        f"tcp dport {{ 53, {pi['http_port']} }} accept"
    )
    assert hotspot_only in text
    assert "dtparam=rtc_bbat_vchg=3000000" in text
    assert "default-src 'self'" in text


def test_basemap_sample_is_recorded() -> None:
    pi = json.loads((REPO / "protocol" / "constants.json").read_text())["pi"]
    text = (REPO / "deploy" / "basemap" / "README.md").read_text()
    sample = REPO / "deploy" / "basemap" / "sample" / "sample.pmtiles"
    assert sample.read_bytes()[:7] == b"PMTiles"
    assert sample.read_bytes()[7] == 3, "PMTiles spec version 3"
    assert sample.stat().st_size < 1_000_000
    assert f"--maxzoom={pi['basemap_max_zoom']}" in text
    assert "/var/lib/fireteam-link/tiles/basemap.pmtiles" in text
