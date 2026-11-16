"""Smoke test: every command-post package imports cleanly."""

import importlib

import pytest

SUBPACKAGES = ["ingest", "state", "outbox", "api", "storage", "bus"]


@pytest.mark.parametrize("name", SUBPACKAGES)
def test_subpackage_imports(name: str) -> None:
    module = importlib.import_module(f"fireteam_link.{name}")
    assert module.__doc__
