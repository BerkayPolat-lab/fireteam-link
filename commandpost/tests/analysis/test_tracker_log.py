"""The tracker evaluation-log loader reads what the tracker core writes (P3-R10, decision 0041)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from fireteam_link.analysis import tracker_log
from fireteam_link.analysis.tracker_log import (
    KINDS,
    LogFormatError,
    boots,
    load_dir,
    load_file,
    parse_line,
)

REPO = Path(__file__).resolve().parents[3]
SAMPLE = REPO / "protocol/test-vectors/tracker-log-sample.csv"
FORMAT_DOC = REPO / "protocol/tracker-log.md"
CORE = REPO / "firmware/tracker/core/src/core.c"

pytestmark = [pytest.mark.phase3, pytest.mark.req("P3-R10"), pytest.mark.decision("0041")]


def test_the_sample_written_by_the_core_loads_without_errors() -> None:
    records = load_file(SAMPLE)
    assert len(records) == len(SAMPLE.read_text().splitlines()) - 1
    groups = boots(records)
    boot_lines = [next(r for r in g if r.kind == "boot") for g in groups]
    assert [r["reset_reason"] for r in boot_lines] == ["poweron", "brownout", "poweron"]
    # The third boot cannot read its stored state: it says so first and never transmits.
    assert groups[2][0].kind == "state_error"
    assert boot_lines[2]["can_transmit"] == 0
    assert not any(r.kind == "tx" for r in groups[2])
    expected = {"boot", "state", "tx", "rx", "fix", "bat", "relay", "fault"}
    assert {r.kind for r in records} >= expected


def test_the_sample_tells_the_sos_story_in_order() -> None:
    first = boots(load_file(SAMPLE))[0]
    sos = [r["row"] for r in first if r.kind == "state" and r["machine"] == "sos"]
    assert sos == ["S1", "S3", "S4", "S6"]
    sends = [r for r in first if r.kind == "tx" and r["type"] == "SOS"]
    assert sends
    assert all(r["logical_id"] == sends[0]["logical_id"] for r in sends)
    assert [r["attempt"] for r in sends] == list(range(1, len(sends) + 1))
    ack = next(r for r in first if r.kind == "event_ack")
    assert ack["event_type"] == "SOS"
    assert ack["event_id"] == sends[0]["logical_id"]
    assert ack["matched"] == 1


def test_counters_never_repeat_across_boots() -> None:
    counters = [r["counter"] for r in load_file(SAMPLE) if r.kind == "tx" and r["result"] == "ok"]
    assert counters == sorted(counters)
    assert len(set(counters)) == len(counters)


def test_utc_time_adds_the_age_of_the_fix() -> None:
    record = parse_line("5eed0001,171688,1794787371,688,tx,SOS,10,1,2,42,ok")
    assert record.utc_time == pytest.approx(1794787371.688)
    assert parse_line("5eed0001,0,0,0,bat,3990,0").utc_time is None


def test_rejected_header_fields_are_kept() -> None:
    record = parse_line("5eed0001,1,0,0,rx,STATUS,3,0,42,0,3,-700,20,wrong_network")
    assert record["src"] == 3
    assert record["counter"] == 42
    assert record["rssi_dbm_x10"] == -700
    assert record["result"] == "wrong_network"


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("5eed0001,0,0,0,bat,3990", "bat has 2 fields"),
        ("5eed0001,0,0,0,bat,3990,0,1", "bat has 2 fields"),
        ("5EED0001,0,0,0,bat,3990,0", "boot_id"),
        ("5eed0001,0,0,0,battery,3990,0", "unknown kind"),
        ("5eed0001,0,0,0,bat,-1,0", "battery_mv"),
        ("5eed0001,0,0,0,bat,3990,2", "low"),
        ("5eed0001,x,0,0,bat,3990,0", "is not an integer"),
        ("5eed0001,0,0,0,state,S7,sos,SOS_IDLE,SOS_ACTIVE", "row"),
        ("5eed0001,0,0,0,tx,PING,1,0,0,30,ok", "type"),
        ("5eed0001,0,0,0,rx,STATUS,3,0,1,0,3,-700,20,maybe", "result"),
        ("5eed0001,0,0", "at least 5 fields"),
    ],
)
def test_a_malformed_line_is_rejected_with_its_line_number(
    tmp_path: Path, line: str, message: str
) -> None:
    lines = SAMPLE.read_text().splitlines()
    lines.insert(4, line)
    path = tmp_path / "L000000.CSV"
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(LogFormatError, match=re.escape(message)) as info:
        load_file(path)
    assert info.value.line_no == 5
    assert str(info.value).startswith(f"{path}:5: ")


def test_a_file_without_the_format_header_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "L000000.CSV"
    path.write_text("#fl-tracker-log,2\n5eed0001,0,0,0,bat,3990,0\n")
    with pytest.raises(LogFormatError, match="header") as info:
        load_file(path)
    assert info.value.line_no == 1
    path.write_text("")
    with pytest.raises(LogFormatError, match="empty"):
        load_file(path)


def test_a_copied_log_directory_loads_in_file_order(tmp_path: Path) -> None:
    lines = SAMPLE.read_text().splitlines()
    header, body = lines[0], lines[1:]
    half = len(body) // 2
    # Numbered out of lexical order on purpose, with a file the tracker never writes.
    (tmp_path / "L000010.CSV").write_text("\n".join([header, *body[half:]]) + "\n")
    (tmp_path / "L000009.CSV").write_text("\n".join([header, *body[:half]]) + "\n")
    (tmp_path / "notes.txt").write_text("ignored")
    assert [p.name for p in tracker_log.log_files(tmp_path)] == ["L000009.CSV", "L000010.CSV"]
    assert [r.fields for r in load_dir(tmp_path)] == [r.fields for r in load_file(SAMPLE)]


def test_every_kind_the_core_writes_is_documented_and_parsed() -> None:
    written = set(re.findall(r'log_line\(c, now, [^,]+, "([a-z_]+)"', CORE.read_text()))
    documented = set(re.findall(r"^\| `([a-z_]+)` \|", FORMAT_DOC.read_text(), re.MULTILINE))
    assert written == set(KINDS)
    assert set(KINDS) <= documented


def test_the_loader_reads_the_header_the_firmware_writes() -> None:
    header_c = (REPO / "firmware/tracker/core/include/fl_tracker/logfile.h").read_text()
    assert f'#define FL_LOG_FORMAT_HEADER "{tracker_log.HEADER}"' in header_c
