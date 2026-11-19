"""QA: every limit is a setting (clean-up wave, agent limits, 2026-11-18).

Every limit lives in app/config.py, read from AUGER_<NAME> with a range; docs/SETTINGS.md and auger.env.example (the
settings file, every setting commented out) list every one (tools/settings_doc.py writes both); GET /api/settings hands them to the page, and
app/static/js/limits.js starts from the same defaults; a value out of range stops the start with the setting's name.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import LIMITS, LIMIT_BY_NAME, cut_note, limit_said, limits
from tools import settings_doc

ROOT = Path(__file__).resolve().parents[2]


def test_settings_md_and_the_example_settings_file_list_every_limit_as_the_tool_writes_them():
    assert settings_doc.written() == settings_doc.table(), "run: .venv/bin/python tools/settings_doc.py --write"
    example = settings_doc.EXAMPLE.read_text(encoding="utf-8")
    assert example == settings_doc.example(), "run: .venv/bin/python tools/settings_doc.py --write"
    for limit in LIMITS:
        assert f"`{limit.setting}`" in settings_doc.DOC.read_text(encoding="utf-8")
        assert f"\n# {limit.setting}=" in example


def test_every_limit_has_a_unique_name_a_default_in_range_and_words():
    assert len({limit.name for limit in LIMITS}) == len(LIMITS) == len(LIMIT_BY_NAME)
    for limit in LIMITS:
        assert re.fullmatch(r"[A-Z][A-Z0-9_]*", limit.name), limit.name
        assert limit.low <= limit.default <= limit.high, limit.name
        assert getattr(limits, limit.name) == limit.default, f"{limit.setting} is set in this environment"
        assert limit.unit and len(limit.bounds) > 10, limit.name


def test_messages_name_the_number_and_the_setting():
    assert limit_said("BUILD_SECONDS") == "60 seconds (AUGER_BUILD_SECONDS)"
    assert limit_said("CROSS_JOIN_ROWS") == "5,000,000 rows (AUGER_CROSS_JOIN_ROWS)"
    assert limit_said("BUILD_WAIT_SECONDS") == "0.4 seconds (AUGER_BUILD_WAIT_SECONDS)"
    assert limit_said("PAD_MAX", 1) == "1 character (AUGER_PAD_MAX)"
    assert cut_note("JSON_SAMPLE_CELLS", 1000, 5230) == "First 1,000 of 5,230 cells (AUGER_JSON_SAMPLE_CELLS)"
    assert cut_note("JSON_SAMPLE_CELLS", 1000, 1000) is None


@pytest.mark.parametrize("value, why", [("0", "outside"), ("abc", "not a number"), ("2.5", "not whole"), ("100001", "above")])
def test_a_value_the_app_cannot_use_stops_the_start_and_names_the_setting(value, why):
    done = subprocess.run(
        [sys.executable, "-c", "import app.config"], cwd=ROOT, capture_output=True, text=True, timeout=60,
        env={"PATH": "", "AUGER_PAGE_ROWS": value, "AUGER_DATA": str(ROOT / "nowhere")},
    )  # fmt: skip
    assert done.returncode != 0, why
    assert f'The setting AUGER_PAGE_ROWS is "{value}"; it must be a whole number from 1 to 100,000 (rows).' in done.stderr


def test_a_value_in_range_is_used():
    done = subprocess.run(
        [sys.executable, "-c", "from app.config import limits; print(limits.PAGE_ROWS, limits.BUILD_WAIT_SECONDS)"],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
        env={"PATH": "", "AUGER_PAGE_ROWS": "350", "AUGER_BUILD_WAIT_SECONDS": "1.5", "AUGER_DATA": str(ROOT / "nowhere")},
    )  # fmt: skip
    assert done.stdout.split() == ["350", "1.5"], done.stderr


def test_the_page_reads_the_limits_and_starts_from_the_same_defaults(client):
    answer = client.get("/api/settings").json()
    assert {entry["name"] for entry in answer["limits"]} == {limit.name for limit in LIMITS}
    assert all(answer["values"][limit.name] == getattr(limits, limit.name) for limit in LIMITS)
    assert {entry["setting"] for entry in answer["settings"]} == {f"AUGER_{name}" for name in ("MAX_UPLOAD_MB", "MEMORY", "THREADS", "PY_SECONDS", "PY_MB")}
    page = (ROOT / "app" / "static" / "js" / "limits.js").read_text(encoding="utf-8")
    defaults = dict(re.findall(r"^  ([A-Z_]+): (\d+),$", page, re.M))
    for limit in LIMITS:
        if limit.page:
            assert int(defaults.get(limit.name, -1)) == limit.default, f"js/limits.js has no default for {limit.name}"
    assert all(name in LIMIT_BY_NAME or name == "MAX_UPLOAD_MB" for name in defaults)
