"""The blind generality battery: 36 datasets of their own (tests/validation/generality_blind/datasets.py)
through every stage of kit.STAGES, plus the stages only some datasets have (kit.SPECIAL).

Run: AUGER_THREADS=2 ~/.claude-env/bin/lightly .venv/bin/python -m pytest tests/validation/generality_blind -p no:cacheprovider
Results and findings: .build/generality-blind.md. A known failure is xfail(strict=True, reason="Gnn")
through known.KNOWN; when a fix makes it pass, remove its line there.
"""

from __future__ import annotations

import pytest

from tests.validation.generality_blind import datasets, kit
from tests.validation.generality_blind.known import KNOWN

SPECIAL_FOR = {
    "join2": ("jp_sales", "br_vendas"),
    "units": ("mixed_units",),
    "units_split": ("mixed_units",),
    "currency": ("mixed_currency", "currency_signs"),
    "json": ("nested_json",),
    "unpivot": ("pivot_report",),
    "lines": ("prose_txt",),
}


def _params() -> list:
    out = []
    for name in datasets.DATASETS:
        stages = list(kit.STAGES) + [s for s, owners in SPECIAL_FOR.items() if name in owners]
        for stage in stages:
            mark = KNOWN.get((name, stage))
            marks = [pytest.mark.xfail(strict=True, reason=mark)] if mark else []
            out.append(pytest.param(name, stage, marks=marks, id=f"{name}-{stage}"))
    return out


@pytest.mark.parametrize("name, stage", _params())
def test_stage(api: kit.Api, built, name: str, stage: str) -> None:
    b = built(name)
    (kit.STAGES.get(stage) or kit.SPECIAL[stage])(api, b)
