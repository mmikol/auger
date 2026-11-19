"""The catalog: the one description of every step and every kind of table (SPEC 13).

The frontend renders every step form from it and feeds its menus and its search box with it
(`GET /api/catalog`). The server reads the same field kinds to know where column names sit in
the settings of a step or a table, which is what lets a rename follow through (`moved`).

    catalog() -> {"groups": [...], "steps": [entry...], "nodes": [entry...], "views": [entry...],
                  "checks": [entry...], "value_kinds": [{"value", "label"}...]}
                  "checks": the kinds of check a user can set on a table (CHECKS, keyed "kind", group "Checks";
                  app/user_checks.py); "value_kinds": the kinds of named value (app/values.py)
    step(op) -> entry;  node(kind) -> entry             KeyError for a name that is not there
    moved(entry, params, renames) -> params             every column name moved to its new name
    moved_view(params, renames) -> params               the same for the settings of a view step
    free_sql(entry, params) -> [text...]                the SQL a user typed there, which is left alone

An entry:

    {"op" | "kind", "label", "group", "synonyms": [...], "sentence", "fields": [field...], "by_hand"?: true}

`label` is one to three words and `sentence` a handful (a tooltip); with `synonyms` they are the
words a spreadsheet user types to find it ("vlookup" finds Join). Synonyms are lower case; no
label or synonym is used twice, so an exact match names one entry. Field and option labels are
a word or two: an optional "cols" left empty means all that fit, an optional "New name" left
empty gets a made-up name (round, clip and pad then change the column itself).
`group` is one of GROUPS. A view (VIEWS, group "Show") is a board that shows the table where it
stands and changes nothing: every one is the step "view", and its entry carries "params", the
settings a new board of that type starts from ({"type": ...}); it has no fields, since the page
draws those boards itself. The label "Pivot table" names both the board and the kind of table
that "Continue with this table" makes from it. `by_hand` marks what is not started from a menu: cells typed over, rows
deleted in the grid, a file dropped on the window.

A field:

    {"name", "kind", "label", "options"?, "default"?, "families"?, "optional"?, "when"?, "keys"?,
     "new_column"?, "input"?, "bands"?, "numbers"?, "ops"?, "grains"?, "where"?, "source"?}

    name        the key in the step's (or table's) params
    kind        one of FIELD_KINDS, below
    options     for "choice": [{"value", "label"}]
    default     what the server assumes when the param is left out
    families    for "col" / "cols": only columns of these families can be picked
    optional    the param may be left out (for "cols": every column that fits is taken)
    when        {other field: value}: the field is only used, and then needed, while that holds
                ({other field: [value...]}: while any of those choices is made)
    keys        "col" on a "map" whose left side is a column (rename), not a value
    new_column  on a "text" that names the column the step makes (it replaces one of that name)
    input       for a table built from several tables: which of them the columns belong to (0 = first)
    numbers     for "aggs" / "agg": the numbers that can be worked out, [{"value", "label"}] with value
                an AggPart's "agg", or "share" for {"kind": "share", "where": Filter} (the % of rows
                where a condition holds, a rate from 0 to 1 that is shown as a percent). An option may
                carry "families" (the column must be of one of them) and "fields": what the number
                needs besides its column, each a field whose value is stored on the AggPart under its
                name ("p", "weight", "by", "with", "sep"). On a "list" (the `each` of Summarize) the
                options are the calculations that can be done for every column
    where       for "aggs" / "agg": the label of the condition every number can take (an AggPart's
                "where", a Filter): the number is then worked out over the rows that meet it
    grains      for "dims" / "dim": the ways a date can be grouped, [{"value", "label"}] (a Dim's "grain")
    bands       for "dims" / "dim": the address, under the case, that answers round split points for a
                number column to group in ranges (a Dim's "bins"): GET <bands>?col=<column>&n=<ranges>
                -> {"col", "edges": [...]}, with {nid} the table that is summarized
    source      on a "text" or a "map": the address, under the case, whose answer offers the values from
                the data - POST <source> with the form's params (and "at") -> what was found in the
                column (UNITS: the units of the step "units", app/api/units.py). The page draws such a
                field with a picker of those values (views/data/unit-fields.js); the value stays free text

Field kinds, with the shape of the value:

    col       a column name                         cols     [column name...]
    text      a short text                          longtext a long text
    number    a number                              bool     true / false
    choice    one of `options`                      filter   a Filter (SPEC 2.1)
    expr      a DuckDB expression (free SQL)        map      {from: to}
    list      [text...]                             type     {column name: TypeSpec} (SPEC 6)
    names     [new column name...]                  sort     [{"col", "dir": "asc" | "desc"}]
    sets      [{"col", "expr"}]                     edits    [{"rid", "col", "value"}]   (by hand)
    rows      [[cell text | null, ...], ...] in the order of the table's columns   (by hand)
    result    what a condition gives: a typed value (text, number, true / false), {"col": column name}
              or {"expr": a DuckDB expression}
    cases     [{"where": Filter, "then": result}]: the first condition that holds gives its result
    and for tables: pairs [{"left", "right", "op"?}] (left: first table, right: second; "op" is one of the
    field's "ops", [{"value", "label"}], and "=" when left out), dims [Dim...],
    dim (one Dim, SPEC 2.2), aggs [{"name", ...AggPart}], agg (one AggPart, SPEC 2.3), sql (one SELECT),
    colmap {output column: {input table id: column of that table}}

Column names sit in col, cols, filter, sort, sets, type, edits, pairs, dims, dim, aggs, agg, cases,
result and colmap, in the keys of a map with keys = "col", and - when they name a column that is there already
- in names and in a text with new_column. `expr`, `sql` and the {"sql": ...} conditions of a filter are
free SQL: never rewritten.

A `cols` value may be {"families": [family...]} in place of the names: every column of those kinds,
read when the table is built (app/ops_base.py `by_kind`); it names no column, so nothing in it moves.
A `sets` field with new_column holds [{"name", "expr"}]: new columns, not columns that are set. A
filter condition may hold "value_col", another column of the row, in place of "value". A step whose
entry has `cols` (or `order`) and no `col` still reads the `col` an older recipe holds.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Sequence

from app import ops_dates, ops_math, ops_values
from app.sqlutil import norm

GROUPS = ("Clean", "Columns", "Rows", "Calculate", "Reshape", "Combine", "Code", "Show")  # "Code": the Python step and table (app/pyrun.py)
FIELD_KINDS = (
    "col", "cols", "text", "longtext", "number", "bool", "choice", "filter", "expr", "map", "list", "type", "names",
    "sort", "sets", "edits", "pairs", "dims", "dim", "aggs", "agg", "sql", "colmap", "rows", "cases", "result",
)  # fmt: skip
BANDS = "nodes/{nid}/bins"  # where round split points for a number column come from (app/api/profile.py)
UNITS = "nodes/{nid}/units"  # where the units found in a column come from (app/api/units.py): the step "units" reads its options there
_NUMBERS = dict(
    sum="Sum", avg="Mean", median="Median", min="Min", max="Max", count="Count",
    count_distinct="Count distinct", p90="90th percentile",
    stddev="Std dev", var="Variance", first="First", last="Last", mode="Mode", list="List",
    list_distinct="Distinct list", pct="Percentile", product="Product", wavg="Weighted mean",
    at_max="Arg max", at_min="Arg min", corr="Correlation", slope="Slope",
)  # fmt: skip
_GRAINS = dict(
    day="Day", week="Week", month="Month", quarter="Quarter", year="Year", dow="Day of week", hour="Hour of day",
    datehour="Date hour", minute="Minute", second="Second",
)  # fmt: skip
_WHERE = "Where"
_VENN = dict(inner="inner", left="left", right="right", full="full", left_only="left_anti", left_match="left_semi", cross="cross")  # the picture of each way to join  # the condition a number of a summary can take


def _field(name: str, kind: str, label: str, **more: Any) -> dict:
    return {"name": name, "kind": kind, "label": label, **more}


def _options(**labels: str) -> list[dict]:
    return [{"value": value, "label": label} for value, label in labels.items()]


def _entry(key: str, name: str, label: str, group: str, synonyms: list[str], sentence: str, fields: list[dict], **more: Any) -> dict:
    return {key: name, "label": label, "group": group, "synonyms": synonyms, "sentence": sentence, "fields": fields, **more}


_NUM, _DATE = ["int", "decimal"], ["date", "datetime"]
_COL = _field("col", "col", "Column")
_NUMBER = _field("col", "col", "Column", families=_NUM)
_BY = _field("by", "cols", "Partition by", optional=True)
_ORDER = _field("order", "sort", "Order by", optional=True)
_NAME = _field("name", "text", "New name", optional=True, new_column=True)
_COLS = _field("cols", "cols", "Columns")  # several columns, each worked on by itself (a recipe saved earlier holds one "col")
_NUMBERS_IN = _field("cols", "cols", "Columns", families=_NUM)
_BETWEEN = [_field("sep", "text", "Separator", default=", ")]
_NUMBER_FIELDS = {  # what a number of a summary needs besides its column
    "pct": [_field("p", "number", "Percentile")],
    "wavg": [_field("weight", "col", "Weight", families=_NUM)],
    "at_max": [_field("by", "col", "By")],
    "at_min": [_field("by", "col", "By")],
    "corr": [_field("with", "col", "With", families=_NUM)],
    "slope": [_field("with", "col", "Against", families=_NUM)],
    "list": _BETWEEN,
    "list_distinct": _BETWEEN,
}
_NUMBERS_NEED = ("sum", "avg", "median", "p90", "stddev", "var", "pct", "product", "wavg", "corr", "slope")  # a number column


def _numbers(only: Sequence[str] | None = None, **more: str) -> list[dict]:
    """The numbers a summary can work out, as the options of an "aggs" / "agg" field."""
    found = []
    for value, label in {**_NUMBERS, **more}.items():
        if only is None or value in only:
            needs = {"families": _NUM} if value in _NUMBERS_NEED else {}
            fields = {"fields": _NUMBER_FIELDS[value]} if value in _NUMBER_FIELDS else {}
            found.append({"value": value, "label": label, **needs, **fields})
    return found


_EVERY = (
    "sum", "avg", "median", "min", "max", "count", "count_distinct", "p90", "stddev", "var", "first", "last", "mode",
    "product", "list", "list_distinct",
)  # fmt: skip  - ops_reshape.EACH: the numbers that need nothing but a column

STEPS: tuple[dict, ...] = (
    _entry(
        "op", "set_types", "Cast type", "Clean",
        ["change type", "data type", "cast", "astype", "format cells", "convert to number", "convert to date", "text to number", "number stored as text"],
        "Cast columns to another type.",
        [_field("columns", "type", "Column types")],
    ),
    _entry(
        "op", "rename", "Rename columns", "Columns",
        ["rename", "column name", "change header", "relabel column"],
        "Rename columns.",
        [_field("map", "map", "New names", keys="col")],
    ),
    _entry(
        "op", "drop_columns", "Drop columns", "Columns",
        ["delete columns", "remove columns", "hide columns", "remove column"],
        "Drop the selected columns.",
        [_field("cols", "cols", "Columns")],
    ),
    _entry(
        "op", "keep_columns", "Select columns", "Columns",
        ["keep columns", "projection", "choose columns", "keep only these columns"],
        "Keep only the selected columns.",
        [_field("cols", "cols", "Columns")],
    ),
    _entry(
        "op", "reorder_columns", "Reorder columns", "Columns",
        ["move columns", "move column", "arrange columns", "column order", "move to front"],
        "Move columns to the front.",
        [_field("order", "cols", "First")],
    ),
    _entry(
        "op", "edit_cells", "Edit cells", "Clean",
        ["type over", "overwrite a cell", "correct a value", "hand edit"],
        "Overwrite cell values.",
        [_field("edits", "edits", "Cells")],
        by_hand=True,
    ),
    _entry(
        "op", "add_rows", "Insert rows", "Rows",
        ["new rows", "insert row", "new row", "type a row", "append a row", "enter a row by hand"],
        "Rows entered manually.",
        [_field("rows", "rows", "Rows")],
        by_hand=True,
    ),
    _entry(
        "op", "delete_rows", "Delete rows", "Rows",
        ["delete selected rows", "remove selected rows", "delete a row", "remove totals row"],
        "Delete the selected rows.",
        [_field("rids", "list", "Rows")],
        by_hand=True,
    ),
    _entry(
        "op", "filter", "Filter", "Rows",
        ["filter rows", "keep rows", "remove rows", "exclude", "autofilter", "where", "subset", "only rows where"],
        "Keep or drop rows by condition.",
        [
            _field("where", "filter", "Where"),
            _field("mode", "choice", "Mode", options=_options(keep="Keep", remove="Drop"), default="keep"),
        ],
    ),
    _entry(
        "op", "replace", "Replace", "Clean",
        ["find and replace", "search and replace", "substitute", "swap text", "ctrl+h"],
        "Replace text in columns.",
        [
            _field("cols", "cols", "Columns", families=["text"], optional=True),
            _field("find", "text", "Find"),
            _field("with", "text", "Replace with", optional=True),
            _field(
                "mode", "choice", "Match",
                options=_options(exact="Entire value", contains="Substring", chars="Characters", regex="Regex"), default="exact",
            ),
            # Characters swaps each character for the one at its place: capitals always count there (defects-audit 1)
            _field("case_sensitive", "bool", "Case sensitive", default=False, when={"mode": ["exact", "contains", "regex"]}),
        ],
    ),
    _entry(
        "op", "map_values", "Map values", "Clean",
        ["change values", "recode", "relabel values", "merge labels", "merge spellings", "fix spelling", "standardize spelling", "rename a value", "group values"],
        "Map values to new values.",
        [_COL, _field("map", "map", "Values")],
    ),
    _entry(
        "op", "text", "Trim / case", "Clean",
        [
            "clean text", "trim", "trim spaces", "remove spaces", "upper case", "lower case", "proper case", "capitalize", "tidy text",
            "sentence case", "remove accents", "strip accents", "unicode normalize", "empty to blank", "nullify empty",
        ],
        "Trim whitespace, change case.",
        [
            _field("cols", "cols", "Columns", families=["text"], optional=True),
            _field(
                "fn", "choice", "Function",
                options=_options(
                    trim="Trim", clean="Collapse whitespace", upper="Upper case", lower="Lower case", title="Title case",
                    sentence="Sentence case", accents="Strip accents", blank="Empty to null",
                ),
                default="trim",
            ),
        ],
    ),
    _entry(
        "op", "fill", "Fill nulls", "Clean",
        ["fill blanks", "fillna", "fill down", "fill up", "fill empty cells", "replace blanks", "default value", "forward fill", "impute", "fill with average"],
        "Fill null cells.",
        [
            _COLS,
            _field(
                "mode", "choice", "Method",
                options=_options(value="Constant", down="Forward fill", up="Backward fill", avg="Mean", median="Median", common="Mode"),
                default="value",
            ),
            _field("value", "text", "Value", when={"mode": "value"}),
            _BY,
        ],
    ),
    _entry(  # app/ops_units.py; the units themselves are data in app/units.py
        "op", "units", "Standardize units", "Clean",
        [
            "convert units", "unit conversion", "kg to lb", "uom", "unit of measure", "mixed units", "standardise units",
            "split value and unit", "number and unit",
        ],
        "Convert mixed units to one unit.",
        [
            _field("col", "col", "Column", families=["text", "int", "decimal"]),
            _field("mode", "choice", "Mode", options=_options(convert="Convert", split="Split value / unit"), default="convert"),
            _field("units_from", "choice", "Unit in", options=_options(cell="Same column", column="Unit column"), default="cell", when={"mode": "convert"}),
            _field("unit_col", "col", "Unit column", families=["text"], when={"mode": "convert", "units_from": "column"}),
            _field("to", "text", "Target unit", source=UNITS, when={"mode": "convert"}),
            _field("decimal", "choice", "Decimal mark", options=_options(auto="Auto", point="Point", comma="Comma"), default="auto"),
            _field("map", "map", "Unit map", optional=True, source=UNITS, when={"mode": "convert"}),
            _field("name", "text", "New name", optional=True, new_column=True),
            _field("unit_name", "text", "New unit column", optional=True, new_column=True),
        ],
    ),
    _entry(
        "op", "split", "Split column", "Columns",
        ["text to columns", "split", "delimiter", "separate", "split by comma", "split string", "split by pattern", "split every n characters", "chunk"],
        "Split a column by delimiter.",
        [
            _COL,
            _field("mode", "choice", "Split by", options=_options(text="Delimiter", pattern="Regex", width="Fixed width"), default="text"),
            _field("by", "text", "Delimiter", when={"mode": "text"}),
            _field("pattern", "text", "Regex", when={"mode": "pattern"}),
            _field("width", "number", "Width", when={"mode": "width"}),
            _field("into", "names", "New names"),
        ],
    ),
    _entry(
        "op", "json_fields", "Extract JSON", "Columns",
        [
            "pull from json", "json", "parse json", "json_extract", "extract struct fields", "extract many struct fields", "flatten struct",
            "array elements to columns", "get struct field", "json_normalize", "nested values", "list item to column",
        ],
        "JSON fields as columns.",
        [
            _COL,
            _field("fields", "map", "Fields"),
            _field("prefix", "text", "Prefix", optional=True),
            _field("sep", "text", "Separator", default="_"),
        ],
    ),
    _entry(
        "op", "merge_columns", "Concatenate", "Columns",
        ["combine columns", "concat", "combine text", "join text", "textjoin", "ampersand"],
        "Concatenate columns as text.",
        [
            _field("cols", "cols", "Columns"),
            _field("sep", "text", "Separator", default=" "),
            _field("name", "text", "New name", new_column=True),
        ],
    ),
    _entry(
        "op", "formula", "Computed column", "Calculate",
        [
            "calculated column", "formula", "calculate", "new column", "add column", "compute", "expression",
            "apply expression", "apply multiple expressions", "apply to multiple columns", "mutate", "with column",
        ],
        "A column from an expression.",
        [
            _field("to", "choice", "Output", options=_options(one="New column", each="Per column"), default="one"),
            _field("name", "text", "New name", new_column=True, when={"to": "one"}),
            _field("cols", "cols", "Columns", optional=True, when={"to": "each"}),
            _field("expr", "expr", "Expression"),
            _field("suffix", "text", "Suffix", optional=True, when={"to": "each"}),
            _field("after", "col", "After", optional=True, when={"to": "one"}),
            _field("more", "sets", "More columns", optional=True, new_column=True, when={"to": "one"}),
        ],
    ),
    _entry(
        "op", "update", "Update", "Calculate",
        ["set values", "conditional update", "update where", "change values where"],
        "Set values where a condition holds.",
        [_field("set", "sets", "Set"), _field("where", "filter", "Where", optional=True)],
    ),
    _entry(
        "op", "dedupe", "Deduplicate", "Rows",
        [
            "remove duplicates", "duplicates", "dedupe", "distinct", "unique rows", "repeated rows", "exact copies",
            "drop duplicates", "keep duplicates", "find duplicates", "only duplicates",
        ],
        "Drop duplicate rows.",
        [
            _field("keys", "cols", "Keys", optional=True),
            _field(
                "keep", "choice", "Keep",
                options=_options(first="First", last="Last", repeats="Duplicates only", singles="Unique only"), default="first",
            ),
            _field("order", "sort", "Order by", optional=True, when={"keep": ["first", "last"]}),
        ],
    ),
    _entry(
        "op", "sort", "Sort", "Rows",
        ["sort rows", "order by", "ascending", "descending", "a to z", "largest first"],
        "Order rows by columns.",
        [_field("by", "sort", "Sort by")],
    ),
    _entry(
        "op", "running", "Cumulative sum", "Calculate",
        ["running total", "cumsum", "running average", "running count", "cumulative", "cumulative %", "running %", "running max", "running min", "cummax", "year to date", "pareto", "cumulative product", "cumprod", "running median", "running distinct count"],
        "Cumulative sum, mean, min, max.",
        [
            _NUMBER,
            _field("fn", "choice", "Function", options=_options(sum="Sum", avg="Mean", count="Count", min="Min", max="Max", pct="Percent of total", median="Median", product="Product", distinct="Count distinct"), default="sum"),
            _BY, _ORDER, _NAME,
        ],
    ),
    _entry(
        "op", "number_rows", "Row number", "Calculate",
        ["index", "row id", "counter", "sequence", "number rows", "row_number"],
        "Sequential number per row.",
        [_BY, _ORDER, _NAME],
    ),
    _entry(
        "op", "moving", "Rolling window", "Calculate",
        [
            "moving average", "rolling average", "rolling sum", "moving sum", "smooth", "rolling median", "rolling max", "rolling min", "rolling count",
            "rolling spread", "trailing average", "last 7 days", "centered average", "window function", "aggregate over window",
        ],
        "Aggregate over a rolling window.",
        [
            _NUMBER,
            _field(
                "fn", "choice", "Function",
                options=_options(avg="Mean", sum="Sum", min="Min", max="Max", count="Count", median="Median", spread="Std dev"),
                default="avg",
            ),
            _field("span", "choice", "Window", options=_options(rows="Rows", time="Time"), default="rows"),
            _field("n", "number", "Size"),
            _field("unit", "choice", "Unit", options=_options(minutes="Minutes", hours="Hours", days="Days", weeks="Weeks", months="Months"), default="days", when={"span": "time"}),
            _field("centre", "bool", "Centered", default=False),
            _field("partial", "bool", "Partial windows", default=False),
            _BY, _ORDER, _NAME,
        ],
    ),
    _entry(
        "op", "shift", "Lag / Lead", "Calculate",
        ["previous / next row", "lag", "lead", "previous row", "next row", "previous value", "next value", "prior row", "offset", "nth value", "first_value", "last_value", "first in group", "last in group"],
        "Value at a row offset.",
        [
            _COL,
            _field("fn", "choice", "Function", options=_options(prev="Lag", next="Lead", first="First value", last="Last value", nth="Nth value"), default="prev"),
            _field("n", "number", "Offset", default=1, when={"fn": ["prev", "next", "nth"]}),
            _BY, _ORDER, _NAME,
        ],
    ),
    _entry(
        "op", "change", "Difference", "Calculate",
        ["change from previous", "difference from previous", "diff", "percent change", "growth", "period over period", "delta"],
        "Difference or percent change between rows.",
        [
            _NUMBER,
            _field("fn", "choice", "Type", options=_options(amount="Difference", percent="Percent change"), default="amount"),
            _field("n", "number", "Periods", default=1),
            _BY, _ORDER, _NAME,
        ],
    ),
    _entry(
        "op", "rank", "Rank", "Calculate",
        ["ranking", "position", "order number", "dense rank", "percent rank", "percentile rank", "percentrank", "percent_rank", "cume_dist", "cumulative distribution", "ntile", "equal groups"],
        "Rank rows by a column.",
        [
            _field("col", "col", "By"),
            _field("dir", "choice", "Order", options=_options(desc="Descending", asc="Ascending"), default="desc"),
            _field(
                "ties", "choice", "Method",
                options=_options(
                    share="Rank", dense="Dense rank", row="Row number", percent="Percent rank", cumulative="Cumulative distribution",
                    groups="Ntile",
                ),
                default="share",
            ),
            _field("n", "number", "Tiles", default=4, when={"ties": "groups"}),
            _BY, _NAME,
        ],
    ),
    _entry(
        "op", "top_rows", "Top N", "Rows",
        ["top / bottom rows", "bottom n", "largest rows", "smallest rows", "top 10", "head", "top rows", "first n rows", "nlargest", "nsmallest", "limit"],
        "First N rows by order.",
        [_field("order", "sort", "Order by"), _field("n", "number", "N"), _BY],  # an older recipe holds "col" and "which"
    ),
    _entry(
        "op", "share", "Percent of total", "Calculate",
        ["% of total", "share of total", "proportion", "difference from average", "vs average", "contribution", "group total", "group average", "total per group", "transform"],
        "Percent of total, group aggregates.",
        [
            _NUMBER,
            _field(
                "fn", "choice", "Function",
                options=_options(
                    percent="Percent of total", diff="Deviation from mean", sum="Group sum", avg="Group mean", count="Group count", min="Group min",
                    max="Group max", median="Group median",
                ),
                default="percent",
            ),
            _BY, _NAME,
        ],
    ),
    _entry(
        "op", "scale", "Normalize", "Calculate",
        ["standardize", "standardise", "scale", "normalise", "z-score", "zscore", "min-max", "rescale", "distance from average"],
        "Min-max or z-score.",
        [
            _NUMBER,
            _field("how", "choice", "Method", options=_options(range="Min-max", spread="Z-score"), default="range"),
            _BY, _NAME,
        ],
    ),
    _entry(
        "op", "flag_unusual", "Flag outliers", "Calculate",
        ["flag unusual", "outliers", "unusual values", "extreme values", "anomalies", "far from average", "iqr"],
        "True for outliers.",
        [
            _NUMBER,
            _field("how", "choice", "Method", options=_options(spread="Z-score", fence="IQR"), default="spread"),
            _field("k", "number", "Threshold", default=3, when={"how": "spread"}),
            _BY, _NAME,
        ],
    ),
    _entry(
        "op", "sample", "Sample", "Rows",
        ["random sample", "random rows", "subsample", "sample rows"],
        "Random rows, seeded.",
        [
            _field("how", "choice", "Unit", options=_options(rows="Rows", percent="Percent"), default="rows"),
            _field("n", "number", "Size"),
            _field("seed", "number", "Seed", default=1),
            _BY,
        ],
    ),
    _entry(
        "op", "keep_frequent", "Most frequent", "Rows",
        ["keep most common", "top values", "most common values", "top categories"],
        "Rows of the N most frequent values.",
        [_COL, _field("n", "number", "N")],
    ),
    _entry(
        "op", "bands", "Bin", "Calculate",
        ["bands", "bins", "bucket", "buckets", "binning", "ranges", "quartiles", "deciles", "cut", "histogram groups"],
        "Bin a numeric column.",
        [
            _NUMBER,
            _field("how", "choice", "Method", options=_options(width="Equal width", count="Quantile", edges="Custom edges"), default="width"),
            _field("n", "number", "Bins", default=4),
            _field("edges", "list", "Edges", when={"how": "edges"}, optional=True),
            _NAME,
        ],
    ),
    _entry(
        "op", "date_part", "Date part", "Calculate",
        [
            "year", "quarter", "month", "week number", "weekday", "day of week", "start of month", "start of week", "hour", "minute", "day of year",
            "end of month", "eomonth", "last day of month", "start of year", "end of quarter", "end of year", "truncate date", "date_trunc", "unix time", "epoch",
        ],
        "Extract or truncate a date.",
        [
            _field("cols", "cols", "Columns", families=_DATE),
            _field("part", "choice", "Part", options=_options(**{key: label for key, (_, label) in ops_values._PARTS.items()}), default="month"),
            _NAME,
        ],
    ),
    _entry(
        "op", "date_diff", "Date difference", "Calculate",
        [
            "datedif", "days between", "days between dates", "age", "duration", "lead time", "weeks between", "months between", "hours between",
            "minutes between", "years between", "days until today", "days since", "time difference", "timestamp difference", "timedelta",
        ],
        "Interval between two dates.",
        [
            _field("col", "col", "Start", families=_DATE),
            _field("against", "choice", "End", options=_options(column="Column", date="Date", today="Today"), default="column"),
            _field("to", "col", "End column", families=_DATE, when={"against": "column"}),
            _field("date", "text", "Date", when={"against": "date"}, optional=True),
            _field(
                "unit", "choice", "Unit",
                options=_options(days="Days", weeks="Weeks", months="Months", years="Years", hours="Hours", minutes="Minutes", seconds="Seconds"),
                default="days",
            ),
            _NAME,
        ],
    ),
    _entry(
        "op", "date_add", "Date add", "Calculate",
        ["add to date", "add days", "add months", "add years", "subtract days", "edate", "dateadd", "date_add", "date plus days", "due date", "add time", "timestamp add", "offset date"],
        "Add an interval to a date.",
        [
            _field("col", "col", "Column", families=_DATE),
            _field("amount", "choice", "Amount", options=_options(number="Constant", column="Column"), default="number"),
            _field("n", "number", "Value", when={"amount": "number"}, optional=True),
            _field("other", "col", "Other column", families=_NUM, when={"amount": "column"}),
            _field("unit", "choice", "Unit", options=_options(**{unit: unit.capitalize() for unit in ops_dates.ADD_UNITS}), default="days"),
            _NAME,
        ],
    ),
    _entry(
        "op", "date_text", "Format date", "Calculate",
        ["date as text", "date format", "date to text", "strftime", "to_char", "date_format", "text of a date", "year-month", "format timestamp"],
        "Format a date as text.",
        [
            _field("col", "col", "Column", families=_DATE),
            _field("format", "choice", "Format", options=_options(**{key: example for key, (_, example) in ops_dates.FORMATS.items()}), default="iso"),
            _field("pattern", "text", "Pattern", when={"format": "custom"}),
            _NAME,
        ],
    ),
    _entry(
        "op", "time_zone", "Convert time zone", "Calculate",
        ["time zone", "timezone", "change time zone", "utc to local", "local time", "tz_convert", "at time zone", "convert_timezone", "from utc timestamp"],
        "Convert a timestamp between zones.",
        [
            _field("col", "col", "Column", families=["datetime"]),
            _field("from", "choice", "From", options=_options(**ops_dates.ZONES), default="UTC"),
            _field("to", "choice", "To", options=_options(**ops_dates.ZONES), default="America/New_York"),
            _NAME,
        ],
    ),
    _entry(
        "op", "if_else", "Case when", "Calculate",
        ["if", "if then", "ifs", "if / else", "nested if", "switch", "conditional column", "case", "case statement", "np.where", "iif", "if else"],
        "A value chosen by conditions.",
        [
            _field("name", "text", "New name", new_column=True),
            _field("cases", "cases", "When"),  # an older recipe holds where1, then1 ... where3, then3
            _field("otherwise", "result", "Else", optional=True),
        ],
    ),
    _entry(
        "op", "math", "Arithmetic", "Calculate",
        [
            "add", "subtract", "multiply", "divide", "plus", "minus", "times", "math", "power", "exponent", "square root", "sqrt", "log", "ln",
            "exp", "mod", "modulo", "remainder", "negate", "sign", "km to miles", "celsius to fahrenheit", "unit converter",
        ],
        "Arithmetic on a number column.",
        [
            _NUMBER,
            _field("fn", "choice", "Function", options=_options(**ops_math.MATH_LABELS), default="plus"),
            _field("with", "choice", "Operand", options=_options(number="Constant", column="Column"), default="number", when={"fn": list(ops_math.BINARY)}),
            _field("n", "number", "Value", when={"fn": list(ops_math.BINARY), "with": "number"}, optional=True),
            _field("other", "col", "Other column", families=_NUM, when={"fn": list(ops_math.BINARY), "with": "column"}),
            _field(
                "units", "choice", "Units",
                options=_options(**{key: f"{a} to {b}" for key, (a, b, _) in ops_math.CONVERSIONS.items()}),
                default="km_miles", when={"fn": "convert"},
            ),
            _NAME,
        ],
    ),
    _entry(
        "op", "random", "Random number", "Calculate",
        ["rand", "randbetween", "random", "random()", "uniform random", "normal random", "bell curve", "shuffle key", "np.random"],
        "Random number per row, seeded.",
        [
            _field("how", "choice", "Distribution", options=_options(unit="Uniform", whole="Integer", bell="Normal"), default="unit"),
            _field("low", "number", "Min", default=1, when={"how": "whole"}),
            _field("high", "number", "Max", default=100, when={"how": "whole"}),
            _field("mean", "number", "Mean", default=0, when={"how": "bell"}),
            _field("spread", "number", "Std dev", default=1, when={"how": "bell"}),
            _field("seed", "number", "Seed", default=1),
            _NAME,
        ],
    ),
    _entry(
        "op", "round", "Round", "Calculate",
        ["round up", "round down", "floor", "ceiling", "mround", "absolute value", "abs", "decimal places"],
        "Round, floor, ceiling, absolute value.",
        [
            _NUMBERS_IN,
            _field("fn", "choice", "Function", options=_options(round="Round", floor="Floor", ceil="Ceiling", abs="Absolute value"), default="round"),
            _field("places", "number", "Decimal places", default=0),
            _field("multiple", "number", "Multiple of", optional=True),
            _NAME,
        ],
    ),
    _entry(
        "op", "clip", "Clip", "Calculate",
        ["cap values", "clamp", "winsorize", "limit values", "floor and ceiling limits", "minimum and maximum"],
        "Clip values to bounds.",
        [_NUMBERS_IN, _field("low", "number", "Lower", optional=True), _field("high", "number", "Upper", optional=True), _NAME],
    ),
    _entry(
        "op", "extract", "Substring", "Columns",
        [
            "text before", "text after", "text between", "left of", "right of", "extract text", "mid", "left", "right",
            "first characters", "last characters", "regexp_extract", "regexp", "extract pattern", "extract all matches", "str.extract",
        ],
        "Substring by delimiter, position, regex.",
        [
            _COL,
            _field(
                "part", "choice", "Part",
                options=_options(
                    before="Before delimiter", after="After delimiter", between="Between delimiters", first="Left", last="Right",
                    **{"from": "From position"}, pattern="Regex", all="All regex matches",
                ),
                default="before",
            ),
            _field("find", "text", "Delimiter", when={"part": ["before", "after", "between"]}),
            _field("end", "text", "End delimiter", when={"part": "between"}),
            _field("n", "number", "Length", when={"part": ["first", "last"]}),
            _field("start", "number", "Start", when={"part": "from"}),
            _field("length", "number", "Length", when={"part": "from"}, optional=True),
            _field("pattern", "text", "Regex", when={"part": ["pattern", "all"]}),
            _field("group", "number", "Capture group", when={"part": "pattern"}, default=0),
            _field("sep", "text", "Separator", when={"part": "all"}, default=", "),
            _NAME,
        ],
    ),
    _entry(
        "op", "text_flag", "Contains", "Columns",
        ["contains text", "starts with", "ends with", "has text", "search text"],
        "True where text matches.",
        [
            _COL,
            _field("how", "choice", "Match", options=_options(contains="Contains", starts="Starts with", ends="Ends with"), default="contains"),
            _field("find", "text", "Text"),
            _field("case_sensitive", "bool", "Case sensitive", default=False),
            _NAME,
        ],
    ),
    _entry(
        "op", "text_length", "Length", "Columns",
        ["text length", "len", "character count", "number of characters"],
        "Character count per value.",
        [_COLS, _NAME],
    ),
    _entry(
        "op", "pad", "Pad", "Columns",
        ["pad text", "lpad", "rpad", "leading zeros", "zero pad", "pad left", "pad right", "fixed width"],
        "Pad text to a width.",
        [
            _COLS,
            _field("width", "number", "Width"),
            _field("with", "text", "Fill character", default="0"),
            _field("side", "choice", "Side", options=_options(left="Left", right="Right"), default="left"),
            _NAME,
        ],
    ),
    _entry(
        "op", "tidy_names", "Clean column names", "Columns",
        ["tidy column names", "normalize column names", "uppercase column names", "snake case", "clean names", "clean headers", "lowercase headers", "rename all columns"],
        "Column names in one style.",
        [
            _field(
                "style", "choice", "Style",
                options=_options(snake="snake_case", lower="Lower case", upper="Upper case", title="Title case", as_is="Unchanged"), default="snake",
            ),
            _field("symbols", "bool", "Strip symbols", default=True),
            _field("cols", "cols", "Columns", optional=True),
        ],
    ),
    _entry(
        "op", "encode", "Encode / decode", "Columns",
        ["url encode", "url decode", "base64", "base64 encode", "base64 decode", "hex", "hexadecimal", "percent encoding"],
        "URL, Base64, hex.",
        [
            _COLS,
            _field(
                "fn", "choice", "Function",
                options=_options(
                    url="URL encode", unurl="URL decode", base64="Base64 encode", unbase64="Base64 decode", hex="Hex encode", unhex="Hex decode",
                ),
                default="url",
            ),
            _NAME,
        ],
    ),
    _entry(
        "op", "similar", "Text similarity", "Columns",
        ["edit distance", "levenshtein", "similarity score", "fuzzy match score", "jaro winkler", "how alike"],
        "Edit distance or similarity.",
        [
            _COL,
            _field("against", "choice", "Compare with", options=_options(column="Column", text="Constant"), default="column"),
            _field("to", "col", "Other column", when={"against": "column"}),
            _field("text", "text", "Text", when={"against": "text"}),
            _field("how", "choice", "Metric", options=_options(edits="Levenshtein distance", score="Similarity"), default="edits"),
            _NAME,
        ],
    ),
    _entry(
        "op", "number_text", "Format number", "Columns",
        ["number as text", "number format", "thousands separator", "currency text", "text function", "number to text"],
        "Format a number as text.",
        [
            _NUMBERS_IN,
            _field("places", "number", "Decimal places", default=2),
            _field("thousands", "bool", "Thousands separator", default=True),
            _field("before", "text", "Prefix", optional=True),
            _field("after", "text", "Suffix", optional=True),
            _NAME,
        ],
    ),
    _entry(
        "op", "make_id", "Generate ID", "Calculate",
        ["make id", "unique id", "uuid", "hash", "sha256", "surrogate key", "row key", "guid"],
        "Hash or UUID per row.",
        [
            _field("how", "choice", "Method", options=_options(columns="Hash of columns", random="UUID"), default="columns"),
            _field("cols", "cols", "Columns", optional=True, when={"how": "columns"}),
            _NAME,
        ],
    ),
    _entry(
        "op", "across", "Row-wise aggregate", "Calculate",
        ["across columns", "horizontal aggregate", "row total", "row sum", "row average", "coalesce", "first filled value", "row max", "row min", "sum across"],
        "Sum, mean or coalesce across columns.",
        [
            _field("cols", "cols", "Columns"),
            _field("fn", "choice", "Function", options=_options(**{key: label for key, (_, label) in ops_values._ACROSS.items()}), default="sum"),
            _NAME,
        ],
    ),
    _entry(
        "op", "python", "Python", "Code",
        ["pandas", "code step", "script", "custom code"],
        "Python applied to the table.",
        [_field("code", "longtext", "Code")],
    ),
    _entry(  # app/sqlstep.py (agent sqlmode, .build/code-contract.md 3): one query over `input`, run by the engine
        "op", "sql", "SQL", "Code",
        ["sql step", "query step", "duckdb query"],
        "A SQL query over the table.",
        [_field("sql", "sql", "SQL")],
    ),
)

NODES: tuple[dict, ...] = (
    _entry(
        "kind", "source", "File", "Combine",
        ["import", "upload", "open file", "add file", "csv", "excel", "paste"],
        "A table from a file.",
        [
            _field("file_id", "text", "File"),
            _field("sheet", "number", "Sheet", default=0),
            _field("header_row", "number", "Header row", default=1, optional=True),
            _field("first_row", "number", "First row", optional=True),
            _field("last_row", "number", "Last row", optional=True),
            _field("columns", "names", "Column names", optional=True),
        ],
        by_hand=True,
    ),
    _entry(
        "kind", "join", "Join", "Combine",
        ["vlookup", "xlookup", "lookup", "index match", "merge", "match up two tables", "left join", "inner join", "add columns from another table"],
        "Join two tables on keys.",
        [
            _field(
                "on", "pairs", "On",
                ops=_options(**{"=": "=", "<": "<", "<=": "<=", ">": ">", ">=": ">=", "nearest_before": "As-of"}),
            ),
            _field(
                "how", "choice", "Join type",
                options=[
                    {**option, "venn": _VENN[option["value"]]}
                    for option in _options(
                        left="Left join", inner="Inner join", full="Full outer join", left_only="Left anti join",
                        right="Right join", left_match="Left semi join", cross="Cross join",
                    )
                ],
                default="left",
            ),
            _field("match", "choice", "Key match", options=_options(exact="Exact", loose="Normalized"), default="exact"),
            _field("take", "cols", "Right columns", optional=True, input=1),
            _field("one", "choice", "Multiple matches", options=_options(all="All", first="First", last="Last"), default="all"),
            _field("prefix", "text", "Prefix", optional=True),
        ],
    ),
    _entry(
        "kind", "lookup", "Map from table", "Combine",
        ["replace from table", "mapping join", "mapping table", "lookup table", "recode from a table", "crosswalk", "translate values", "map values from a table"],
        "Map values through a lookup table.",
        [
            _field("cols", "cols", "Columns"),
            _field("key", "col", "Key column", input=1),
            _field("value", "col", "Value column", input=1),
            _field("default", "text", "Default", optional=True),
            _field("match", "choice", "Key match", options=_options(exact="Exact", loose="Normalized"), default="exact"),
        ],
    ),
    _entry(
        "kind", "append", "Union", "Combine",
        ["stack", "append", "union all", "concat tables", "stack tables", "add rows", "combine files", "put tables under each other"],
        "Union the rows of tables.",
        [
            _field("by", "choice", "Match columns by", options=_options(name="Name", position="Position"), default="name"),
            _field("mapping", "colmap", "Column mapping", optional=True),
            _field("columns", "choice", "Columns", options=_options(all="All", shared="Intersection", first="First table"), default="all"),
            _field("label", "bool", "Source column", default=True),
        ],
    ),
    _entry(
        "kind", "sequence", "Generate series", "Combine",
        ["number / date list", "generate_series", "range", "series", "generate rows", "date range", "calendar table", "list of dates", "list of numbers", "date spine"],
        "A series of numbers or dates.",
        [
            _field("what", "choice", "Type", options=_options(numbers="Numbers", dates="Dates"), default="numbers"),
            _field("from", "text", "Start"),
            _field("to", "text", "End"),
            _field("step", "number", "Step", default=1),
            _field(
                "unit", "choice", "Step unit",
                options=_options(day="Days", week="Weeks", month="Months", quarter="Quarters", year="Years"),
                default="day", when={"what": "dates"},
            ),
            _field("name", "text", "Column name", optional=True),
        ],
    ),
    _entry(
        "kind", "blank", "Empty table", "Combine",
        ["blank table", "new table", "manually entered table", "type a table", "enter data by hand"],
        "An empty table with named columns.",
        [_field("columns", "list", "Column names")],
    ),
    _entry(
        "kind", "branch", "Branch", "Combine",
        ["split in two", "split on condition", "fork", "linked copy", "continue as a new table"],
        "The rows of another table.",
        [],
        by_hand=True,
    ),
    _entry(
        "kind", "group", "Group by", "Reshape",
        [
            "summarize", "summarise", "subtotal", "aggregate", "total by", "sumif", "countif", "averageif", "roll up", "rollup", "groupby",
            "aggregate on condition", "stddev", "std dev", "variance", "percentile", "weighted average", "sumproduct",
            "most common value", "collect list", "string_agg", "listagg", "first value", "last value", "date distribution",
            "numeric distribution", "grouping sets", "fill missing dates",
        ],
        "Aggregate rows by group.",
        [
            _field("by", "dims", "Group by", optional=True, bands=BANDS, grains=_options(**_GRAINS)),
            _field("aggs", "aggs", "Aggregations", optional=True, numbers=_numbers(share="Percent where"), where=_WHERE),
            _field("each", "list", "Per column", optional=True, numbers=_numbers(_EVERY)),
            _field(
                "each_of", "choice", "Apply to",
                options=_options(numbers="Numeric columns", all="All columns", cols="Selected columns"), default="numbers",
            ),
            _field("each_cols", "cols", "Columns", when={"each_of": "cols"}),
            _field("subtotals", "bool", "Subtotals", default=False),
            _field("gaps", "bool", "Empty groups", default=False),
        ],
    ),
    _entry(
        "kind", "pivot", "Pivot", "Reshape",
        [
            "pivot table", "crosstab", "cross tab", "cross table", "spread", "long to wide", "one column per value", "matrix",
            "pivot_table", "pivot wider",
        ],
        "Pivot values into columns.",
        [
            _field("rows", "dims", "Rows", optional=True, bands=BANDS, grains=_options(**_GRAINS)),
            _field("columns", "dim", "Columns", bands=BANDS, grains=_options(**_GRAINS)),
            _field("value", "agg", "Value", numbers=_numbers(), where=_WHERE),
            _field("more", "aggs", "More values", optional=True, numbers=_numbers(), where=_WHERE),
            _field("only", "list", "Column values", optional=True),
            _field(
                "show", "choice", "Show as",
                options=_options(value="Value", row="% of row", col="% of column", all="% of total"),
                default="value",
            ),
            _field("total_row", "bool", "Total row", default=False),
            _field("total_col", "bool", "Total column", default=False),
        ],
    ),
    _entry(
        "kind", "unpivot", "Unpivot", "Reshape",
        ["columns to rows", "melt", "wide to long", "stack columns", "gather", "turn columns into rows"],
        "Columns into name-value rows.",
        [
            _field("columns", "cols", "Columns"),
            _field("names_to", "text", "Names to", default="name"),
            _field("values_to", "text", "Values to", default="value"),
        ],
    ),
    _entry(
        "kind", "describe", "Describe", "Calculate",
        ["summary statistics", "column summary", "data profile", "describe table", "five number summary"],
        "Summary statistics per column.",
        [_field("columns", "cols", "Columns", optional=True)],
    ),
    _entry(
        "kind", "relate", "Correlation matrix", "Calculate",
        ["relationships", "correlation", "correl", "move together", "pearson"],
        "Pairwise correlation of numeric columns.",
        [_field("columns", "cols", "Columns", families=_NUM, optional=True)],
    ),
    _entry(
        "kind", "count_values", "Value counts", "Calculate",
        ["count values", "frequency", "frequency table", "tally", "count per value", "rows per value"],
        "Row count per value.",
        [_field("columns", "cols", "Columns")],
    ),
    _entry(
        "kind", "transpose", "Transpose", "Reshape",
        ["flip", "rows to columns", "swap rows and columns", "rotate table"],
        "Swap rows and columns.",
        [_field("names", "col", "Header column", optional=True)],
    ),
    _entry(
        "kind", "explode", "Explode", "Reshape",
        [
            "split into rows", "split to rows", "unnest", "list to rows", "one row per value", "explode array", "explode json",
            "json list to rows", "explode array with position", "posexplode",
        ],
        "One row per list item.",
        [
            _field("col", "col", "Column"),
            _field("how", "choice", "Format", options=_options(text="Delimited text", json="JSON array"), default="text"),
            _field("by", "text", "Delimiter", default=",", when={"how": "text"}),
            _field("position", "bool", "With position", default=False),
        ],
    ),
    _entry(
        "kind", "sql", "SQL table", "Code",  # "SQL" is the step (code-contract 3)
        ["query", "select", "custom sql", "write code"],
        "A table from a SQL query.",
        [_field("sql", "sql", "SQL")],
    ),
    _entry(
        "kind", "python", "Python table", "Code",
        ["code table", "pandas table", "notebook cell"],
        "A table from Python code.",
        [_field("code", "longtext", "Code")],
    ),
)

VIEWS: tuple[dict, ...] = tuple(
    _entry("op", "view", label, "Show", synonyms, sentence, [], params={"type": kind})
    for kind, label, synonyms, sentence in (
        ("chart", "Chart", ["plot", "graph", "bar chart", "line chart", "pie chart", "scatter", "heat map", "visualize"], "Chart of the rows."),
        ("histogram", "Histogram", ["distribution", "spread of a column", "bars per range"], "Distribution of one column."),
        ("pivot", "Pivot table", ["pivot view", "cross tabulation", "rows by columns", "summary view"], "Aggregates by rows and columns."),
        ("stats", "Stats", ["statistics", "summary stats", "column stats", "min max average"], "Summary statistics per column."),
        ("table", "Table", ["grid", "show rows", "rows view", "data view"], "The rows at this step."),
        ("checks", "Checks", ["data expectations", "expectations", "validation rules", "data validation", "assert", "health check"], "Pass or fail per check."),
        ("text", "Note", ["text block", "comment", "annotation", "markdown", "text box"], "A text note."),
    )
)
VIEWS += (  # agent metric (app/metrics.py, SPEC 45): its numbers are the ones a Group by works out (measures.AGGS)
    _entry(
        "op", "view", "Metric", "Show",
        ["kpi", "scorecard", "big number", "card", "headline number", "metric card", "key figure", "aggregate value"],
        "Aggregates as cards.", [], params={"type": "metric"}, numbers=_numbers(),
    ),
)  # fmt: skip

# Checks the user sets on a table (app/user_checks.py): not steps - they change nothing and build nothing.
CHECKS: tuple[dict, ...] = (
    _entry(
        "kind", "key", "Primary key", "Checks",
        ["key", "primary key check", "unique key", "key check", "no duplicates and no blanks"],
        "Not null and unique.",
        [_field("cols", "cols", "Columns")],
    ),
    _entry(
        "kind", "no_repeats", "Unique", "Checks",
        ["no repeats", "no duplicates", "distinct values", "is unique"],
        "No duplicate values.",
        [_field("cols", "cols", "Columns")],
    ),
    _entry(
        "kind", "no_blanks", "Not null", "Checks",
        ["no blanks", "required", "mandatory", "no missing values", "not empty", "always filled"],
        "No null values.",
        [_field("cols", "cols", "Columns")],
    ),
    _entry(
        "kind", "one_of", "Accepted values", "Checks",
        ["only these values", "allowed values", "value is one of", "is in list", "enum"],
        "Values within a list.",
        [_COL, _field("values", "list", "Values")],
    ),
    _entry(
        "kind", "between", "Between", "Checks",
        ["value between", "value in range", "min and max", "number between", "within limits"],
        "Values within bounds.",
        [_COL, _field("min", "text", "Min", optional=True), _field("max", "text", "Max", optional=True)],
    ),
    _entry(
        "kind", "row_count", "Row count", "Checks",
        ["number of rows", "row count between", "table size", "not empty table"],
        "Row count within bounds.",
        [_field("min", "number", "Min rows", optional=True), _field("max", "number", "Max rows", optional=True)],
    ),
    _entry(
        "kind", "formula", "Row condition", "Checks",
        ["true for every row", "expectation", "custom check", "condition holds", "assert every row", "boolean expression"],
        "A condition true for every row.",
        [_field("where", "filter", "Condition")],
    ),
)
VALUE_KINDS = _options(number="Number", text="Text", date="Date", list="List", column="Column")  # named values (app/values.py)

_STEP = {entry["op"]: entry for entry in STEPS}
_NODE = {entry["kind"]: entry for entry in NODES}


def catalog() -> dict:
    """What `GET /api/catalog` answers."""
    return {
        "groups": list(GROUPS), "steps": list(STEPS), "nodes": list(NODES), "views": list(VIEWS),
        "checks": list(CHECKS), "value_kinds": list(VALUE_KINDS),
    }  # fmt: skip


def step(op: str) -> dict:
    return _STEP[op]


def node(kind: str) -> dict:
    return _NODE[kind]


# ---------------------------------------------------------------- where the column names are

Rename = Callable[[Any, Any], Any]  # (a name, which input it belongs to: its position or its table id) -> the name it has now


def _filter(model: Any, ren: Rename, at: int) -> Any:
    """A Filter with its column names moved; read the way filters.compile_filter reads it."""
    if not isinstance(model, dict):
        return model
    for key in ("all", "any"):
        if key in model:
            parts = model[key]
            return {**model, key: [_filter(part, ren, at) for part in parts]} if isinstance(parts, list) else model
    if "not" in model:
        return {**model, "not": _filter(model["not"], ren, at)}
    if "sql" in model or "col" not in model:
        return model
    other = {"value_col": ren(model["value_col"], at)} if model.get("value_col") is not None else {}  # compared with another column
    return {**model, "col": ren(model["col"], at), **other}


def _dim(dim: Any, ren: Rename, at: int) -> Any:
    if isinstance(dim, dict) and "col" in dim:
        return {**dim, "col": ren(dim["col"], at)}
    return ren(dim, at)  # a bare column name is a Dim too


def _agg(part: Any, ren: Rename, at: int) -> Any:
    if not isinstance(part, dict):
        return part
    part = {**part, **{key: ren(part[key], at) for key in ("col", "weight", "by", "with") if key in part}}  # its columns
    return {**part, "where": _filter(part["where"], ren, at)} if "where" in part else part


def _each(move: Callable[[Any, Rename, int], Any]) -> Callable[[Any, Rename, int], Any]:
    """The mover of a list whose items `move` handles; anything that is not a list is left as it is."""
    return lambda value, ren, at: [move(item, ren, at) for item in value] if isinstance(value, list) else value


def _named(item: Any, ren: Rename, at: int) -> Any:
    """A {"col": name, ...} item of a sort, an update or a list of cell edits."""
    return {**item, "col": ren(item["col"], at)} if isinstance(item, dict) and "col" in item else item


def _pair(pair: Any, ren: Rename, at: int) -> Any:
    """A key pair of a join: its left name belongs to the first table, its right name to the second."""
    if not isinstance(pair, dict):
        return pair
    sides = {side: ren(pair[side], index) for index, side in enumerate(("left", "right")) if side in pair}
    return {**pair, **sides}


def _colmap(value: Any, ren: Rename, at: int) -> Any:
    """The columns a stack lines up by hand: each belongs to the input table whose id it stands under."""
    if not isinstance(value, dict):
        return value
    return {
        output: {nid: ren(name, nid) for nid, name in sources.items()} if isinstance(sources, dict) else sources
        for output, sources in value.items()
    }


def _keys(value: Any, ren: Rename, at: int) -> Any:
    return {ren(key, at): item for key, item in value.items()} if isinstance(value, dict) else value


def _result(value: Any, ren: Rename, at: int) -> Any:
    """What a condition gives: only {"col": name} holds a column name; a typed value and a formula stay."""
    return {**value, "col": ren(value["col"], at)} if isinstance(value, dict) and "col" in value else value


def _case(item: Any, ren: Rename, at: int) -> Any:
    """One {"where": Filter, "then": result} of an if / else."""
    if not isinstance(item, dict):
        return item
    item = {**item, "where": _filter(item["where"], ren, at)} if "where" in item else item
    return {**item, "then": _result(item["then"], ren, at)} if "then" in item else item


_MOVERS: dict[str, Callable[[Any, Rename, int], Any]] = {
    "col": lambda value, ren, at: ren(value, at),
    "cols": _each(lambda name, ren, at: ren(name, at)),
    "names": _each(lambda name, ren, at: ren(name, at)),
    "filter": _filter,
    "sort": _each(_named),
    "sets": _each(_named),
    "edits": _each(_named),
    "type": _keys,
    "pairs": _each(_pair),
    "dims": _each(_dim),
    "dim": _dim,
    "aggs": _each(_agg),
    "agg": _agg,
    "colmap": _colmap,
    "result": lambda value, ren, at: _result(value, ren, at),
    "cases": _each(lambda item, ren, at: _case(item, ren, at)),
}


def _new_named(item: Any, ren: Rename, at: int) -> Any:
    """A {"name": new column, "expr"} item: the name moves when it names a column that is there already."""
    return {**item, "name": ren(item["name"], at)} if isinstance(item, dict) and "name" in item else item


def _mover(field: dict) -> Callable[[Any, Rename, int], Any] | None:
    """How the column names in a field's value are moved; None for a field that holds none."""
    if field["kind"] == "sets" and field.get("new_column"):
        return _each(_new_named)
    if field["kind"] == "map":
        return _keys if field.get("keys") == "col" else None
    if field["kind"] == "text":
        return _MOVERS["col"] if field.get("new_column") else None
    return _MOVERS.get(field["kind"])


def moved(entry: dict, params: dict, renames: Sequence[Mapping[str, str]], inputs: Sequence[str] = ()) -> dict:
    """The params of a step or a table with every column name moved to the name it has now.

    `renames[i]` is {old name: new name} for the columns of input i (a step, and a table built
    from one table, have a single input); `inputs` are the ids of those input tables, for
    settings that name a table by its id (the columns a stack lines up by hand). Names are found through the entry's field kinds and
    matched ignoring case, as everywhere. Free SQL (expr, sql, {"sql": ...} conditions) and
    everything that is not a column name are left exactly as they are; params that do not have
    the expected shape are left alone rather than refused.
    """
    known = [{norm(old): new for old, new in mapping.items()} for mapping in renames]

    def ren(name: Any, at: Any) -> Any:
        if isinstance(at, str):
            at = inputs.index(at) if at in inputs else len(known)
        if not isinstance(name, str) or at >= len(known):
            return name
        return known[at].get(norm(name), name)

    result = dict(params)
    for field in entry["fields"]:
        mover = _mover(field)
        if mover is not None and field["name"] in params:
            result[field["name"]] = mover(params[field["name"]], ren, field.get("input", 0))
    names = {field["name"] for field in entry["fields"]}
    if "col" in params and "col" not in names and names & {"cols", "order"}:  # saved before the step took several columns
        result["col"] = ren(params["col"], 0)
    return result


_BARE = ("x", "y", "series", "across")  # keys of a view's spec whose value may be a column name on its own
_LISTS = ("columns", "cols", "rows")  # keys whose value lists column names (or, in rows, dimensions)


def moved_view(params: dict, renames: Mapping[str, str]) -> dict:
    """The settings of a view step with every column name in its spec moved to the name it has
    now. A spec is the board's own, so the names are found by where they sit: under "col"
    anywhere (dimensions, numbers, conditions, sort keys), as the items of "columns", "cols" and
    "rows", and as a bare name under "x", "y", "series" or "across". SQL is left alone."""
    if params.get("type") == "metric":  # agent metric: its columns, second columns, formulas and conditions (app/metrics.py)
        from app import metrics

        return {**params, "spec": metrics.moved(params.get("spec"), renames)}
    known = {norm(old): new for old, new in renames.items()}

    def ren(name: Any) -> Any:
        return known.get(norm(name), name) if isinstance(name, str) else name

    def walk(value: Any) -> Any:
        if isinstance(value, list):
            return [walk(item) for item in value]
        if not isinstance(value, dict):
            return value
        out = {}
        for key, item in value.items():
            if key in ("col", "value_col") or (key in _BARE and isinstance(item, str)):
                out[key] = ren(item)
            elif key in _LISTS and isinstance(item, list):
                out[key] = [ren(part) if isinstance(part, str) else walk(part) for part in item]
            else:
                out[key] = item if key == "sql" else walk(item)
        return out

    return {**params, "spec": walk(params.get("spec"))}


def _filter_sql(model: Any) -> list[str]:
    """The {"sql": ...} conditions inside a Filter."""
    if not isinstance(model, dict):
        return []
    for key in ("all", "any"):
        if key in model:
            parts = model[key] if isinstance(model[key], list) else []
            return [text for part in parts for text in _filter_sql(part)]
    if "not" in model:
        return _filter_sql(model["not"])
    return [model["sql"]] if isinstance(model.get("sql"), str) else []


def free_sql(entry: dict, params: dict) -> list[str]:
    """Every piece of SQL a user typed into the params of a step or a table: formulas, the new
    values of an update, the query of a SQL table and the {"sql": ...} conditions of filters."""
    found: list[str] = []
    for field in entry["fields"]:
        value, kind = params.get(field["name"]), field["kind"]
        if kind in ("expr", "sql") and isinstance(value, str):
            found.append(value)
        elif kind == "sets" and isinstance(value, list):
            found += [item["expr"] for item in value if isinstance(item, dict) and isinstance(item.get("expr"), str)]
        elif kind == "filter":
            found += _filter_sql(value)
        elif kind in ("cases", "result"):
            items = value if kind == "cases" and isinstance(value, list) else [{"then": value}]
            for item in items:
                if isinstance(item, dict):
                    then = item.get("then")
                    found += _filter_sql(item.get("where"))
                    found += [then["expr"]] if isinstance(then, dict) and isinstance(then.get("expr"), str) else []
        elif kind in ("aggs", "agg"):
            parts = value if isinstance(value, list) else [value]
            found += [text for part in parts if isinstance(part, dict) for text in _filter_sql(part.get("where"))]
    return found
