"""Phase 10 repeatable indoor replay, provisioning, and upgrade checks."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from fireteam_link import provisioning
from fireteam_link.api.core import ApiStore
from fireteam_link.bus.topics import UP_STATUS
from fireteam_link.fake_tracker.replay import read_track
from fireteam_link.provisioning import edit_keystore, program_tracker
from fireteam_link.state.core import State
from fireteam_link.storage import connect, migrate
from tests.ingest.conftest import Rig

ROOT = Path(__file__).resolve().parents[3]
pytestmark = [pytest.mark.phase10]


@pytest.mark.req("P10-R04")
def test_replaying_recorded_gnss_twice_keeps_the_same_full_pipeline_trail(linked: Rig) -> None:
    points = read_track(ROOT / "tools/gnss-replay/sample.json")
    tracker = linked.tracker(1)
    with (
        closing(connect(linked.db_path, "state")) as db,
        closing(connect(linked.db_path, "api")) as reader,
    ):
        state = State(db, linked.broker.client("state"), linked.clock)
        state.bus.subscribe(UP_STATUS, state.uplink)
        store = ApiStore(reader)
        for _ in range(2):
            for point in points:
                linked.send(tracker.status(point))
            actual = store.trail(1, points[0].fix_time * 1000, points[-1].fix_time * 1000)
            assert actual["points"] == [
                [p.fix_time, p.lat_e7 / 1e7, p.lon_e7 / 1e7] for p in points
            ]


@pytest.mark.req("P10-R02")
@pytest.mark.decision("0007")
def test_provisioning_resume_version_rotation_and_revoke_keep_keys_private(tmp_path: Path) -> None:
    path = tmp_path / "keystore.json"
    staged: list[dict[str, Any]] = []

    def disconnect(data: dict[str, Any]) -> None:
        staged.append(data)
        raise OSError("USB lost")

    with pytest.raises(OSError, match="USB lost"):
        edit_keystore(path, 1, label="Tracker 1", program=disconnect)
    assert not path.exists()
    pending = next(tmp_path.glob("*.pending"))
    assert pending.stat().st_mode & 0o777 == 0o600
    assert edit_keystore(path, 1, label="Tracker 1", program=staged.append) == 1
    assert staged[0] == staged[1]
    assert not pending.exists()
    assert path.stat().st_mode & 0o777 == 0o600
    assert edit_keystore(path, 1, label="Tracker 1", program=staged.append) == 2
    assert staged[-1]["aes_key"] != staged[0]["aes_key"]
    assert edit_keystore(path, 1) == 2
    stored = json.loads(path.read_text())
    assert stored[0]["enabled"] is False
    assert stored[0]["key_ver"] == 2


GOOD_PARTITION = "1 2 0x210000 0x3000 False True"
ESPTOOL_OUTPUT = "esptool.py v4.12\nSerial port /dev/ttyACM1\nRunning esptool.py read_flash...\n"


@pytest.mark.req("P10-R02")
@pytest.mark.decision("0007")
@pytest.mark.parametrize(
    ("info", "accepted"),
    [
        (GOOD_PARTITION, True),
        (ESPTOOL_OUTPUT + GOOD_PARTITION + "\n", True),
        (ESPTOOL_OUTPUT, False),
        ("", False),
        (ESPTOOL_OUTPUT + "1 2 0x9000 0x3000 False True\n", False),
        (ESPTOOL_OUTPUT + "1 2 0x210000 0x3000 True True\n", False),
        (ESPTOOL_OUTPUT + GOOD_PARTITION + "\nextra\n", False),
    ],
)
def test_partition_check_reads_past_esptool_output(
    info: str, accepted: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mac = "aa:bb:cc:dd:ee:ff"
    writes: list[str] = []

    def vendor(args: list[str]) -> str:
        if "read_mac" in args:
            return f"MAC: {mac}\n"
        if "get_partition_info" in args:
            return info
        if "generate" in args:
            Path(args[-2]).write_bytes(b"image")
        elif "write_partition" in args:
            writes.append("write")
        elif "read_partition" in args:
            Path(args[-1]).write_bytes(b"image")
        return ""

    monkeypatch.setattr(provisioning, "run_vendor", vendor)
    args = argparse.Namespace(
        tool_python=Path("python"),
        port="/dev/ttyACM1",
        chip_mac=mac,
        idf_path=tmp_path,
        keystore=tmp_path / "keystore.json",
        battery_calibration=None,
    )
    data = {"net_id": 1, "dev_id": 1, "key_ver": 1, "aes_key": "00" * 16, "relay": True}
    if accepted:
        program_tracker(args, data)
    else:
        with pytest.raises(ValueError, match="fl_keys partition"):
            program_tracker(args, data)
    assert writes == (["write"] if accepted else [])


@pytest.mark.decision("0015")
@pytest.mark.decision("0045")
def test_version_one_migration_preserves_existing_rows(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    source = ROOT / "commandpost/src/fireteam_link/storage/migrations/0001_initial.sql"
    with closing(sqlite3.connect(path, autocommit=True)) as db:
        db.executescript(source.read_text())
        db.execute("INSERT INTO devices VALUES (1, 'T1', 1, 1, 0)")
        db.execute(
            "INSERT INTO alerts VALUES (8, 'sos', 1, 1000, NULL, 1, 3, NULL, NULL, NULL, NULL)"
        )
    assert migrate(path) == 1
    with closing(connect(path, "state")) as state:
        assert [
            tuple(r)
            for r in state.execute(
                "SELECT alert_id, dev_id, key_ver, event_id, raised_at_ms FROM alerts"
            )
        ] == [(8, 1, 1, 3, 1000)]
        assert state.execute("PRAGMA foreign_key_check").fetchall() == []
