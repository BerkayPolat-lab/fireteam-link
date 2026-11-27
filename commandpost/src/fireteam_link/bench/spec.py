"""The shape of a bench check, shared by the Phase 2 and Phase 3 criteria (decision 0031)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

Measurements = Mapping[str, Any]
Evaluation = tuple[bool, list[str]]


@dataclass(frozen=True)
class CheckSpec:
    requirement: str
    title: str
    criteria: dict[str, Any]
    evaluate: Callable[[Measurements], Evaluation]
    phase: int = 2
