"""The long dataset: 2,000,000 rows x 8 columns (about 120 MB of CSV) through the stages that make
sense at that size (pipeline.run_long). Slow: skipped unless GENERALITY_SLOW=1. Its time and peak
memory are in .build/generality.md (section C)."""

from __future__ import annotations

import os

import pytest

from tests.validation.generality.pipeline import run_in_process

STAGES = ("import", "rows", "types", "filter", "group", "histogram", "stats", "export", "code_steps", "script")
KNOWN: dict[str, str] = {}  # stage -> finding id in .build/generality.md (B13 fixed: the read check runs on a sample)

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(os.environ.get("GENERALITY_SLOW") != "1", reason="the 2,000,000-row run: set GENERALITY_SLOW=1"),
]
_ANSWER: dict = {}


def answer() -> dict:
    if not _ANSWER:
        _ANSWER.update(run_in_process("long", timeout=3600))
    return _ANSWER


@pytest.mark.parametrize(
    "stage", [pytest.param(s, marks=[pytest.mark.xfail(strict=True, reason=KNOWN[s])] if s in KNOWN else []) for s in STAGES]
)
def test_long_stage(stage: str) -> None:
    entry = answer()["stages"][stage]
    if entry["ok"] is None:
        pytest.skip(entry["detail"])
    assert entry["ok"], entry["detail"]


def test_long_time_and_memory_are_reported() -> None:
    """Printed for the report (run with -s); fails only when the run gave no numbers at all."""
    metrics = answer()["metrics"]
    print(f"\nlong: {metrics}")
    assert metrics.get("seconds"), metrics
