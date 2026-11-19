"""Settings read once from the environment (compose.yaml and the launcher set them): AUGER_<NAME>, or the name it had
before the rename, CROSSDOCK_<NAME> (app/setting_names.py reads both; the new one wins).

Read them through the shared object, `from app.config import settings`, at the time of use, so
that tests can point `settings.DATA_DIR` at a temporary folder.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import duckdb

from app import setting_names

REPO_ROOT = Path(__file__).resolve().parent.parent


class BadSetting(SystemExit):
    """A setting the app cannot run with. Raised while the app starts, it ends the start with its
    message alone (Python prints the message of a SystemExit, without a traceback)."""


def _int(key: str, default: int, low: int, high: int) -> int:
    """An integer setting (AUGER_<key>) kept within sane bounds; text that is not a number means the default."""
    try:
        return max(low, min(high, int(setting_names.get(key) or default)))
    except ValueError:
        return default


def memory_problem(value: str) -> str | None:
    """Why DuckDB cannot run with `value` as its memory limit, in plain words; None when it can.

    Asked of DuckDB itself, on a database in memory that is closed again at once: a value it
    cannot read ("plenty", "80%") would otherwise fail every time a case is opened, where the
    failure looks like a damaged database file.
    """
    try:
        duckdb.connect(":memory:", config={"memory_limit": value}).close()
    except duckdb.Error:
        return (
            f'The memory setting {setting_names.said("MEMORY")} is "{value}", which the database cannot work with. '
            "Set it to an amount of memory such as 2GB or 800MB (or remove it), then start Auger again."
        )
    return None


def _memory(value: str) -> str:
    """The memory limit, refused here and now when DuckDB cannot use it."""
    problem = memory_problem(value)
    if problem:
        raise BadSetting(problem)
    return value


@dataclass
class Settings:
    DATA_DIR: Path  # cases live in DATA_DIR/cases/<case id>
    THREADS: int  # DuckDB worker threads for each open case
    MEMORY: str  # DuckDB memory limit for each open case, e.g. "2GB"
    MAX_UPLOAD_MB: int  # largest file accepted in one upload
    PORT: int
    PY_SECONDS: int  # wall-clock seconds one run of Python code may take (app/pyrun.py)
    PY_MB: int  # megabytes of memory it may hold


# The defaults of the settings above, by key (agent settings: GET /api/settings and app/settings_table.py show them).
# Under `./auger up` the launcher sets MEMORY and PY_MB from the container's memory when they are not set
# (docs/SETTINGS.md "Container").
DEFAULTS: dict[str, int | str] = {
    "THREADS": min(4, os.cpu_count() or 2), "MEMORY": "2GB", "MAX_UPLOAD_MB": 200, "PORT": 8321, "PY_SECONDS": 60, "PY_MB": 2048,
}  # fmt: skip


def load() -> Settings:
    """Settings from the AUGER_* environment variables (or their old names, CROSSDOCK_*). BadSetting for a memory
    limit DuckDB cannot read."""
    return Settings(
        DATA_DIR=Path(setting_names.get("DATA") or REPO_ROOT / "data").expanduser().resolve(),
        THREADS=_int("THREADS", int(DEFAULTS["THREADS"]), 1, 64),
        MEMORY=_memory(setting_names.get("MEMORY") or str(DEFAULTS["MEMORY"])),
        MAX_UPLOAD_MB=_int("MAX_UPLOAD_MB", int(DEFAULTS["MAX_UPLOAD_MB"]), 1, 4096),
        PORT=_int("PORT", int(DEFAULTS["PORT"]), 1, 65535),
        PY_SECONDS=_int("PY_SECONDS", int(DEFAULTS["PY_SECONDS"]), 1, 3600),
        PY_MB=_int("PY_MB", int(DEFAULTS["PY_MB"]), 64, 1_048_576),
    )


settings = load()


# ---------------------------------------------------------------- limits (agent "limits", 2026-11-18)
# Every limit a user can meet with ordinary data, read once from AUGER_<NAME> (or CROSSDOCK_<NAME>, its name before the
# rename) with today's value as the default.
# A value that is not a number, or is outside the range given here, stops the start with a message that names the
# setting (nothing is clamped quietly). docs/SETTINGS.md lists them; GET /api/settings hands them to the page.
# A module that copies one into a constant at its top (`TABLE_LIMIT = limits.TABLES_KEPT`) reads it at import.
# A message that reports a limit names the number and the setting: `limit_said("BUILD_SECONDS")` ->
# "60 seconds (AUGER_BUILD_SECONDS)".


@dataclass(frozen=True)
class Limit:
    name: str  # attribute of `limits`; the setting is AUGER_<name>
    default: int | float  # today's value; a float default makes a setting that takes decimals
    low: int | float
    high: int | float
    unit: str  # how the number is said: "rows", "seconds" ...
    bounds: str  # what it bounds (docs/SETTINGS.md, GET /api/settings)
    page: bool = False  # the page reads it as well (app/static/js/limits.js)

    @property
    def setting(self) -> str:
        return setting_names.name(self.name)


LIMITS: tuple[Limit, ...] = (
    # building and reading tables
    Limit("BUILD_SECONDS", 60.0, 1, 3600, "seconds", "one build of a table (a step, a join, a group by) before it is stopped"),
    Limit("TABLES_KEPT", 60, 2, 10_000, "tables", "built tables kept per EDA; the least recently used are dropped and built again when needed"),
    Limit("READ_SECONDS", 30.0, 1, 3600, "seconds", "one read (rows, values, profile, charts, SQL, join preview, checks) before it is stopped"),
    Limit("PREVIEW_ROWS", 20, 1, 1000, "rows", "rows a step's preview shows", page=True),
    Limit("PREVIEW_EXAMPLES", 5, 1, 100, "examples", "before / after examples a step's preview gives"),
    Limit("PREVIEW_POOL", 1000, 10, 1_000_000, "cells", "changed cells per column a preview draws its examples from"),
    Limit("PAGE_ROWS", 200, 1, 100_000, "rows", "rows in one page of the table when the page does not ask for a number", page=True),
    Limit("PAGE_MAX", 1000, 1, 100_000, "rows", "most rows one page of the table returns", page=True),
    Limit("BUILD_WAIT_SECONDS", 0.4, 0, 60, "seconds", "how long a change waits for its builds before it answers; the rest shows as building"),
    # finding values
    Limit("SEARCH_VALUES_MAX", 3000, 10, 1_000_000, "values", "a column with more different values is not searched by Find value"),
    Limit("SEARCH_SAMPLE_ROWS", 20_000, 100, 10_000_000, "rows", "rows read first to tell such columns apart"),
    Limit("SEARCH_HITS", 8, 1, 1000, "hits", "hits Find value lists when the page does not ask for a number"),
    Limit("SEARCH_HITS_MAX", 50, 1, 10_000, "hits", "most hits Find value lists"),
    Limit("SEARCH_MIN_CHARS", 2, 1, 20, "characters", "characters typed before Find value searches", page=True),
    Limit("VALUES_LISTED", 200, 1, 100_000, "values", "values a column's value list (Is in, Not in, the value map) asks for", page=True),
    Limit("VALUES_MAX", 10_000, 1, 1_000_000, "values", "most values one value list returns"),
    # charts and views
    Limit("CHART_CATEGORIES", 50, 2, 10_000, "values", "values along a chart's axis when the chart names no number; the rest are one bar Other"),
    Limit("CHART_TOP_MAX", 200, 2, 10_000, "values", "most values along a chart's axis", page=True),
    Limit("CHART_BUCKETS", 400, 2, 100_000, "buckets", "time buckets or ranges along an axis"),
    Limit("CHART_SERIES", 8, 2, 100, "series", "series of a split chart, Other included; above 8 the page's colours repeat", page=True),
    Limit("CHART_GRID", 40, 2, 1000, "rows", "rows of a heat map, columns of a chart table"),
    Limit("CHART_MEASURES", 6, 1, 100, "measures", "measures one chart shows", page=True),
    Limit("CHART_POINTS", 2000, 10, 1_000_000, "points", "points of a scatter chart; more rows are sampled"),
    Limit("HIST_BINS", 20, 2, 10_000, "bins", "bins of a histogram when it names no number", page=True),
    Limit("HIST_BINS_MAX", 200, 2, 10_000, "bins", "most bins of a histogram", page=True),
    Limit("TABLE_VIEW_ROWS", 20, 1, 10_000, "rows", "rows a Table view shows when it names no number", page=True),
    Limit("TABLE_VIEW_ROWS_MAX", 200, 1, 10_000, "rows", "most rows a Table view shows", page=True),
    Limit("PIVOT_ROWS", 200, 1, 100_000, "rows", "rows a Pivot view reads when it names no number"),
    Limit("PIVOT_ROWS_MAX", 1000, 1, 100_000, "rows", "most rows a Pivot view shows", page=True),
    Limit("HEADER_BARS", 12, 2, 100, "bars", "bars of the small chart in a column header", page=True),
    Limit("HEADER_TOP", 5, 1, 100, "values", "most common values the small chart of a text column shows; the rest are one bar", page=True),
    Limit("PICKER_OPTIONS", 200, 10, 100_000, "options", "options a picker lists before it asks for typing", page=True),
    Limit("PASTE_CELLS", 5000, 1, 1_000_000, "cells", "cells one paste into the table may change", page=True),
    # tables made by steps
    Limit("PIVOT_VALUES", 60, 1, 10_000, "values", "different values a Pivot turns into columns"),
    Limit("PIVOT_COLUMNS", 240, 1, 100_000, "columns", "columns a Pivot may make (values x measures)"),
    Limit("CROSS_JOIN_ROWS", 5_000_000, 1, 10_000_000_000, "rows", "rows a Cross join may make"),
    Limit("JOIN_PREVIEW_CELLS", 1_000_000, 1000, 1_000_000_000, "cells", "cells of a big table a join preview first compares"),
    Limit("JOIN_SUGGEST_SECONDS", 0.5, 0, 60, "seconds", "how long one call for suggested joins keeps starting on pairs of tables"),
    Limit("JOIN_PAIR_SECONDS", 2.0, 0.1, 600, "seconds", "a pair of tables slower than this to compare is not suggested"),
    Limit("JOIN_SUGGESTIONS", 6, 0, 1000, "links", "suggested joins drawn at once"),
    Limit("SEQUENCE_ROWS", 1_000_000, 1, 1_000_000_000, "rows", "rows a sequence of numbers or dates may have"),
    Limit("TYPED_ROWS", 5000, 1, 1_000_000, "rows", "rows typed by hand in one step"),
    Limit("GAPS_ROWS", 200_000, 1, 1_000_000_000, "rows", "rows a Group by with its empty groups may have"),
    Limit("JSON_SAMPLE_CELLS", 1000, 1, 10_000_000, "cells", "filled cells read to list the keys of a JSON column"),
    Limit("JSON_KEYS", 500, 1, 100_000, "keys", "keys of a JSON column listed"),
    Limit("JSON_LIST_POSITIONS", 20, 1, 10_000, "positions", "positions of a JSON list listed"),
    Limit("TRANSPOSE_ROWS", 200, 1, 100_000, "rows", "rows a table may have to be transposed"),
    Limit("CORRELATE_COLUMNS", 30, 2, 1000, "columns", "number columns compared pair by pair"),
    Limit("CASE_WHEN_MAX", 50, 1, 10_000, "conditions", "conditions of one Case when step"),
    Limit("PAD_MAX", 200, 1, 100_000, "characters", "length text may be padded to"),
    Limit("PLACES_MAX", 12, 1, 38, "places", "decimal places of Round and of number formats"),
    Limit("TEXT_LENGTH_MAX", 1_000_000, 1, 1_000_000_000, "characters", "length of text a step may make"),
    # Python
    Limit("CODE_CHARS", 200_000, 100, 100_000_000, "characters", "code typed into one node (the app's own generated code is never refused)"),
    Limit("CODE_RUN_ROWS", 50, 1, 100_000, "rows", "rows a trial run of code hands back when the page does not ask for a number"),
    Limit("CODE_RUN_ROWS_MAX", 500, 1, 100_000, "rows", "most rows a trial run of code hands back"),
    Limit("PY_RUNS_KEPT", 40, 1, 100_000, "runs", "stored runs of Python code per EDA; the least recently used are run again when needed"),
    Limit("PY_FAILURES_KEPT", 200, 1, 100_000, "runs", "failed runs remembered so they are not tried again"),
    Limit("PY_PRINTED_LINES", 200, 1, 100_000, "lines", "lines of print() output kept per run"),
    Limit("PY_PRINTED_WIDTH", 2000, 10, 1_000_000, "characters", "characters kept of one printed line"),
    Limit("SCRIPT_SAMPLE_ROWS", 100_000, 100, 1_000_000_000, "rows", "rows of a file the check of a script's reading code runs on"),
    # SQL, export
    Limit("SQL_ROWS", 200, 1, 100_000, "rows", "rows the SQL console shows when it does not ask for a number", page=True),
    Limit("SQL_ROWS_MAX", 1000, 1, 100_000, "rows", "most rows the SQL console shows"),
    Limit("EXPORT_SECONDS", 120.0, 1, 36_000, "seconds", "one statement of an export before it is stopped"),
    # the EDA and its parts
    Limit("UNDO_STEPS", 100, 1, 100_000, "steps", "undo steps kept per EDA"),
    Limit("UNDO_MB", 20, 1, 100_000, "MB", "memory the undo steps of one EDA may hold"),
    Limit("NAME_EDA_CHARS", 80, 10, 10_000, "characters", "an EDA's name", page=True),
    Limit("NAME_TABLE_CHARS", 60, 10, 10_000, "characters", "a table's or a step's name", page=True),
    Limit("NAME_VALUE_CHARS", 40, 10, 10_000, "characters", "the name of a named value or a saved formula", page=True),
    Limit("OPEN_EDAS", 3, 1, 1000, "EDAs", "EDAs whose database is kept open at once; others reopen when used"),
    Limit("ZIP_ENTRIES", 5000, 1, 10_000_000, "entries", "entries of an EDA file (.zip) that is imported"),
    Limit("ZIP_FACTOR", 20, 1, 10_000, "times", "an imported EDA may unpack to this many times AUGER_MAX_UPLOAD_MB"),
    Limit("SAVED_STEPS", 100, 1, 100_000, "steps", "steps copied or saved at once"),
    Limit("CHECKS_MAX", 50, 1, 100_000, "checks", "checks on one table"),
    Limit("VALUE_LIST_MAX", 1000, 1, 1_000_000, "values", "values of one named list"),
    Limit("FORMULA_ARGS", 10, 1, 1000, "arguments", "arguments of one saved formula"),
    Limit("PROFILE_TOP", 8, 1, 1000, "values", "most common values a column's profile lists"),
    Limit("PROFILE_BINS", 12, 2, 1000, "bars", "bars of a number column's profile"),
    Limit("PROFILE_DATE_BUCKETS", 24, 2, 1000, "bars", "bars of a date column's profile"),
    Limit("PROFILE_BINS_MAX", 50, 2, 10_000, "ranges", "most ranges a column is cut into"),
    Limit("PROFILE_COLUMNS", 50, 1, 10_000, "columns", "columns read in one query of a profile, of Stats and the Describe table, and of the check of a script's reading code"),
)  # fmt: skip


def _limit_value(limit: Limit) -> int | float:
    """The value of one limit from its environment variable; BadSetting for text that is no number
    of the right kind or a number outside the limit's range."""
    raw = (setting_names.get(limit.name) or "").strip()
    if not raw:
        return limit.default
    decimals = isinstance(limit.default, float)
    try:
        value: int | float = float(raw) if decimals else int(raw.replace("_", ""))
    except ValueError:
        value = float("nan")
    if not limit.low <= value <= limit.high:  # NaN fails this too
        kind = "a number" if decimals else "a whole number"
        raise BadSetting(
            f'The setting {setting_names.said(limit.name)} is "{raw}"; it must be {kind} from {limit.low:,} to {limit.high:,} ({limit.unit}). '
            f"Change it (or remove it to use {limit.default:,}), then start Auger again."
        )
    return value


class Limits:
    """The limits as attributes: `limits.PAGE_ROWS`. Tests may set an attribute for a while."""

    def __init__(self) -> None:
        for limit in LIMITS:
            setattr(self, limit.name, _limit_value(limit))


LIMIT_BY_NAME = {limit.name: limit for limit in LIMITS}
limits = Limits()


def limit_said(name: str, value: int | float | None = None, unit: str | None = None) -> str:
    """A limit as a message names it: "60 seconds (AUGER_BUILD_SECONDS)"; `unit` in place of the
    limit's own word ("different values")."""
    limit = LIMIT_BY_NAME[name]
    value = getattr(limits, name) if value is None else value
    number = f"{value:,.1f}".rstrip("0").rstrip(".") if isinstance(value, float) else f"{value:,}"
    unit = unit or (limit.unit[:-1] if value == 1 and limit.unit.endswith("s") else limit.unit)
    return f"{number} {unit} ({limit.setting})"


def setting_said(name: str) -> str:
    """One of the settings above the limits as a message names it: "2,048 MB (AUGER_PY_MB)"."""
    value = getattr(settings, name)
    unit = {"MAX_UPLOAD_MB": "MB", "PY_MB": "MB", "PY_SECONDS": "seconds", "THREADS": "threads"}.get(name, "")
    number = f"{value:,}" if isinstance(value, int) else str(value)
    return f"{number}{' ' + unit if unit else ''} ({setting_names.name(name)})"


# ---------------------------------------------------------------- import and type detection (agent "types", 2026-11-18)
# The limits of reading files and working out column types (generality.md D, L06-L20), in the registry above: they join
# LIMITS, `limits` and LIMIT_BY_NAME, so GET /api/settings, docs/SETTINGS.md and `limit_said` know them like the others.
# WORDS_FILE: an optional JSON file of the user's own words (yes / no, blanks, totals labels, units, months, weekdays,
# currencies, column-name words) added to app/locale_words.py; it is checked when the app starts.

TYPE_LIMITS: tuple[Limit, ...] = (
    Limit("FILE_COLUMNS", 2000, 1, 100_000, "columns", "columns one row of a text file may have; a wider row is not loaded and is listed in the receipt"),
    Limit("LINE_CHARS", 8_000_000, 1000, 1_000_000_000, "characters", "characters of one line of a text file; a longer line is not loaded and is listed in the receipt"),
    Limit("RECORD_CHARS", 4_000_000, 1000, 1_000_000_000, "characters", "characters of one row whose quoted cells run over several lines"),
    Limit("SNIFF_LINES", 200, 2, 1_000_000, "lines", "lines of a text file that decide its delimiter"),
    Limit("LAYOUT_ROWS", 250, 10, 1_000_000, "rows", "rows read from the top of a table to find its header, title lines and merged cells"),
    Limit("HEADER_ROWS", 50, 1, 100_000, "rows", "rows from the top that may hold the column names"),
    Limit("SHEET_BLOCKS", 50, 1, 100_000, "blocks", "blocks of rows one sheet is cut into at gaps of blank rows; with more gaps it is read as one block"),
    Limit("TOTALS_COLUMNS", 40, 1, 100_000, "columns", "number columns added up to confirm a totals row"),
    Limit("TYPES_SECONDS", 60.0, 1, 3600, "seconds", "working out the types of one table's columns before the table is added as text"),
    Limit("RAW_ROWS_MAX", 1000, 1, 1_000_000, "rows", "rows of a file the import settings show from either end"),
    Limit("FILE_NAME_CHARS", 200, 20, 10_000, "characters", "characters kept of a file's name"),
    Limit("TYPE_FIT_PERCENT", 95, 50, 100, "percent", "share of a column's filled cells that must read as a type for the column to get it"),
    Limit("TYPE_HINT_PERCENT", 60, 1, 100, "percent", "share above which a column that stays text is noted as mostly a type"),
    Limit("TYPE_SHAPES", 2000, 10, 1_000_000, "shapes", "different shapes (digits as 9) of one column's values looked at to propose its type"),
    Limit("TYPE_CELL_BYTES", 80, 16, 10_000, "bytes", "a longer cell is neither a number nor a date"),
    Limit("ID_LENGTH", 6, 2, 100, "characters", "an identifier found by its values alone has this many characters or more, all of one length"),
    Limit("ID_DISTINCT_PERCENT", 90, 1, 100, "percent", "share of an identifier's values (found by its values alone) that are different"),
    Limit("ID_MIN_VALUES", 20, 1, 1_000_000, "cells", "filled cells a column needs before its values alone make it an identifier"),
    Limit("ID_DIGITS", 16, 2, 100, "digits", "digits from which a whole number is kept as text (a number keeps 15 exactly)"),
    Limit("DATE_FORMATS_MAX", 60, 1, 10_000, "formats", "date formats one column may be read with"),
    Limit("SERIAL_FIRST_YEAR", 1990, 1900, 2100, "year", "first year whose spreadsheet day numbers (46096 = 2026-03-15) a date column is taken to hold"),
    Limit("SERIAL_LAST_YEAR", 2050, 1900, 2100, "year", "last such year"),
)  # fmt: skip
LIMITS = LIMITS + TYPE_LIMITS
LIMIT_BY_NAME.update({_limit.name: _limit for _limit in TYPE_LIMITS})
for _limit in TYPE_LIMITS:
    setattr(limits, _limit.name, _limit_value(_limit))
WORDS_FILE: str | None = (setting_names.get("WORDS") or "").strip() or None  # AUGER_WORDS, app/locale_words.py


# ---------------------------------------------------------------- units (agent "units", 2026-11-18)
# The Standardize units step and the read behind its form (app/ops_units.py, app/api/units.py). The units themselves are
# data in app/units.py; AUGER_UNITS names an optional JSON file of more units (read by app/units.py when first needed).

UNIT_LIMITS: tuple[Limit, ...] = (
    Limit("UNIT_MAP_MAX", 500, 1, 100_000, "spellings", "spellings the unit map of one Standardize units step may list"),
    Limit("UNIT_SPELLINGS", 200, 1, 100_000, "spellings", "different unit spellings of a column the Standardize units form lists, most common first"),
    Limit("UNIT_MENU_PERCENT", 50, 1, 100, "percent", "share of a text column's filled cells that must read as a number and a known unit for its menu to offer Standardize units"),
)  # fmt: skip
LIMITS = LIMITS + UNIT_LIMITS
LIMIT_BY_NAME.update({_limit.name: _limit for _limit in UNIT_LIMITS})
for _limit in UNIT_LIMITS:
    setattr(limits, _limit.name, _limit_value(_limit))
UNITS_FILE: str | None = (setting_names.get("UNITS") or "").strip() or None  # AUGER_UNITS; app/units.py reads it (again when it changes)


# ---------------------------------------------------------------- limits (agent "limits"), continued


def cut_note(name: str, shown: int, total: int, what: str = "") -> str | None:
    """The short note a page shows where a limit cut what it shows: "First 1,000 of 5,230 cells
    (AUGER_JSON_SAMPLE_CELLS)"; None when nothing was cut."""
    if total <= shown:
        return None
    unit = what or LIMIT_BY_NAME[name].unit
    return f"First {shown:,} of {total:,} {unit} ({LIMIT_BY_NAME[name].setting})"


# ---------------------------------------------------------------- filters (agent "filters", 2026-11-18)
# Filtering from the data on the page (app/static/js/views/data/column-filter.js, js/grid-filters.js): cells picked in the
# table below become one Filter node of In lists. The page reads the limit (js/limits.js) and says when a pick reached it.

FILTER_LIMITS: tuple[Limit, ...] = (
    Limit("PICK_CELLS", 10_000, 1, 1_000_000, "cells", "cells of the table below one pick (click, Shift+click, drag) may hold for Keep / Remove", page=True),
)  # fmt: skip
LIMITS = LIMITS + FILTER_LIMITS
LIMIT_BY_NAME.update({_limit.name: _limit for _limit in FILTER_LIMITS})
for _limit in FILTER_LIMITS:
    setattr(limits, _limit.name, _limit_value(_limit))


# ---------------------------------------------------------------- trash (agent "crud", 2026-11-18)
# A deleted EDA moves, whole, to DATA_DIR/trash (app/trash.py): the start page lists it under Deleted, with Restore and
# Delete permanently. It is removed for good this many days after it was deleted.

CRUD_LIMITS: tuple[Limit, ...] = (
    Limit("TRASH_DAYS", 30, 1, 36_500, "days", "days a deleted EDA stays in the trash (Deleted on the start page) before it is removed for good", page=True),
)  # fmt: skip
LIMITS = LIMITS + CRUD_LIMITS
LIMIT_BY_NAME.update({_limit.name: _limit for _limit in CRUD_LIMITS})
for _limit in CRUD_LIMITS:
    setattr(limits, _limit.name, _limit_value(_limit))


# ---------------------------------------------------------------- free positions (agent "drag", 2026-11-18)
# Nodes dragged in the Horizontal layout of Flow and Map are kept per table and view (app/arrange.py, SPEC 39). A position
# is a whole number of px from the place the automatic layout starts at, at most this far in any direction.

DRAG_LIMITS: tuple[Limit, ...] = (
    Limit("CANVAS_PX", 100_000, 1_000, 10_000_000, "px", "how far from the start of the canvas a node can be dragged (Flow and Map, Horizontal)", page=True),
)  # fmt: skip
LIMITS = LIMITS + DRAG_LIMITS
LIMIT_BY_NAME.update({_limit.name: _limit for _limit in DRAG_LIMITS})
for _limit in DRAG_LIMITS:
    setattr(limits, _limit.name, _limit_value(_limit))


# ---------------------------------------------------------------- metric view (agent "metric", 2026-11-18)
# The Metric view (app/metrics.py, SPEC 45): one or more numbers worked out over the rows that flow into a view step,
# each shown as a card. A spec with more metrics than this is refused on the way in, with the number and the setting.

METRIC_LIMITS: tuple[Limit, ...] = (
    Limit("METRIC_CARDS", 20, 1, 1_000, "metrics", "metrics one Metric view shows, each a card", page=True),
)  # fmt: skip
LIMITS = LIMITS + METRIC_LIMITS
LIMIT_BY_NAME.update({_limit.name: _limit for _limit in METRIC_LIMITS})
for _limit in METRIC_LIMITS:
    setattr(limits, _limit.name, _limit_value(_limit))


# ---------------------------------------------------------------- memory at scale (agent "memory", 2026-11-18)
# What keeps memory bounded on wide and long tables (app/memory.py, docs/SETTINGS.md "Memory"). DuckDB keeps a table it
# has just made in memory until it writes it into db.duckdb (a checkpoint), and cannot move such a table out of memory
# to make room; Auger writes them once they hold UNWRITTEN_MB. BATCH_CELLS bounds the rows handed between DuckDB and
# Python at a time (the Arrow files of a Python run).

MEMORY_LIMITS: tuple[Limit, ...] = (
    Limit("UNWRITTEN_MB", 64, 1, 1_048_576, "MB", "tables DuckDB holds in memory only, not yet written into db.duckdb, before Auger writes them there (they cannot be moved out of memory until then)"),
    Limit("BATCH_CELLS", 2_000_000, 1_000, 1_000_000_000, "cells", "cells of one batch of rows handed between DuckDB and Python (a Python run's input)"),
)  # fmt: skip
LIMITS = LIMITS + MEMORY_LIMITS
LIMIT_BY_NAME.update({_limit.name: _limit for _limit in MEMORY_LIMITS})
for _limit in MEMORY_LIMITS:
    setattr(limits, _limit.name, _limit_value(_limit))


# ---------------------------------------------------------------- type decisions (agent "infer", 2026-11-18)
# A column name only breaks a tie the values leave (app/infer.py, SPEC 30): whole numbers under a name that reads as an
# identifier stay text, unless the values are quantities - below zero, with decimals, or repeating and spread thin over
# their range. Keys repeat too, but fill their range (1 to 50, every one used); this is how thin "spread thin" is.

INFER_LIMITS: tuple[Limit, ...] = (
    Limit("ID_FILL_PERCENT", 50, 1, 100, "percent", "repeating whole numbers under a name that reads as an identifier are quantities when they run from single digits up and their different values are fewer than this share of the whole numbers from the smallest to the largest"),
)  # fmt: skip
LIMITS = LIMITS + INFER_LIMITS
LIMIT_BY_NAME.update({_limit.name: _limit for _limit in INFER_LIMITS})
for _limit in INFER_LIMITS:
    setattr(limits, _limit.name, _limit_value(_limit))


# ---------------------------------------------------------------- code pages (agent "readers", 2026-11-18)
# A text file that is not UTF-8 (nor UTF-16 / UTF-32) is read in the code page that reads it best (app/code_pages.py).
# CODE_PAGES: the candidates, best first, as names Python knows (windows-1250, iso-8859-2, koi8-r, shift_jis, gbk ...);
# AUGER_CODE_PAGES replaces the whole list. A name Python does not know stops the start with a sentence naming it.

READER_LIMITS: tuple[Limit, ...] = (
    Limit("CODE_PAGE_SAMPLE_KB", 16, 1, 1_000_000, "KB", "kilobytes of the lines holding bytes beyond ASCII read to tell the code page of a text file that is not UTF-8"),
    Limit("CODE_PAGE_ODD_WEIGHT", 4.0, 0, 1000, "times", "how much more an odd character (an undecodable byte, a sign inside a word, two scripts in one word) counts against a code page than a letter no language of the text uses"),
    Limit("CODE_PAGE_ORDER_WEIGHT", 0.05, 0, 100, "points", "how much the order of AUGER_CODE_PAGES counts between two code pages that read alike"),
    Limit("HEADER_REPEATS_MAX", 10_000, 1, 10_000_000, "rows", "rows repeating the header removed from one table's data; more stay as data and the import says so"),
)  # fmt: skip
LIMITS = LIMITS + READER_LIMITS
LIMIT_BY_NAME.update({_limit.name: _limit for _limit in READER_LIMITS})
for _limit in READER_LIMITS:
    setattr(limits, _limit.name, _limit_value(_limit))
CODE_PAGES_DEFAULT = (
    "windows-1252, windows-1250, windows-1251, windows-1253, windows-1254, windows-1255, windows-1256, windows-1257, "
    "windows-1258, cp874, gb18030, cp950, cp932, cp949, euc-jp, koi8-r, koi8-u, iso-8859-2, iso-8859-5, iso-8859-7, "
    "iso-8859-9, iso-8859-8, iso-8859-6, iso-8859-13, iso-8859-4, iso-8859-10, iso-8859-15, iso-8859-16, iso-8859-3, "
    "iso-8859-14, iso-8859-11, iso-8859-1, mac-roman"
)


def _code_pages(value: str) -> str:
    """The code pages a text file may be in, checked now: a name Python does not know stops the start."""
    from app import code_pages  # the module that knows the names; it reads this module only when used

    bad = []
    for name in value.split(","):
        if name.strip():
            try:
                code_pages.label(name)
            except ValueError as error:
                bad.append(str(error))
    if bad or not value.strip():
        why = "; ".join(bad) or "it names none"
        raise BadSetting(
            f"The setting {setting_names.said('CODE_PAGES')} cannot be used: {why}. Name code pages Python knows, "
            "separated by commas (windows-1250, iso-8859-2, gbk ...), or remove it, then start Auger again."
        )
    return value


CODE_PAGES: str = _code_pages(setting_names.get("CODE_PAGES") or CODE_PAGES_DEFAULT)  # AUGER_CODE_PAGES, app/code_pages.py
