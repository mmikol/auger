"""The generality battery (see datasets.py and pipeline.py). Every dataset runs once per session, in
a process of its own; the tests only read what that run found.

The long dataset (2,000,000 rows) is marked `slow` and skipped unless GENERALITY_SLOW=1:

    AUGER_THREADS=2 ~/.claude-env/bin/lightly .venv/bin/python -m pytest tests/validation/generality -q -p no:cacheprovider
    GENERALITY_SLOW=1 AUGER_THREADS=2 ~/.claude-env/bin/lightly .venv/bin/python -m pytest \\
        tests/validation/generality/test_long.py -q -p no:cacheprovider
"""

from __future__ import annotations


def pytest_configure(config) -> None:
    config.addinivalue_line("markers", "slow: the 2,000,000-row run of the generality battery (set GENERALITY_SLOW=1)")
