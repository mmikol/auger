"""A pytest plugin for tests/qa/test_battery_memory.py: at the end of the session it writes, to the file AUGER_PEAK_OUT
names, the peak resident size of the pytest process and of its largest child (MB) and how many tests ran.

    python -m pytest <paths> -p tests.qa.peak_plugin
"""

from __future__ import annotations

import json
import os
import resource
import sys

_ran = {"tests": 0}


def pytest_runtest_logreport(report) -> None:  # noqa: ANN001 - pytest's own hook
    if report.when == "call":
        _ran["tests"] += 1


def pytest_sessionfinish(session, exitstatus) -> None:  # noqa: ANN001, ARG001 - pytest's own hook
    target = os.environ.get("AUGER_PEAK_OUT")
    if not target:
        return
    scale = 1 if sys.platform == "darwin" else 1024  # ru_maxrss: bytes on a Mac, kilobytes on Linux
    own = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 1e6
    child = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * scale / 1e6
    with open(target, "w", encoding="utf-8") as out:
        json.dump({"self_mb": round(own), "child_mb": round(child), "tests": _ran["tests"]}, out)
