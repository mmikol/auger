"""The second blind generality battery (agent blind2, 2026-11-19): datasets the earlier batteries are unlikely to hold
(other calendars, digit scripts, code pages, layouts, shapes, units), each through every stage over the HTTP API.

    test_stage[<dataset>-<stage>]      stages: import, types, values, filter, computed, group, pivot, join, union,
                                       export, code_pandas, code_sql, script, units_<n>

Datasets: datasets.py (made in code, seeded). Driver: drive.py. Known failures: known.py, each xfail(strict=True)
with its finding id (H01 ...) in .build/generality-blind2.md. Runs in a few minutes; no slow flag.
"""

from __future__ import annotations

import json
import os
import resource
import sys
from pathlib import Path

import pytest

from tests.validation.generality_blind2 import datasets, drive, known

DATA = datasets.build_all()


def _cases():
    for name, ds in DATA.items():
        stages = ds.stages or drive.ORDER
        for stage in (*stages, *(f"units_{k + 1}" for k in range(len(ds.units)))):
            reason = known.KNOWN.get((name, stage))
            marks = [pytest.mark.xfail(strict=True, reason=reason)] if reason else []
            yield pytest.param(name, stage, id=f"{name}-{stage}", marks=marks)


@pytest.fixture(scope="module")
def bench(tmp_path_factory):
    made = drive.Bench(tmp_path_factory.mktemp("blind2") / "data")
    yield made
    made.close()
    if os.environ.get("BLIND2_FIGURES"):  # a JSON file for the report: import seconds, script.py peaks, this process's peak
        scale = 1e6 if sys.platform == "darwin" else 1e3
        figures = {
            "import_seconds": {name: round(got.seconds, 2) for name, got in made.loaded.items()},
            "script_peak_mb": {name: round(mb) for name, mb in drive.PEAKS.items()},
            "process_peak_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / scale),
        }
        Path(os.environ["BLIND2_FIGURES"]).write_text(json.dumps(figures, indent=1))


def test_there_are_enough_new_datasets():
    assert len(DATA) >= 25, len(DATA)
    assert len({name for name, _ in known.KNOWN}) <= len(DATA)
    assert all(name in DATA for name, _ in known.KNOWN), [name for name, _ in known.KNOWN if name not in DATA]


@pytest.mark.parametrize("name,stage", list(_cases()))
def test_stage(bench, name, stage, monkeypatch):
    monkeypatch.setattr(bench.settings, "DATA_DIR", bench.folder)  # every test gets a folder of its own (tests/helpers.py)
    ds = DATA[name]
    drive.run(stage, ds, bench.load(ds))
