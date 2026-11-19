"""Every setting as one table (agent settings, 2026-11-18; docs/SETTINGS.md, SPEC 44).

The settings that are not limits, in the order of docs/SETTINGS.md, with a short label each; tools/settings_doc.py writes
auger.env.example from them and from app/config.py's LIMITS. GET /api/settings answers `rows()` as "table", which the
start page's Settings view shows (name, value, source, default).

Where a value came from: the launcher (./auger) names it in AUGER_SOURCES, "KEY:source KEY:source ...", with the
sources "shell" (a variable of the shell it was started from), "auger.env" (the settings file), "derived" (worked out
by the launcher: the container's memory and CPUs from the Colima VM, AUGER_MEMORY and AUGER_PY_MB from the container's
memory) and "compose.yaml" (fixed by compose for the container: AUGER_DATA, AUGER_PORT); a setting it does not name holds
its default. Without the launcher (no AUGER_SOURCES) a setting is "environment" when it is set, else "default".

    PLAIN                         (Plain(key, default, label, reader)...)  reader: "app", "launcher", "script", "shell"
    PLAIN_BY_KEY                  {key: Plain}
    sources(environ=None)         {KEY: source} as AUGER_SOURCES names them
    source(key, environ=None)     the source of one setting
    rows(environ=None)            [{"setting", "value", "source", "default"}]: every setting the app reads, the limits last
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from app import config, setting_names

SOURCES_VARIABLE = "AUGER_SOURCES"
DERIVED = "derived"


@dataclass(frozen=True)
class Plain:
    key: str  # the setting is AUGER_<key>
    default: str  # as auger.env.example writes it; "" when it depends on the computer (the label says how)
    label: str  # one short label (auger.env.example, ./auger settings)
    reader: str  # who reads it: "app" (and the launcher), "launcher", "script" (a downloaded script.py), "shell"


PLAIN: tuple[Plain, ...] = (
    Plain("DATA", "./data", "folder of the EDAs (in the container: /data)", "app"),
    Plain("PORT", "8321", "port of the page, this computer only", "app"),
    Plain("THREADS", "", "DuckDB threads per open EDA; default min(4, cores)", "app"),
    Plain("MEMORY", "2GB", "DuckDB memory per open EDA; ./auger up: half of AUGER_CONTAINER_MEMORY", "app"),
    Plain("MAX_UPLOAD_MB", "200", "megabytes one file may have", "app"),
    Plain("PY_SECONDS", "60", "seconds one run of Python code may take", "app"),
    Plain("PY_MB", "2048", "megabytes one run of Python code may hold; ./auger up: a third of AUGER_CONTAINER_MEMORY", "app"),
    Plain("WORDS", "", "JSON file of your own words (app/locale_words.py)", "app"),
    Plain("UNITS", "", "JSON file of more units (app/units.py)", "app"),
    Plain("CODE_PAGES", "", "code pages a text file that is not UTF-8 may be in, best first; default: docs/SETTINGS.md", "app"),  # agent readers
    Plain("CONTAINER_MEMORY", "", "./auger up: container memory, as 4g or 4608m; default 3/4 of the Colima VM", "launcher"),
    Plain("CONTAINER_CPUS", "", "./auger up: container CPUs; default the Colima VM's CPUs", "launcher"),
    Plain("NO_OPEN", "", "1: ./auger up does not open the browser", "launcher"),
    Plain("FILES", "", "folder a downloaded script.py reads its files from; default the script's folder", "script"),
    Plain("ENV_FILE", "", "the settings file ./auger reads; default auger.env; in the shell only", "shell"),
)  # fmt: skip
PLAIN_BY_KEY = {plain.key: plain for plain in PLAIN}
CONTAINER_KEYS = ("CONTAINER_MEMORY", "CONTAINER_CPUS")  # the app shows them; the launcher hands them to compose


def sources(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """{KEY: source} as the launcher named them in AUGER_SOURCES ("THREADS:shell PAGE_ROWS:auger.env")."""
    environ = os.environ if environ is None else environ
    named: dict[str, str] = {}
    for part in (environ.get(SOURCES_VARIABLE) or "").split():
        key, _, where = part.partition(":")
        if key and where:
            named[key] = where
    return named


def source(key: str, environ: Mapping[str, str] | None = None) -> str:
    """Where the value of AUGER_<key> came from. Under the launcher (AUGER_SOURCES is set, even to nothing) a setting
    it does not name holds its default (the launcher may have written that default out, as it does AUGER_DATA)."""
    environ = os.environ if environ is None else environ
    named = sources(environ)
    if key in named:
        return named[key]
    if SOURCES_VARIABLE in environ:
        return "default"
    return "environment" if setting_names.get(key, environ) is not None else "default"


FIXED = (DERIVED, "compose.yaml")  # a value the launcher worked out, or the container's own: it is its own default


def _row(key: str, value: object, default: object, environ: Mapping[str, str] | None) -> dict:
    where = source(key, environ)
    return {"setting": setting_names.name(key), "value": value, "source": where, "default": value if where in FIXED else default}


def rows(environ: Mapping[str, str] | None = None) -> list[dict]:
    """Every setting the app reads, with its value, source and default: the settings of the start (as the app holds
    them now), the files of words and units, the container's memory and CPUs (as the launcher handed them in; None
    when the app runs without a container), then every limit."""
    held = config.settings
    values = {
        "DATA": (str(held.DATA_DIR), str((config.REPO_ROOT / "data").resolve())),
        "PORT": (held.PORT, config.DEFAULTS["PORT"]),
        "THREADS": (held.THREADS, config.DEFAULTS["THREADS"]),
        "MEMORY": (held.MEMORY, config.DEFAULTS["MEMORY"]),
        "MAX_UPLOAD_MB": (held.MAX_UPLOAD_MB, config.DEFAULTS["MAX_UPLOAD_MB"]),
        "PY_SECONDS": (held.PY_SECONDS, config.DEFAULTS["PY_SECONDS"]),
        "PY_MB": (held.PY_MB, config.DEFAULTS["PY_MB"]),
        "WORDS": (config.WORDS_FILE, None),
        "UNITS": (config.UNITS_FILE, None),
        "CODE_PAGES": (config.CODE_PAGES, config.CODE_PAGES_DEFAULT),  # agent readers (app/code_pages.py)
    }
    for key in CONTAINER_KEYS:
        values[key] = (setting_names.get(key, environ), None)
    listed = [_row(key, value, default, environ) for key, (value, default) in values.items()]
    listed += [_row(limit.name, getattr(config.limits, limit.name), limit.default, environ) for limit in config.LIMITS]
    return listed
