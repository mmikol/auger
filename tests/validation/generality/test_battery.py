"""The generality battery: every synthetic dataset of datasets.py through every stage of pipeline.py.

One test per (dataset, stage). A stage that does not apply to a dataset (no date column, ...) is
skipped. A stage that fails today is marked xfail(strict=True) with the id of its finding in
.build/generality.md: when a fix makes it pass, the strict mark turns red and the mark goes.
"""

from __future__ import annotations

import pytest

from tests.validation.generality.datasets import NAMES
from tests.validation.generality.pipeline import STAGES, run_in_process

KNOWN: dict[tuple[str, str], str] = {  # (dataset, stage) -> finding id in .build/generality.md (section C)
    # B01, B05-B12, B14, B15 fixed by the "types" agent (2026-11-18): import and type detection.
    # B16 (Stats of the 1,000-column table) fixed by agent memory (wave 16): the describe is read a part of
    # AUGER_PROFILE_COLUMNS columns at a time.
}
# B03 (wide / script) fixed by agent formulas (code phase 2026-11-18): script.py is pure pandas, read by app/pyread.py
FLAKY: set[tuple[str, str]] = set()  # stages that fail on some runs only: not strict

_ANSWERS: dict[str, dict] = {}


def answer(name: str) -> dict:
    """The run of one dataset, made once per session."""
    if name not in _ANSWERS:
        _ANSWERS[name] = run_in_process(name)
    return _ANSWERS[name]


def _params() -> list:
    found = []
    for name in NAMES:
        for stage in STAGES:
            known = KNOWN.get((name, stage))
            marks = [pytest.mark.xfail(strict=(name, stage) not in FLAKY, reason=known)] if known else []
            found.append(pytest.param(name, stage, id=f"{name}-{stage}", marks=marks))
    return found


@pytest.mark.parametrize(("name", "stage"), _params())
def test_stage(name: str, stage: str) -> None:
    entry = answer(name)["stages"][stage]
    if entry["ok"] is None:
        pytest.skip(entry["detail"])
    assert entry["ok"], entry["detail"]


def test_every_known_failure_names_a_dataset_and_a_stage() -> None:
    assert all(name in NAMES and stage in STAGES for name, stage in KNOWN)
