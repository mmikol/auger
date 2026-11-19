"""Shared fixtures. Every test runs in its own temporary DATA_DIR and never touches ./data."""

import os
from pathlib import Path

from tests import data_guard

# The machine is shared: keep DuckDB small in tests, whatever the caller's environment says.
os.environ.setdefault("AUGER_THREADS", "2")
os.environ.setdefault("AUGER_MEMORY", "1GB")

# Before the app is imported: AUGER_DATA (and its name before the rename, when set) point at a temporary folder for
# the whole session, and the run fails at its end when the project's ./data (or the folder the caller named) changed
# (tests/data_guard.py, agent settings).
_GUARD = data_guard.Guard(data_guard.protected(Path(__file__).resolve().parents[1]))
_GUARD.temporary = data_guard.isolate()

from tests.helpers import case, client, data_dir  # noqa: E402, F401 - fixtures, described in tests/helpers.py


def pytest_sessionfinish(session, exitstatus):
    _GUARD.finish(session)
