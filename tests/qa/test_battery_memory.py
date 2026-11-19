"""The generality batteries stay within memory (agent memory, wave 16).

Both battery packages (tests/validation/generality and tests/validation/generality_blind) run in a pytest process of
their own, the way the coordinator's full run reaches them; the peak resident size (ru_maxrss) of that process and of
its largest child (the 3,000-column process, script.py runs, Python workers) must stay under the bounds below. In the
full run of 2026-11-18 the process that ran the blind battery peaked at 9.4 GB; the bounds keep every test process
under 4 GB with room for the Mac's way of counting memory a process has freed (docs/SETTINGS.md "Memory").
Whether the batteries' stages pass is their own tests' business; this only weighs them.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from app import setting_names

ROOT = Path(__file__).resolve().parents[2]
BOUND_SELF_MB = 2_500  # the pytest process that runs both packages: 2,975 MB before agent memory's fixes, 2,095 MB after (Mac)
BOUND_CHILD_MB = 3_500  # its largest child (the 3,000-column process): 2.8 GB before, 2,313 MB after
PACKAGES = ["tests/validation/generality", "tests/validation/generality_blind"]


def test_the_batteries_stay_under_their_memory_bounds(tmp_path):
    out = tmp_path / "peak.json"
    env = {key: value for key, value in os.environ.items() if not key.startswith((setting_names.PREFIX, setting_names.OLD_PREFIX, "PYTEST_"))}
    env.update(AUGER_THREADS="2", AUGER_PEAK_OUT=str(out))
    done = subprocess.run(
        [sys.executable, "-m", "pytest", *PACKAGES, "-p", "no:cacheprovider", "-p", "tests.qa.peak_plugin", "-q"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=3600,
    )  # fmt: skip
    assert out.is_file(), (done.stdout[-1500:], done.stderr[-1500:])
    peak = json.loads(out.read_text(encoding="utf-8"))
    assert peak["tests"] > 500, (peak, done.stdout[-1500:])  # the batteries ran, not a collection error
    assert peak["self_mb"] < BOUND_SELF_MB, f"the batteries' process peaked at {peak['self_mb']:,} MB (bound {BOUND_SELF_MB:,} MB)"
    assert peak["child_mb"] < BOUND_CHILD_MB, f"its largest child peaked at {peak['child_mb']:,} MB (bound {BOUND_CHILD_MB:,} MB)"
