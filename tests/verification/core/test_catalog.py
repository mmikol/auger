"""The catalog (SPEC 13) is honest: every step and kind of table has an entry, every field is a
param the step really reads, defaults and choices are the ones the code uses, column fields are
real column references, and the words a spreadsheet user would type find the right entry."""

import re

import pytest

from app import catalog, engine, ingest, nodes, steps
from app.errors import UserError
from tests.helpers import add_table
from tests.qa import texts

HEADER = ["label", "note", "units", "weight", "late", "day", "seen"]
ROWS = [
    ["a", "x, y", "5", "1.5", "yes", "2026-03-09", "2026-03-09 10:00:00"],
    ["b", "p, q", "7", "2.5", "no", "2026-03-10", "2026-03-10 11:30:00"],
    ["a", None, None, None, None, None, None],
]
TYPES = {"units": "int", "weight": "decimal", "late": "bool", "day": "date", "seen": "datetime"}
FAMILY = {"label": "text", "note": "text", "units": "int", "weight": "decimal", "late": "bool", "day": "date", "seen": "datetime"}
IS_A = {"col": "label", "op": "=", "value": "a"}

# A complete form for every step: every field of its entry filled in (for the table above).
STEP_FORMS = {
    "set_types": {"columns": {"units": "decimal"}},
    "rename": {"map": {"label": "Label"}},
    "drop_columns": {"cols": ["note"]},
    "keep_columns": {"cols": ["label", "units"]},
    "reorder_columns": {"order": ["units"]},
    "edit_cells": {"edits": [{"rid": "2", "col": "label", "value": "z"}]},
    "delete_rows": {"rids": ["2"]},
    "add_rows": {"rows": [["z", "p, q", "9", "0.5", "no", "2026-03-11", "2026-03-11 09:00:00"]]},
    "filter": {"where": IS_A, "mode": "keep"},
    "replace": {"cols": ["label"], "find": "a", "with": "A", "mode": "exact", "case_sensitive": False},
    "map_values": {"col": "label", "map": {"a": "A"}},
    "text": {"cols": ["label"], "fn": "trim"},
    "fill": {"cols": ["units"], "mode": "value", "value": "0", "by": ["label"]},
    "json_fields": {"col": "note", "fields": {"a.b": "inside", "c[1]": ""}, "prefix": "note_", "sep": "_"},
    "split": {"col": "note", "mode": "text", "by": ", ", "pattern": ",\\s*", "width": 2, "into": ["first", "second"]},
    "merge_columns": {"cols": ["label", "note"], "sep": " ", "name": "both"},
    "formula": {
        "to": "one", "name": "double", "cols": ["units", "weight"], "expr": "units * 2", "suffix": "_x2", "after": "units",
        "more": [{"name": "half", "expr": "units / 2"}],
    },
    "update": {"set": [{"col": "label", "expr": "'z'"}], "where": IS_A},
    "dedupe": {"keys": ["label"], "keep": "first", "order": [{"col": "units", "dir": "desc"}]},
    "sort": {"by": [{"col": "units", "dir": "desc"}]},
    "running": {"col": "units", "fn": "sum", "by": ["label"], "order": [{"col": "day", "dir": "asc"}], "name": "so far"},
    "number_rows": {"by": ["label"], "order": [{"col": "day", "dir": "asc"}], "name": "n"},
    "moving": {
        "col": "units", "fn": "avg", "span": "rows", "n": 2, "unit": "days", "centre": False, "partial": False, "by": ["label"],
        "order": [{"col": "day", "dir": "asc"}], "name": "smooth",
    },
    "shift": {"col": "units", "fn": "prev", "n": 1, "by": ["label"], "order": [{"col": "day", "dir": "asc"}], "name": "before"},
    "change": {"col": "units", "fn": "amount", "n": 1, "by": ["label"], "order": [{"col": "day", "dir": "asc"}], "name": "moved"},
    "rank": {"col": "units", "dir": "desc", "ties": "share", "n": 4, "by": ["label"], "name": "place"},
    "top_rows": {"order": [{"col": "units", "dir": "desc"}, {"col": "day", "dir": "asc"}], "n": 1, "by": ["label"]},
    "share": {"col": "units", "fn": "percent", "by": ["label"], "name": "part"},
    "scale": {"col": "units", "how": "range", "by": ["label"], "name": "scaled"},
    "flag_unusual": {"col": "units", "how": "spread", "k": 3, "by": ["label"], "name": "odd"},
    "sample": {"how": "rows", "n": 2, "seed": 1, "by": ["label"]},
    "keep_frequent": {"col": "label", "n": 1},
    "bands": {"col": "units", "how": "width", "n": 2, "edges": ["5"], "name": "band"},
    "date_part": {"cols": ["day"], "part": "month", "name": "m"},
    "date_diff": {"col": "day", "against": "column", "to": "seen", "date": "2026-03-01", "unit": "days", "name": "gap"},
    "date_add": {"col": "day", "amount": "column", "n": 2, "other": "units", "unit": "days", "name": "later"},
    "date_text": {"col": "day", "format": "custom", "pattern": "%d/%m/%Y", "name": "written day"},
    "time_zone": {"col": "seen", "from": "UTC", "to": "America/Chicago", "name": "local"},
    "if_else": {"name": "size", "cases": [{"where": IS_A, "then": "big"}, {"where": IS_A, "then": {"col": "label"}}], "otherwise": {"col": "note"}},
    "math": {"col": "units", "fn": "plus", "with": "column", "n": 2, "other": "weight", "units": "km_miles", "name": "sum"},
    "random": {"how": "unit", "low": 1, "high": 6, "mean": 0, "spread": 1, "seed": 1, "name": "dice"},
    "round": {"cols": ["weight"], "fn": "round", "places": 1, "multiple": 0.5, "name": "rounded"},
    "clip": {"cols": ["units"], "low": 0, "high": 6, "name": "capped"},
    "extract": {
        "col": "note", "part": "before", "find": ", ", "end": ",", "n": 2, "start": 2, "length": 3, "pattern": "[a-z]", "group": 0,
        "sep": ", ", "name": "piece",
    },
    "text_flag": {"col": "note", "how": "contains", "find": "x", "case_sensitive": False, "name": "has x"},
    "text_length": {"cols": ["note"], "name": "long"},
    "pad": {"cols": ["label"], "width": 3, "with": "0", "side": "left", "name": "padded"},
    "across": {"cols": ["units", "weight"], "fn": "sum", "name": "both"},
    "tidy_names": {"style": "upper", "symbols": True, "cols": ["label", "note"]},
    "encode": {"cols": ["label"], "fn": "url", "name": "coded"},
    "similar": {"col": "label", "against": "column", "to": "note", "text": "abc", "how": "edits", "name": "close"},
    "number_text": {"cols": ["weight"], "places": 2, "thousands": True, "before": "$", "after": " each", "name": "written"},
    "make_id": {"how": "columns", "cols": ["label", "day"], "name": "key"},
    "units": {
        "col": "note", "mode": "convert", "units_from": "column", "unit_col": "label", "to": "kg", "decimal": "auto",
        "map": {"ton": "t"}, "name": "kilos", "unit_name": "kilos_unit",
    },
    "python": {"code": "def node(df):\n    return df\n"},
    "sql": {"sql": "SELECT *\nFROM input\nORDER BY __ord"},  # the step of agent sqlmode (app/sqlstep.py)
}

# The words of the task, and the entry each must find.
FINDS = {
    "vlookup": "join", "lookup": "join", "merge": "join", "join": "join",
    "pivot table": "pivot", "pivot": "pivot", "crosstab": "pivot", "cross table": "pivot",
    "group by": "group", "subtotal": "group",
    "union": "append", "append": "append",
    "unpivot": "unpivot", "melt": "unpivot",
    "remove duplicates": "dedupe",
    "find and replace": "replace",
    "text to columns": "split",
    "concatenate": "merge_columns",
    "if": "if_else",
    "cumsum": "running", "lag": "shift", "top n": "top_rows", "z-score": "scale", "bins": "bands", "datedif": "date_diff",
    "correlation": "relate", "describe": "describe", "transpose": "transpose", "explode": "explode",
    "rank": "rank", "lead": "shift", "bin": "bands", "bucket": "bands", "zscore": "scale", "countif": "group", "sumif": "group",
    "row number": "number_rows", "cumulative %": "running", "value counts": "count_values", "frequency": "count_values",
    "merge spellings": "map_values", "convert units": "units", "exact copies": "dedupe", "kg to lb": "units", "uom": "units",
    "unit conversion": "units", "standardize units": "units", "split value and unit": "units",
    # the formal names are the labels ...
    "cast type": "set_types", "drop columns": "drop_columns", "select columns": "keep_columns", "filter": "filter", "replace": "replace",
    "map values": "map_values", "fill nulls": "fill", "deduplicate": "dedupe", "sort": "sort", "cumulative sum": "running",
    "rolling window": "moving", "lag / lead": "shift", "percent of total": "share", "normalize": "scale", "case when": "if_else",
    "clip": "clip", "substring": "extract", "group by": "group", "unpivot": "unpivot", "explode": "explode", "correlation matrix": "relate",
    "python": "python", "python table": "python", "sql": "sql", "coalesce": "across",
    # ... and the descriptive names they had are still found
    "change type": "set_types", "remove columns": "drop_columns", "keep columns": "keep_columns", "filter rows": "filter",
    "change values": "map_values", "clean text": "text", "fill blanks": "fill", "pull from json": "json_fields", "combine columns": "merge_columns",
    "calculated column": "formula", "set values": "update", "sort rows": "sort", "running total": "running", "moving average": "moving",
    "previous / next row": "shift", "change from previous": "change", "top / bottom rows": "top_rows", "% of total": "share", "scale": "scale",
    "flag unusual": "flag_unusual", "sample rows": "sample", "keep most common": "keep_frequent", "bands": "bands", "add to date": "date_add",
    "date as text": "date_text", "change time zone": "time_zone", "if / else": "if_else", "math": "math", "cap values": "clip",
    "extract text": "extract", "contains text": "text_flag", "text length": "text_length", "pad text": "pad", "tidy column names": "tidy_names",
    "number as text": "number_text", "make id": "make_id", "across columns": "across", "new rows": "add_rows",
    "stack": "append", "summarize": "group", "columns to rows": "unpivot", "split into rows": "explode", "replace from table": "lookup",
    "number / date list": "sequence", "blank table": "blank", "relationships": "relate", "count values": "count_values",
}  # fmt: skip

LABELS = {  # every label, pinned: what a data scientist calls the operation in SQL or pandas
    "set_types": "Cast type", "rename": "Rename columns", "drop_columns": "Drop columns", "keep_columns": "Select columns",
    "reorder_columns": "Reorder columns", "edit_cells": "Edit cells", "add_rows": "Insert rows", "delete_rows": "Delete rows", "filter": "Filter",
    "replace": "Replace", "map_values": "Map values", "text": "Trim / case", "fill": "Fill nulls", "split": "Split column",
    "json_fields": "Extract JSON", "merge_columns": "Concatenate", "formula": "Computed column", "update": "Update", "dedupe": "Deduplicate",
    "sort": "Sort", "running": "Cumulative sum", "number_rows": "Row number", "moving": "Rolling window", "shift": "Lag / Lead",
    "change": "Difference", "rank": "Rank", "top_rows": "Top N", "share": "Percent of total", "scale": "Normalize", "flag_unusual": "Flag outliers",
    "sample": "Sample", "keep_frequent": "Most frequent", "bands": "Bin", "date_part": "Date part", "date_diff": "Date difference",
    "date_add": "Date add", "date_text": "Format date", "time_zone": "Convert time zone", "if_else": "Case when", "math": "Arithmetic",
    "random": "Random number", "round": "Round", "clip": "Clip", "extract": "Substring", "text_flag": "Contains", "text_length": "Length",
    "pad": "Pad", "tidy_names": "Clean column names", "encode": "Encode / decode", "similar": "Text similarity", "number_text": "Format number",
    "make_id": "Generate ID", "across": "Row-wise aggregate", "python": "Python", "sql": "SQL", "units": "Standardize units",
}  # fmt: skip
KIND_LABELS = {
    "source": "File", "join": "Join", "lookup": "Map from table", "append": "Union", "sequence": "Generate series", "blank": "Empty table",
    "branch": "Branch", "group": "Group by", "pivot": "Pivot", "unpivot": "Unpivot", "describe": "Describe", "relate": "Correlation matrix",
    "count_values": "Value counts", "transpose": "Transpose", "explode": "Explode", "sql": "SQL table", "python": "Python table",
}  # fmt: skip
JOINS = [  # (how, label, venn) in the order of the menu
    ("left", "Left join", "left"), ("inner", "Inner join", "inner"), ("full", "Full outer join", "full"), ("left_only", "Left anti join", "left_anti"),
    ("right", "Right join", "right"), ("left_match", "Left semi join", "left_semi"), ("cross", "Cross join", "cross"),
]  # fmt: skip


@pytest.fixture
def nid(case) -> str:
    return add_table(case, "stock", HEADER, ROWS, types=TYPES)


@pytest.fixture
def ctx(case, nid) -> steps.StepCtx:
    return steps.StepCtx(engine.ensure(case, nid), engine.columns(case, nid), "stock")


def entries() -> list[dict]:
    return [*catalog.STEPS, *catalog.NODES]


def key_of(entry: dict) -> str:
    return entry.get("op") or entry["kind"]


def field(entry: dict, name: str) -> dict:
    return next(f for f in entry["fields"] if f["name"] == name)


def refused(op: str, params: dict, ctx) -> bool:
    try:
        steps.validate(op, params, ctx)
    except UserError:
        return True
    return False


class Spy(dict):
    """Params that remember which keys were looked at."""

    def __init__(self, *args):
        super().__init__(*args)
        self.read: set[str] = set()

    def get(self, key, default=None):
        self.read.add(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self.read.add(key)
        return super().__getitem__(key)

    def __contains__(self, key):
        self.read.add(key)
        return super().__contains__(key)


def variations(entry: dict, form: dict) -> list[dict]:
    """The form itself and one more for every other option of every choice it has."""
    found = [form]
    for f in entry["fields"]:
        if f["kind"] == "choice":
            found += [{**form, f["name"]: option["value"]} for option in f["options"] if option["value"] != form.get(f["name"])]
        if f["kind"] == "bool":
            found.append({**form, f["name"]: not form.get(f["name"])})
    return found


def applies(f: dict, form: dict) -> bool:
    """False for a field whose `when` does not hold in this form."""
    return all(form.get(name) in (value if isinstance(value, list) else [value]) for name, value in f.get("when", {}).items())


# ---------------------------------------------------------------- everything has an entry of the right shape


def test_every_step_and_every_kind_of_table_has_exactly_one_entry():
    assert sorted(entry["op"] for entry in catalog.STEPS) == sorted(steps.OPS)
    assert sorted(entry["kind"] for entry in catalog.NODES) == sorted(nodes.KINDS)
    assert set(STEP_FORMS) == set(steps.OPS)  # and this file has a form for each
    for op in steps.OPS:
        assert catalog.step(op)["op"] == op
    for kind in nodes.KINDS:
        assert catalog.node(kind)["kind"] == kind
    with pytest.raises(KeyError):
        catalog.step("join")


@pytest.mark.parametrize("entry", entries(), ids=key_of)
def test_an_entry_has_the_documented_shape(entry):
    assert set(entry) - {"by_hand"} == {"op" if "op" in entry else "kind", "label", "group", "synonyms", "sentence", "fields"}
    assert entry["label"].strip() == entry["label"] != "" and entry["group"] in catalog.GROUPS
    assert entry["sentence"].endswith(".") and len(entry["sentence"].split()) <= 7  # a tooltip, not a paragraph
    assert len(entry["label"].replace(" / ", "/").split()) <= 3
    assert entry["synonyms"] and all(isinstance(word, str) and word == word.strip().lower() != "" for word in entry["synonyms"])
    assert entry.get("by_hand", True) is True
    names = [f["name"] for f in entry["fields"]]
    assert len(names) == len(set(names))
    for f in entry["fields"]:
        assert {"name", "kind", "label"} <= set(f) <= {"name", "kind", "label", "options", "default", "families", "optional", "when", "keys", "new_column", "input", "bands", "numbers", "grains", "where", "ops", "source"}
        assert f["kind"] in catalog.FIELD_KINDS and f["label"].strip() == f["label"] != "" and len(f["label"].split()) <= 3
        assert ("options" in f) == (f["kind"] == "choice")
        if f["kind"] == "choice":
            venn = {"venn"} if key_of(entry) == "join" and f["name"] == "how" else set()  # the picture of each way to join
            assert len(f["options"]) >= 2 and all(set(option) == {"value", "label"} | venn and option["label"] for option in f["options"])
            assert f["default"] in [option["value"] for option in f["options"]]  # a form always opens on a valid choice
        if "families" in f:
            assert f["kind"] in ("col", "cols") and set(f["families"]) <= set(FAMILY.values())
        if "when" in f:
            assert all(field(entry, other)["kind"] == "choice" for other in f["when"])
        assert f.get("keys", "col") == "col" and f.get("new_column", True) is True and f.get("optional", True) is True


def test_steps_only_use_the_field_kinds_of_the_spec():
    spec = {"col", "cols", "text", "longtext", "number", "bool", "choice", "filter", "expr", "map", "list", "type", "names", "sort", "sets", "cases", "result", "sql"}  # sql: the step sql (SPEC 35.3)
    for entry in catalog.STEPS:
        extra = {f["kind"] for f in entry["fields"]} - spec
        assert extra <= ({"edits", "rows"} if entry.get("by_hand") else set()), entry["op"]


def test_the_groups_are_the_six_of_the_task_plus_the_boards_and_all_in_use():
    assert catalog.GROUPS == ("Clean", "Columns", "Rows", "Calculate", "Reshape", "Combine", "Code", "Show")
    assert [key_of(entry) for entry in entries() if entry["group"] == "Code"] == ["python", "sql", "sql", "python"]  # the two steps, and the two tables
    assert [entry["label"] for entry in entries() if entry["group"] == "Code"] == ["Python", "SQL", "SQL table", "Python table"]  # no two read alike in the add menu
    assert {entry["group"] for entry in entries()} == set(catalog.GROUPS) - {"Show"}
    assert {entry["group"] for entry in catalog.VIEWS} == {"Show"}
    assert catalog.node("join")["group"] == catalog.node("append")["group"] == "Combine"
    assert catalog.node("group")["group"] == catalog.node("unpivot")["group"] == "Reshape"
    assert {entry["op"] for entry in catalog.STEPS if entry.get("by_hand")} == {"edit_cells", "delete_rows", "add_rows"}
    assert {entry["kind"] for entry in catalog.NODES if entry.get("by_hand")} == {"source", "branch"}


def test_the_route_serves_the_catalog(client):
    answer = client.get("/api/catalog")
    assert answer.status_code == 200 and answer.headers["content-type"] == "application/json"
    body = answer.json()
    assert list(body) == ["groups", "steps", "nodes", "views", "checks", "value_kinds"] and body["groups"] == list(catalog.GROUPS)
    assert body["views"] == list(catalog.VIEWS)
    assert [entry["op"] for entry in body["steps"]] == [entry["op"] for entry in catalog.STEPS]
    assert [entry["kind"] for entry in body["nodes"]] == [entry["kind"] for entry in catalog.NODES]
    assert body["steps"][0]["fields"][0] == {"name": "columns", "kind": "type", "label": "Column types"}
    replace = next(entry for entry in body["steps"] if entry["op"] == "replace")
    assert field(replace, "cols")["families"] == ["text"] and field(replace, "case_sensitive")["default"] is False
    assert client.post("/api/catalog", json={}).status_code == 404  # reading only


# ---------------------------------------------------------------- the boards that show the table


def test_the_five_boards_are_menu_entries_of_the_step_view():
    assert [(entry["label"], entry["params"]) for entry in catalog.VIEWS] == [
        ("Chart", {"type": "chart"}), ("Histogram", {"type": "histogram"}), ("Pivot table", {"type": "pivot"}),
        ("Stats", {"type": "stats"}), ("Table", {"type": "table"}), ("Checks", {"type": "checks"}), ("Note", {"type": "text"}),
        ("Metric", {"type": "metric"}),
    ]  # fmt: skip
    assert {entry["params"]["type"]: entry["label"] for entry in catalog.VIEWS} == steps.VIEW_TYPES
    assert steps.VIEW not in steps.OPS
    for entry in catalog.VIEWS:
        own = {"numbers"} if entry["params"]["type"] == "metric" else set()  # the Metric view's aggregations: Group by's (agent metric)
        assert set(entry) == {"op", "label", "group", "synonyms", "sentence", "fields", "params", *own}
        assert entry["op"] == steps.VIEW and entry["group"] == "Show" and entry["fields"] == []
        assert entry["sentence"].endswith(".") and len(entry["sentence"].split()) <= 7
        assert entry["synonyms"] and all(word == word.strip().lower() != "" for word in entry["synonyms"])
        assert steps.view_params(entry["params"])["type"] == entry["params"]["type"]  # what the menu posts is a board


def test_the_words_of_the_boards_name_one_entry_each():
    taken = {word: key_of(entry) for entry in entries() for word in words_of(entry)}
    seen: set[str] = set()
    for entry in catalog.VIEWS:
        for word in words_of(entry):
            assert word not in seen, word
            seen.add(word)
            # the board "Pivot table" and the kind of table it is continued as share their label, nothing else
            assert taken.get(word) in (None, "pivot" if word == "pivot table" else None), word


# ---------------------------------------------------------------- words


def words_of(entry: dict) -> list[str]:
    return [entry["label"].lower(), *entry["synonyms"]]


def search(query: str) -> list[str]:
    """A plain search box: an exact label or synonym first, then one that starts with the words
    typed, then any mention - also in the sentence."""
    query, scored = query.lower(), []
    for entry in entries():
        names = words_of(entry)
        if query in names:
            score = 3
        elif any(word.startswith(query) for name in names for word in [name, *name.split()]):
            score = 2
        elif any(query in text for text in [*names, entry["sentence"].lower()]):
            score = 1
        else:
            continue
        scored.append((-score, key_of(entry)))
    return [key for _, key in sorted(scored)]


@pytest.mark.parametrize("typed, wanted", FINDS.items())
def test_the_words_people_type_find_the_right_entry(typed, wanted):
    exact = [key_of(entry) for entry in entries() if typed in words_of(entry)]
    assert exact == [wanted]  # it is a label or a synonym of that entry, and of no other
    assert search(typed)[0] == wanted
    assert search(typed.upper())[0] == wanted


def test_no_two_entries_share_a_label_or_a_synonym():
    seen: dict[str, str] = {}
    twice = []
    for entry in entries():
        for word in words_of(entry):
            if word in seen and not (word == "python" and seen[word] == key_of(entry)):  # the Python step and the Python table share their label
                twice.append(f'"{word}" names {seen[word]} and {key_of(entry)}')
            seen[word] = key_of(entry)
    assert twice == []


def test_every_entry_can_be_found_by_its_own_words():
    for entry in entries():
        assert search(entry["label"])[0] == key_of(entry)
        for word in entry["synonyms"]:
            assert search(word)[0] == key_of(entry), word


def test_the_words_are_plain():
    """Formal data terms, and nothing else: no filler, no word of another product, no "case" for an EDA (tests/qa/texts.py);
    database type names stay out, and every label is at most three words."""
    banned = re.compile(r"\b(varchar|bigint|dedup)\b", re.I)
    for entry in [*entries(), *catalog.VIEWS, *catalog.CHECKS]:
        shown = [entry["label"], entry["sentence"], *(f["label"] for f in entry["fields"])]
        labels = [option["label"] for f in entry["fields"] for key in ("options", "numbers", "grains", "ops") for option in f.get(key) or []]
        labels += [extra["label"] for f in entry["fields"] for option in f.get("numbers") or [] for extra in option.get("fields") or []]
        for text in [*shown, *labels]:
            assert not banned.search(text) and not texts.banned(text), text
        for text in entry["synonyms"]:  # words typed into a search box ("case" finds Case when): only another product's words are out
            assert not texts.identity_words(text), text
        names = {("time_zone", "from"), ("time_zone", "to"), ("date_text", "format"), ("math", "units")}  # places, examples, units: not terms
        terms = [option["label"] for f in entry["fields"] if (key_of(entry), f["name"]) not in names for option in f.get("options") or []]
        terms += [option["label"] for f in entry["fields"] for key in ("numbers", "grains", "ops") for option in f.get(key) or []]
        for text in [entry["label"], *(f["label"] for f in entry["fields"]), *terms]:
            assert len(text.replace(" / ", "/").split()) <= 3, text


# ---------------------------------------------------------------- steps: the fields are the params


@pytest.mark.parametrize("op", steps.OPS)
def test_a_complete_form_names_every_field_and_works_on_real_data(case, nid, op):
    entry, form = catalog.step(op), STEP_FORMS[op]
    assert set(form) == {f["name"] for f in entry["fields"]}
    answer = engine.preview(case, nid, op, form)
    assert answer["ok"], answer.get("error")


@pytest.mark.parametrize("op", steps.OPS)
def test_the_step_reads_exactly_the_fields_of_its_entry(ctx, op):
    entry, read = catalog.step(op), set()
    for form in variations(entry, STEP_FORMS[op]):
        spy = Spy(form)
        steps.compile_step({"op": op, "params": spy}, ctx)
        read |= spy.read
    assert read == {f["name"] for f in entry["fields"]}


@pytest.mark.parametrize("op", steps.OPS)
def test_declared_defaults_are_the_ones_the_step_uses(case, nid, ctx, op):
    entry, form = catalog.step(op), STEP_FORMS[op]
    for f in entry["fields"]:
        if "default" in f:
            without = {name: value for name, value in form.items() if name != f["name"]}
            given = {**without, f["name"]: f["default"]}
            sql = steps.compile_step({"op": op, "params": given}, ctx)
            assert steps.compile_step({"op": op, "params": without}, ctx) == sql, f["name"]
    defaults = {f["name"]: f["default"] for f in entry["fields"] if "default" in f}
    if defaults:  # a form opened with nothing but its defaults, then filled in, works
        assert engine.preview(case, nid, op, {**form, **defaults})["ok"]


@pytest.mark.parametrize("op", steps.OPS)
def test_optional_fields_can_be_left_out_and_the_others_cannot(case, nid, ctx, op):
    entry, form = catalog.step(op), STEP_FORMS[op]
    for f in entry["fields"]:
        without = {name: value for name, value in form.items() if name != f["name"]}
        if not applies(f, form) and not (f.get("optional") or "default" in f):
            continue  # needed only while its choice is made (tests/verification/parity checks those while shown)
        if f.get("optional") or "default" in f:
            answer = engine.preview(case, nid, op, without)
            assert answer["ok"], (f["name"], answer.get("error"))
            if f.get("optional"):
                assert engine.preview(case, nid, op, {**without, f["name"]: None})["ok"], f["name"]
        else:
            assert refused(op, without, ctx), f["name"]
            assert refused(op, {**without, f["name"]: None}, ctx), f["name"]


def test_a_field_with_a_condition_is_needed_only_while_it_holds(ctx):
    value = field(catalog.step("fill"), "value")
    assert value["when"] == {"mode": "value"} and applies(value, STEP_FORMS["fill"])
    assert refused("fill", {"col": "label", "mode": "value"}, ctx)
    for mode in ("down", "up"):
        form = {"col": "label", "mode": mode}
        assert not applies(value, form) and not refused("fill", form, ctx)
        spy = Spy(form)
        steps.compile_step({"op": "fill", "params": spy}, ctx)
        assert "value" not in spy.read
    conditional = [(entry["op"], f["name"]) for entry in catalog.STEPS for f in entry["fields"] if "when" in f]
    assert {
        ("fill", "value"), ("flag_unusual", "k"), ("bands", "edges"), ("date_diff", "to"), ("date_diff", "date"), ("extract", "end"),
    } <= set(conditional)  # fmt: skip  (the newer ones are checked while shown in tests/verification/parity)


@pytest.mark.parametrize(
    "op, name, shown, hidden",
    [
        ("bands", "edges", "edges", "width"),
        ("date_diff", "to", "column", "date"),
        ("date_diff", "date", "date", "column"),
        ("extract", "end", "between", "before"),
    ],
)
def test_the_newer_conditional_fields_are_needed_exactly_while_shown(ctx, op, name, shown, hidden):
    entry, form = catalog.step(op), STEP_FORMS[op]
    switch = next(iter(field(entry, name)["when"]))
    without = {key: value for key, value in form.items() if key != name}
    assert refused(op, {**without, switch: shown}, ctx) and not refused(op, {**form, switch: shown}, ctx)
    spy = Spy({**without, switch: hidden})
    steps.compile_step({"op": op, "params": spy}, ctx)  # not needed, and not even looked at
    assert name not in spy.read


@pytest.mark.parametrize("op", steps.OPS)
def test_every_choice_is_accepted_and_nothing_else(case, nid, ctx, op):
    entry, form = catalog.step(op), STEP_FORMS[op]
    for f in entry["fields"]:
        if f["kind"] == "choice":
            for option in f["options"]:
                trial = {**form, f["name"]: option["value"]}
                trial = {name: value for name, value in trial.items() if applies(field(entry, name), trial)}
                assert engine.preview(case, nid, op, trial)["ok"], option
            assert refused(op, {**form, f["name"]: "something else"}, ctx), f["name"]


@pytest.mark.parametrize("op", steps.OPS)
def test_column_fields_are_real_column_references(ctx, op):
    """Pointing one field at a column that is not there must be refused: the field is read as a column."""
    entry, form = catalog.step(op), STEP_FORMS[op]
    nowhere = [{name: "no such column" for name in HEADER}]
    for f in entry["fields"]:
        alone = {**entry, "fields": [f]}
        changed = catalog.moved(alone, form, nowhere)
        makes_columns = f["kind"] == "names" or f.get("new_column")
        if not applies(f, form):
            continue  # not in use in this form, so not read
        if (f["kind"] in ("col", "cols", "filter", "sort", "sets", "edits", "cases", "result") and not makes_columns) or f.get("keys") == "col":
            assert changed != form and refused(op, changed, ctx), f["name"]
        elif f["kind"] == "type":
            assert changed != form and not refused(op, changed, ctx)  # set_types skips a column that is gone
        elif not makes_columns:
            assert changed == form, f["name"]


@pytest.mark.parametrize("op", steps.OPS)
def test_families_say_which_columns_can_be_picked(ctx, op):
    entry, form = catalog.step(op), STEP_FORMS[op]
    for f in entry["fields"]:
        if "families" not in f:
            continue
        for name, family in FAMILY.items():
            picked = name if f["kind"] == "col" else [name]
            assert refused(op, {**form, f["name"]: picked}, ctx) == (family not in f["families"]), (f["name"], name)


def test_families_are_declared_wherever_a_step_refuses_a_kind_of_column(ctx):
    """The other way round: a column field without families takes a column of every family."""
    for op, form in STEP_FORMS.items():
        for f in catalog.step(op)["fields"]:
            if f["kind"] not in ("col", "cols") or "families" in f:
                continue
            for name in HEADER:
                trial = {**form, f["name"]: name if f["kind"] == "col" else [name]}
                if op == "fill":
                    trial["mode"] = "down"  # a typed value has to fit the column; copying from above always does
                if op == "merge_columns":
                    trial["name"] = "combined"
                if op == "across":
                    trial["fn"] = "count"  # a total needs numbers; counting the filled cells works on anything
                if op == "map_values":
                    trial["map"] = {"": None}  # a new value has to fit the column; blank always does
                assert not refused(op, trial, ctx), (op, f["name"], name)


# ---------------------------------------------------------------- tables: the fields are the params


@pytest.fixture
def tables(case, nid) -> dict:
    """A complete form for every kind of table: {kind: (inputs, params)}."""
    other = add_table(case, "prices", ["label", "price"], [["a", "10"], ["b", "20"]], types={"price": "decimal"})
    fid = ingest.load_rows(case, "more.csv", [["label", "units"], ["c", "9"], ["d", "8"], ["total", "17"]])
    return {
        "source": ([], {"file_id": fid, "sheet": 0, "header_row": 1, "first_row": 2, "last_row": 3, "columns": ["label", "units"]}),
        "join": ([nid, other], {
            "on": [{"left": "label", "right": "label"}], "how": "left", "match": "exact", "take": ["price"], "one": "all", "prefix": "p_",
        }),
        "append": ([nid, other], {"by": "name", "mapping": {"label": {other: "label"}}, "columns": "all", "label": True}),
        "lookup": ([nid, other], {"cols": ["label"], "key": "label", "value": "price", "default": "0", "match": "exact"}),
        "sequence": ([], {"what": "numbers", "from": "1", "to": "10", "step": 1, "unit": "day", "name": "n"}),
        "blank": ([], {"columns": ["first", "second"]}),
        "branch": ([nid], {}),
        "group": ([nid], {
            "by": [{"col": "label"}], "aggs": [{"name": "Total units", "agg": "sum", "col": "units"}], "each": ["max"], "each_of": "cols",
            "each_cols": ["weight"], "subtotals": False, "gaps": False,
        }),
        "pivot": ([nid], {
            "rows": [{"col": "label"}], "columns": {"col": "late"}, "value": {"agg": "sum", "col": "units"},
            "more": [{"name": "Weight", "agg": "sum", "col": "weight"}], "only": ["true", "false"], "show": "value", "total_row": False,
            "total_col": False,
        }),
        "describe": ([nid], {"columns": ["units", "label"]}),
        "relate": ([nid], {"columns": ["units", "weight"]}),
        "count_values": ([nid], {"columns": ["label"]}),
        "transpose": ([nid], {"names": "label"}),
        "explode": ([nid], {"col": "note", "how": "text", "by": ",", "position": False}),
        "unpivot": ([nid], {"columns": ["units", "weight"], "names_to": "name", "values_to": "value"}),
        "sql": ([nid], {"sql": "select label, units from stock"}),
        "python": ([nid], {"code": "def node(df):\n    return df\n"}),
    }


@pytest.mark.parametrize("kind", nodes.KINDS)
def test_a_complete_table_form_names_every_field_and_builds(case, tables, kind):
    entry, (inputs, form) = catalog.node(kind), tables[kind]
    assert set(form) == {f["name"] for f in entry["fields"]}
    cleaned = nodes.clean_params(case, case.recipe, kind, inputs, form)[1]
    assert set(cleaned) == set(form)  # what is stored is exactly what the entry lists
    made = nodes.add_node(case, kind, inputs, form)
    assert engine.node_status(case, made)["status"] == "ok"


@pytest.mark.parametrize("kind", nodes.KINDS)
def test_the_table_reads_exactly_the_fields_of_its_entry(case, tables, kind):
    entry, (inputs, form) = catalog.node(kind), tables[kind]
    read = set()
    for trial in variations(entry, form):
        spy = Spy(trial)
        nodes.clean_params(case, case.recipe, kind, inputs, spy)
        read |= spy.read
    read.discard("naming")  # the pin of a Group by / Pivot table saved before SPEC 31 (app/naming.py): no field of a form
    read.discard("encoding")  # a text file's encoding picked in the import settings, kept only when picked (SPEC 49): no field of a form
    assert read == {f["name"] for f in entry["fields"]}
    if kind == "join":  # the flag of older recipes is only looked at when "match" is not there
        spy = Spy({name: value for name, value in form.items() if name != "match"})
        nodes.clean_params(case, case.recipe, kind, inputs, spy)
        assert spy.read == {"on", "how", "take", "match", "ignore_case", "one", "prefix"}


@pytest.mark.parametrize("kind", nodes.KINDS)
def test_table_defaults_choices_and_optional_fields(case, tables, kind):
    entry, (inputs, form) = catalog.node(kind), tables[kind]

    def cleaned(params: dict) -> dict:
        return nodes.clean_params(case, case.recipe, kind, inputs, params)[1]

    for f in entry["fields"]:
        without = {name: value for name, value in form.items() if name != f["name"]}
        if "default" in f:
            assert cleaned(without)[f["name"]] == f["default"], f["name"]
        if f.get("optional"):
            assert f["name"] in cleaned(without) and f["name"] in cleaned({**without, f["name"]: None})
        if not f.get("optional") and "default" not in f:
            with pytest.raises(UserError):
                cleaned(without)
        if f["kind"] == "choice":
            for option in f["options"]:
                assert cleaned({**form, f["name"]: option["value"]})[f["name"]] == option["value"]
            with pytest.raises(UserError):
                cleaned({**form, f["name"]: "something else"})


@pytest.mark.parametrize("kind", [kind for kind in nodes.KINDS if kind != "source"])
def test_table_column_fields_are_real_column_references(case, tables, kind):
    entry, (inputs, form) = catalog.node(kind), tables[kind]
    nowhere = [{name: "no such column" for name in [*HEADER, "price"]}] * 2
    for f in entry["fields"]:
        changed = catalog.moved({**entry, "fields": [f]}, form, nowhere)
        if f["kind"] in ("col", "cols", "pairs", "dims", "dim", "aggs", "agg"):
            assert changed != form, f["name"]
            with pytest.raises(UserError) as caught:
                nodes.add_node(case, kind, inputs, changed)
            assert "no such column" in caught.value.message, f["name"]
        else:
            assert changed == form, f["name"]


def test_the_columns_a_join_adds_belong_to_its_second_table():
    take = field(catalog.node("join"), "take")
    assert take["input"] == 1
    others = [(key_of(entry), f["name"]) for entry in entries() for f in entry["fields"] if "input" in f and f is not take]
    assert others == [("lookup", "key"), ("lookup", "value")]  # the mapping table of Replace from table is its second


# ---------------------------------------------------------------- moved: names follow, free SQL does not


def test_moved_finds_the_names_in_every_kind_of_field():
    ren = [{"carrier": "Carrier Name", "units": "Qty"}]
    cases_ = [
        ("set_types", {"columns": {"carrier": "text", "units": {"to": "int", "clean": True}, "other": "date"}},
         {"columns": {"Carrier Name": "text", "Qty": {"to": "int", "clean": True}, "other": "date"}}),
        ("rename", {"map": {"carrier": "hauler", "other": "carrier"}}, {"map": {"Carrier Name": "hauler", "other": "carrier"}}),
        ("drop_columns", {"cols": ["carrier", "other"]}, {"cols": ["Carrier Name", "other"]}),
        ("reorder_columns", {"order": ["units", "carrier"]}, {"order": ["Qty", "Carrier Name"]}),
        ("edit_cells", {"edits": [{"rid": "2", "col": "carrier", "value": "carrier"}]}, {"edits": [{"rid": "2", "col": "Carrier Name", "value": "carrier"}]}),
        ("delete_rows", {"rids": ["carrier"]}, {"rids": ["carrier"]}),
        ("replace", {"cols": ["carrier"], "find": "carrier", "with": "units"}, {"cols": ["Carrier Name"], "find": "carrier", "with": "units"}),
        ("replace", {"cols": None, "find": "a"}, {"cols": None, "find": "a"}),
        ("map_values", {"col": "carrier", "map": {"carrier": "units"}}, {"col": "Carrier Name", "map": {"carrier": "units"}}),
        ("fill", {"col": "units", "mode": "value", "value": "units"}, {"col": "Qty", "mode": "value", "value": "units"}),
        ("split", {"col": "carrier", "by": "carrier", "into": ["units", "rest"]}, {"col": "Carrier Name", "by": "carrier", "into": ["Qty", "rest"]}),
        ("merge_columns", {"cols": ["carrier", "units"], "sep": "units", "name": "carrier"}, {"cols": ["Carrier Name", "Qty"], "sep": "units", "name": "Carrier Name"}),
        ("formula", {"name": "units", "expr": "units * 2", "after": "carrier"}, {"name": "Qty", "expr": "units * 2", "after": "Carrier Name"}),
        ("update", {"set": [{"col": "units", "expr": "units * 2"}], "where": {"col": "carrier", "op": "=", "value": "carrier"}},
         {"set": [{"col": "Qty", "expr": "units * 2"}], "where": {"col": "Carrier Name", "op": "=", "value": "carrier"}}),
        ("dedupe", {"keys": ["carrier"], "keep": "last"}, {"keys": ["Carrier Name"], "keep": "last"}),
        ("sort", {"by": [{"col": "units", "dir": "desc"}, {"col": "other"}]}, {"by": [{"col": "Qty", "dir": "desc"}, {"col": "other"}]}),
    ]  # fmt: skip
    for op, before, after in cases_:
        assert catalog.moved(catalog.step(op), before, ren) == after, op
        assert catalog.moved(catalog.step(op), before, [{}]) == before and catalog.moved(catalog.step(op), before, []) == before


def test_moved_reads_a_filter_the_way_the_filter_code_does():
    where = {"all": [
        {"col": "Carrier", "op": "in", "value": ["carrier"]},
        {"any": [{"col": "units", "op": ">", "value": 1}, {"not": {"col": "CARRIER", "op": "is_blank"}}, None]},
        {"sql": "carrier = 'x' and units > 1"},
        {"col": "day", "grain": "week", "op": "=", "value": "2026-03-09"},
        {"all": None},
    ]}  # fmt: skip
    after = catalog.moved(catalog.step("filter"), {"where": where, "mode": "remove"}, [{"carrier": "Carrier Name", "units": "Qty", "day": "Ship day"}])
    assert after == {"mode": "remove", "where": {"all": [
        {"col": "Carrier Name", "op": "in", "value": ["carrier"]},
        {"any": [{"col": "Qty", "op": ">", "value": 1}, {"not": {"col": "Carrier Name", "op": "is_blank"}}, None]},
        {"sql": "carrier = 'x' and units > 1"},
        {"col": "Ship day", "grain": "week", "op": "=", "value": "2026-03-09"},
        {"all": None},
    ]}}  # fmt: skip
    assert where["all"][0]["col"] == "Carrier"  # the params passed in are not changed


def test_moved_knows_which_table_a_name_belongs_to():
    join = {"on": [{"left": "id", "right": "id"}, {"left": "carrier", "right": "carrier"}], "how": "full", "match": "loose", "take": ["id", "carrier", "mode"]}
    left, right = {"id": "Shipment", "carrier": "Hauler"}, {"id": "Carrier id", "mode": "Mode"}
    assert catalog.moved(catalog.node("join"), join, [left, right]) == {
        "on": [{"left": "Shipment", "right": "Carrier id"}, {"left": "Hauler", "right": "carrier"}],
        "how": "full", "match": "loose", "take": ["Carrier id", "carrier", "Mode"],
    }  # fmt: skip
    assert catalog.moved(catalog.node("join"), join, [left]) == {**join, "on": [{"left": "Shipment", "right": "id"}, {"left": "Hauler", "right": "carrier"}]}


def test_moved_follows_names_into_the_settings_of_tables():
    ren = [{"carrier": "Carrier Name", "units": "Qty", "day": "Ship day"}]
    late = {"col": "units", "op": ">", "value": 0}
    group = {"by": [{"col": "carrier"}, {"col": "day", "grain": "week"}, "units"],
             "aggs": [{"name": "Total units", "agg": "sum", "col": "units", "where": late}, {"name": "Rows", "agg": "count"}]}  # fmt: skip
    assert catalog.moved(catalog.node("group"), group, ren) == {
        "by": [{"col": "Carrier Name"}, {"col": "Ship day", "grain": "week"}, "Qty"],
        "aggs": [{"name": "Total units", "agg": "sum", "col": "Qty", "where": {"col": "Qty", "op": ">", "value": 0}}, {"name": "Rows", "agg": "count"}],
    }  # fmt: skip
    pivot = {"rows": [{"col": "carrier"}], "columns": {"col": "day", "grain": "month"}, "value": {"agg": "avg", "col": "units", "where": {"sql": "units > 0"}}}
    assert catalog.moved(catalog.node("pivot"), pivot, ren) == {
        "rows": [{"col": "Carrier Name"}], "columns": {"col": "Ship day", "grain": "month"}, "value": {"agg": "avg", "col": "Qty", "where": {"sql": "units > 0"}},
    }  # fmt: skip
    unpivot = {"columns": ["units", "other"], "names_to": "units", "values_to": "carrier"}
    assert catalog.moved(catalog.node("unpivot"), unpivot, ren) == {"columns": ["Qty", "other"], "names_to": "units", "values_to": "carrier"}
    for kind, params in (("sql", {"sql": "select carrier from t"}), ("append", {"by": "name"}), ("source", {"columns": ["carrier", None]})):
        assert catalog.moved(catalog.node(kind), params, ren if kind != "source" else []) == params


def test_moved_leaves_settings_it_cannot_read_alone():
    ren = [{"a": "b"}]
    odd = [
        ("drop_columns", {"cols": "a"}), ("drop_columns", {"cols": [1, None, {"a": 1}]}), ("sort", {"by": "a"}), ("sort", {"by": ["a", 5]}),
        ("filter", {"where": "a"}), ("filter", {"where": {"all": "a"}}), ("filter", {"where": {"col": 5}}), ("update", {"set": {"col": "a"}}),
        ("set_types", {"columns": ["a"]}), ("rename", {"map": None}), ("edit_cells", {"edits": [["a"]]}), ("formula", {"name": None, "after": 3}),
        ("fill", {}), ("split", {"into": "a"}),
    ]  # fmt: skip
    for op, params in odd:
        assert catalog.moved(catalog.step(op), params, ren) == params, (op, params)
    for kind, params in (("join", {"on": "a", "take": "a"}), ("join", {"on": ["a", {"left": 1}]}), ("group", {"by": "a", "aggs": "a"}), ("pivot", {"value": "a", "columns": 5})):
        assert catalog.moved(catalog.node(kind), params, ren) == params, (kind, params)


@pytest.mark.parametrize("op", steps.OPS)
def test_a_moved_form_fits_the_renamed_table_and_the_old_form_does_not(ctx, op):
    """Rename every column of the table and move the form the same way: every reference finds its
    column again. The form as it was no longer fits, so nothing was left behind by luck."""
    renames = {name: f'{name} "new" näme' for name in HEADER}
    form = STEP_FORMS[op]
    after = catalog.moved(catalog.step(op), form, [renames])
    there = steps.StepCtx(ctx.src, [{**column, "name": renames[column["name"]]} for column in ctx.columns], "stock")
    steps.validate(op, after, there)
    names_no_column = op in ("set_types", "delete_rows", "random", "add_rows", "python", "sql")  # one skips columns that are gone, the other has none; a random number reads none
    assert refused(op, form, there) != names_no_column


def test_free_sql_lists_what_a_user_typed():
    assert catalog.free_sql(catalog.step("formula"), {"name": "x", "expr": "units * 2"}) == ["units * 2"]
    update = {"set": [{"col": "a", "expr": "a * 2"}, {"col": "b", "expr": "'kg'"}], "where": {"all": [{"sql": "uom = 'lb'"}, IS_A, {"not": {"sql": "a is null"}}]}}
    assert catalog.free_sql(catalog.step("update"), update) == ["a * 2", "'kg'", "uom = 'lb'", "a is null"]
    assert catalog.free_sql(catalog.step("filter"), {"where": {"any": [{"sql": "a > b"}, IS_A]}}) == ["a > b"]
    assert catalog.free_sql(catalog.step("filter"), {"where": IS_A}) == [] and catalog.free_sql(catalog.step("sort"), {"by": [{"col": "a"}]}) == []
    assert catalog.free_sql(catalog.node("sql"), {"sql": "select 1"}) == ["select 1"]
    group = {"by": [], "aggs": [{"name": "n", "agg": "count", "where": {"sql": "late"}}, {"name": "m", "agg": "count"}]}
    assert catalog.free_sql(catalog.node("group"), group) == ["late"]
    assert catalog.free_sql(catalog.node("pivot"), {"value": {"agg": "count", "where": {"sql": "late"}}}) == ["late"]
    assert catalog.free_sql(catalog.step("formula"), {"expr": None}) == [] and catalog.free_sql(catalog.step("update"), {"set": "x", "where": "y"}) == []


def test_every_label_is_the_formal_term():
    assert {entry["op"]: entry["label"] for entry in catalog.STEPS} == LABELS
    assert {entry["kind"]: entry["label"] for entry in catalog.NODES} == KIND_LABELS
    assert [entry["label"] for entry in catalog.CHECKS] == ["Primary key", "Unique", "Not null", "Accepted values", "Between", "Row count", "Row condition"]
    labels = lambda entry, name, key="options": [option["label"] for option in field(entry, name)[key]]  # noqa: E731
    group = catalog.node("group")
    assert labels(group, "aggs", "numbers") == [
        "Sum", "Mean", "Median", "Min", "Max", "Count", "Count distinct", "90th percentile", "Std dev", "Variance", "First", "Last", "Mode",
        "List", "Distinct list", "Percentile", "Product", "Weighted mean", "Arg max", "Arg min", "Correlation", "Slope", "Percent where",
    ]  # fmt: skip
    assert (field(group, "by")["label"], field(group, "aggs")["label"], field(group, "aggs")["where"]) == ("Group by", "Aggregations", "Where")
    assert labels(catalog.step("fill"), "mode") == ["Constant", "Forward fill", "Backward fill", "Mean", "Median", "Mode"]
    assert labels(catalog.step("running"), "fn") == ["Sum", "Mean", "Count", "Min", "Max", "Percent of total", "Median", "Product", "Count distinct"]
    assert labels(catalog.step("moving"), "fn") == ["Mean", "Sum", "Min", "Max", "Count", "Median", "Std dev"]
    assert labels(catalog.step("shift"), "fn") == ["Lag", "Lead", "First value", "Last value", "Nth value"]
    assert labels(catalog.step("rank"), "ties") == ["Rank", "Dense rank", "Row number", "Percent rank", "Cumulative distribution", "Ntile"]
    assert labels(catalog.step("scale"), "how") == ["Min-max", "Z-score"] and labels(catalog.step("flag_unusual"), "how") == ["Z-score", "IQR"]
    assert labels(catalog.step("bands"), "how") == ["Equal width", "Quantile", "Custom edges"]
    assert labels(catalog.step("across"), "fn") == ["Sum", "Mean", "Min", "Max", "Count non-null", "Coalesce"]
    assert labels(catalog.step("math"), "fn")[:6] == ["Add", "Subtract", "Multiply", "Divide", "Modulo", "Power"]
    assert labels(catalog.node("append"), "columns") == ["All", "Intersection", "First table"]
    by, order = field(catalog.step("running"), "by"), field(catalog.step("running"), "order")
    assert (by["label"], order["label"]) == ("Partition by", "Order by")


def test_a_join_is_named_formally_and_carries_its_picture():
    join = catalog.node("join")
    how = field(join, "how")
    assert [(option["value"], option["label"], option["venn"]) for option in how["options"]] == JOINS
    assert {option["value"] for option in how["options"]} == set(nodes.HOWS) and how["default"] == "left" and how["label"] == "Join type"
    assert {option["venn"] for option in how["options"]} == {"inner", "left", "right", "full", "left_anti", "left_semi", "cross"}
    on = field(join, "on")
    assert [(option["value"], option["label"]) for option in on["ops"]] == [("=", "="), ("<", "<"), ("<=", "<="), (">", ">"), (">=", ">="), ("nearest_before", "As-of")]
    for entry in entries():  # no other choice carries anything but a value and a label
        for f in entry["fields"]:
            if (key_of(entry), f["name"]) != ("join", "how"):
                assert all(set(option) == {"value", "label"} for option in f.get("options") or []), (key_of(entry), f["name"])


def test_the_step_and_the_table_python_do_not_read_alike():
    names = [entry["label"] for entry in entries()]
    assert len(names) == len(set(names))  # no two entries of the add menu share a label
    assert (catalog.step("python")["label"], catalog.node("python")["label"], catalog.node("sql")["label"]) == ("Python", "Python table", "SQL table")
    assert catalog.step("python")["group"] == catalog.node("python")["group"] == catalog.node("sql")["group"] == "Code"


def test_the_sql_table_and_the_harder_choices_are_named_in_plain_words():
    sql = catalog.node("sql")
    assert (sql["label"], sql["sentence"], sql["group"]) == ("SQL table", "A table from a SQL query.", "Code")
    assert [f["label"] for f in sql["fields"]] == ["SQL"] and search("query")[0] == "sql"
    replace = next(entry for entry in entries() if key_of(entry) == "replace")
    assert [o["label"] for o in field(replace, "mode")["options"]][-1] == "Regex"
    labels = {o["label"] for entry in entries() for f in entry["fields"] for o in [*(f.get("options") or []), *(f.get("numbers") or [])]}
    assert {"Sum", "Mean", "Median", "Std dev", "Count distinct", "Percentile", "90th percentile"} <= labels
    assert not labels & {"Total", "Average", "Spread", "Different values", "9 in 10 below", "Lowest", "Highest"}  # the descriptive names are gone
