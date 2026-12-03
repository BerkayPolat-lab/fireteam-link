"""Reuse Phase 5's authenticated ingest fixture, and provide the isolated state rig."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.ingest.conftest import db_path as db_path
from tests.ingest.conftest import linked as linked
from tests.ingest.conftest import rig as rig
from tests.state.harness import StateRig


@pytest.fixture
def srig(db_path: Path) -> Iterator[StateRig]:
    r = StateRig(db_path)
    yield r
    r.close()
