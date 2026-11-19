"""The protocol spec and the Phase 1 documents (plan.md Phase 1, Shared artifacts, milestone 1).

Markdown lint, a link and anchor check for every relative link, the repository's writing rules,
and coverage: every message type, frame type, and MQTT topic in the spec has at least one vector
or schema example.
"""

import json
import re
from pathlib import Path

import pytest
from pymarkdown.api import PyMarkdownApi

REPO = Path(__file__).resolve().parents[3]
SPEC = REPO / "protocol/spec.md"
DOC_GLOBS = [
    "protocol/**/*.md",
    "docs/decisions/*.md",
    "docs/test-reports/*.md",
    "deploy/**/*.md",
    "tools/**/*.md",
    ".claude/skills/test-report/*.md",
]
DOCS = sorted({p for g in DOC_GLOBS for p in REPO.glob(g)})
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")

pytestmark = [pytest.mark.phase1, pytest.mark.req("P1-R17"), pytest.mark.decision("0001")]


def _rel(p: Path) -> str:
    return p.relative_to(REPO).as_posix()


def _prose_lines(text: str) -> list[tuple[int, str]]:
    """Lines outside YAML front matter and fenced code blocks."""
    out = []
    fenced = False
    lines = text.splitlines()
    start = 0
    if lines and lines[0] == "---":
        start = lines.index("---", 1) + 1
    for n, line in enumerate(lines[start:], start + 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if not fenced:
            out.append((n, line))
    return out


def slug(heading: str) -> str:
    """GitHub's anchor for a heading."""
    text = re.sub(r"[`*_]|<[^>]+>", "", heading.strip().lower())
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def anchors(path: Path) -> set[str]:
    found: set[str] = set()
    counts: dict[str, int] = {}
    for _, line in _prose_lines(path.read_text()):
        m = re.match(r"^#{1,6} (.+)$", line)
        if m:
            base = slug(m.group(1))
            n = counts.get(base, 0)
            counts[base] = n + 1
            found.add(base if n == 0 else f"{base}-{n}")
    return found


def test_documents_exist() -> None:
    names = {_rel(p) for p in DOCS}
    assert "protocol/spec.md" in names
    assert len(names) >= 5


@pytest.mark.parametrize("doc", DOCS, ids=_rel)
def test_markdown_lint(doc: Path) -> None:
    # MD013 (line length) is off: the repository writes one sentence per physical line.
    api = PyMarkdownApi().disable_rule_by_identifier("md013")
    result = api.enable_extension_by_identifier("front-matter").scan_path(str(doc))
    failures = [f"{f.line_number}: {f.rule_id} {f.rule_description}" for f in result.scan_failures]
    assert failures == []


@pytest.mark.parametrize("doc", DOCS, ids=_rel)
def test_relative_links_and_anchors_resolve(doc: Path) -> None:
    broken = []
    for n, line in _prose_lines(doc.read_text()):
        for target in LINK.findall(line):
            if re.match(r"^[a-z]+:", target):
                continue  # external links are not followed; Phase 1 works offline
            path_part, _, anchor = target.partition("#")
            dest = (doc.parent / path_part).resolve() if path_part else doc
            if not dest.exists():
                broken.append(f"{n}: {target} (missing file)")
            elif anchor and dest.suffix == ".md" and anchor not in anchors(dest):
                broken.append(f"{n}: {target} (missing anchor)")
    assert broken == []


@pytest.mark.parametrize("doc", [*DOCS, SPEC], ids=_rel)
def test_writing_rules(doc: Path) -> None:
    text = doc.read_text()
    assert "—" not in text, "em dash"
    problems = []
    for n, line in _prose_lines(text):
        if line.lstrip().startswith("|"):
            continue  # table cells may hold several short sentences
        body = re.sub(r"^\s*(#{1,6}\s+)?(\d+\.|[-*])?\s*", "", line)  # list or heading number
        if re.search(r"[a-z0-9)`\"']\. [A-Z]", body) and not re.search(r"\b(e\.g|i\.e)\. ", body):
            problems.append(f"{n}: more than one sentence on a line")
        if line != line.rstrip():
            problems.append(f"{n}: trailing whitespace")
    assert problems == []


def _spec_table(section: str) -> list[list[str]]:
    """Rows of the first table after a heading, as cell lists."""
    text = SPEC.read_text()
    start = text.index(section)
    rows = []
    started = False
    for line in text[start:].splitlines()[1:]:
        if line.startswith("|"):
            started = True
            cells = [c.strip() for c in line.strip("|").split("|")]
            if not set("".join(cells)) <= set("- :"):
                rows.append(cells)
        elif started:
            break
    return rows[1:]  # without the header row


def _code(cell: str) -> str:
    m = re.search(r"`([^`]+)`", cell)
    assert m, cell
    return m.group(1)


def test_every_message_type_has_a_vector() -> None:
    vectors = json.loads((REPO / "protocol/test-vectors/packets.json").read_text())
    covered = {v["header"]["type"] for v in vectors["positive"]}
    types = [_code(row[1]) for row in _spec_table("### 3.2 Message types")]
    assert len(types) == 6
    assert set(types) <= covered


def test_every_frame_type_has_a_vector() -> None:
    vectors = json.loads((REPO / "protocol/test-vectors/frames.json").read_text())
    covered = {v["frame_type"] for v in vectors["encode"]}
    types = [_code(row[1]) for row in _spec_table("### 6.2 Frame types and payloads")]
    assert len(types) == 7
    assert set(types) <= covered


def test_every_mqtt_topic_has_a_schema_and_example() -> None:
    mqtt = REPO / "protocol/mqtt"
    rows = _spec_table("## 10. MQTT bus")
    assert len(rows) == 11
    for row in rows:
        schema_id = _code(row[6])
        name, version = schema_id.split("/")
        stem = f"{name}.v{version}"
        schema = mqtt / f"{stem}.schema.json"
        assert schema.exists(), schema_id
        assert json.loads(schema.read_text())
        examples = list((mqtt / "examples/valid" / stem).glob("*.json"))
        assert examples, f"no valid example for {schema_id}"


def test_spec_topics_match_topics_json() -> None:
    topics = json.loads((REPO / "protocol/mqtt/topics.json").read_text())
    entries = topics["topics"] if isinstance(topics, dict) else topics
    in_json = {
        t["topic"]: (t["qos"], "Yes" if t["retained"] else "No", t["schema"]) for t in entries
    }
    in_spec = {
        _code(row[0]): (int(row[3]), row[4], _code(row[6]))
        for row in _spec_table("## 10. MQTT bus")
    }
    assert in_spec == in_json


def test_plan_urgent_example_is_the_relayed_sos_vector() -> None:
    """The MQTT example for an urgent copy describes exactly the packet in the SOS vector."""
    from fireteam_link.protocol.constants import MsgType, StatusFlag
    from fireteam_link.protocol.packet import UrgentBody, receive_uplink

    vectors = json.loads((REPO / "protocol/test-vectors/packets.json").read_text())
    vector = next(v for v in vectors["positive"] if v["name"] == "sos_relayed_retry")
    example = json.loads(
        (REPO / "protocol/mqtt/examples/valid/fl.up.urgent.v1/plan-example-sos.json").read_text()
    )
    packet = bytes.fromhex(vector["packet_hex"])
    received = receive_uplink(packet, {2: bytes.fromhex(vector["key_hex"])}, 1)
    header, body = received.header, received.body
    assert isinstance(body, UrgentBody)
    assert example["dev_id"] == header.src
    assert example["counter"] == header.counter
    assert example["type"] == MsgType(header.type).name
    assert example["link"]["hop_count"] == header.hop_count
    assert example["link"]["last_hop"] == header.last_hop
    expected = {
        "event_id": body.event_id,
        "attempt": body.attempt,
        "fix_time": body.fix_time,
        "lat_e7": body.lat_e7,
        "lon_e7": body.lon_e7,
        "flags": int(StatusFlag(body.flags)),
    }
    assert example["body"] == expected
