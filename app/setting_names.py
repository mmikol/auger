"""Setting names: AUGER_<KEY>, and the names the settings had before the app was renamed (agent rename, 2026-11-18).

The app was called Crossdock until 2026-11-18 and its settings were CROSSDOCK_<KEY>. Every setting is now read as
AUGER_<KEY> first and, when that holds no text, as CROSSDOCK_<KEY>, so an environment written before the rename keeps
working; when both are set, AUGER_<KEY> wins. When any CROSSDOCK_* variable is set, the app prints one line at start
(app/main.py) that lists the old names in use and their new forms; the launcher (./auger) prints the same line.
This module holds the only reading of the old names in app/ (tests/qa/test_no_old_name.py allows it here).

    PREFIX, OLD_PREFIX                  "AUGER_", "CROSSDOCK_"
    name(key) -> str                    "AUGER_<key>": the name a message gives a setting
    get(key, environ=None) -> str|None  the value of AUGER_<key>, else of CROSSDOCK_<key>; None when neither holds text
    said(key, environ=None) -> str      the setting as a refusal names it: "AUGER_<key>", or "CROSSDOCK_<key> (now
                                        AUGER_<key>)" when the value came from the old name
    old_in_use(environ=None)            [(old name, new name, new name also set)] for every CROSSDOCK_* set, sorted
    old_names_line(environ=None)        the one line said at start, or None when no old name is set
"""

from __future__ import annotations

import os
from collections.abc import Mapping

PREFIX = "AUGER_"
OLD_PREFIX = "CROSSDOCK_"


def name(key: str) -> str:
    return PREFIX + key


def _set(environ: Mapping[str, str], variable: str) -> str | None:
    value = environ.get(variable)
    return value if value is not None and value.strip() else None


def get(key: str, environ: Mapping[str, str] | None = None) -> str | None:
    """The text of the setting `key`: AUGER_<key> when it holds any, else CROSSDOCK_<key>, else None."""
    environ = os.environ if environ is None else environ
    new = _set(environ, PREFIX + key)
    return new if new is not None else _set(environ, OLD_PREFIX + key)


def said(key: str, environ: Mapping[str, str] | None = None) -> str:
    """The setting as a refusal of its value names it: the variable the value was read from."""
    environ = os.environ if environ is None else environ
    if _set(environ, PREFIX + key) is None and _set(environ, OLD_PREFIX + key) is not None:
        return f"{OLD_PREFIX}{key} (now {PREFIX}{key})"
    return PREFIX + key


def old_in_use(environ: Mapping[str, str] | None = None) -> list[tuple[str, str, bool]]:
    """Every CROSSDOCK_* variable that is set (even to nothing), with its new name and whether that is set too."""
    environ = os.environ if environ is None else environ
    found = sorted(variable for variable in environ if variable.startswith(OLD_PREFIX))
    return [(old, PREFIX + old[len(OLD_PREFIX) :], _set(environ, PREFIX + old[len(OLD_PREFIX) :]) is not None) for old in found]


def old_names_line(environ: Mapping[str, str] | None = None) -> str | None:
    """"Old setting names in use, still read: CROSSDOCK_DATA -> AUGER_DATA, CROSSDOCK_THREADS -> AUGER_THREADS (not
    used: AUGER_THREADS is set). Rename them to the new names." The launcher writes the same line (./auger)."""
    pairs = old_in_use(environ)
    if not pairs:
        return None
    listed = ", ".join(f"{old} -> {new}" + (f" (not used: {new} is set)" if both else "") for old, new, both in pairs)
    return f"Old setting names in use, still read: {listed}. Rename them to the new names."
