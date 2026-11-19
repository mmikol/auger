"""Shared helpers for the tests of the reading endpoints (rows, values, aggregates, similar,
profile, checks, search), plus a few tests of the helpers themselves.

    Kept(folder, case_id, made)     a case built once per module in a data folder of its own
    keep(tmp_path_factory, make)    build such a case: make() -> {"case": Case, ...what the tests need}
    use(kept, monkeypatch)          point DATA_DIR at it for one test (after the `data_dir` fixture)
    get(client, case_id, path, **query) / post(client, case_id, path, body)   -> the JSON of a 200 answer
    refused(response, status=400)   -> the message of an error answer, checked for words the user must not see
    sample()                        the practice case as the import leaves it (tests/fixtures/practice.py)
    read_csv(name)                  (header, rows) of a practice file, read with Python's csv module
    add_generated(case, name, header, select, rows, types)   a table whose rows a SQL SELECT over range() makes
    passes(model, row)              the Filter model of SPEC 2.1 worked out in plain Python on a row dict
    said(value)                     the plain text a value is compared and searched in
    found_by(q, row, kinds)         the grid's search worked out in plain Python
    sort_rows(rows, sort)           rows (dicts with "__ord") in the order the grid sort gives
    expected(rows, kinds, sort, model, q)   the rids a page request must return, in order
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

import orjson

from app import cases, ingest, nodes, steps
from app.case import Case
from app.config import settings

SAMPLE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
TRUTH = json.loads((SAMPLE / "truth.json").read_text(encoding="utf-8"))
WHITE = " \t\n\r "
BANNED = (
    "null", "tuple", "cardinality", "predicate", "p-value", "significant", "standard deviation", "standard error",
    "outlier", "regex", "simpson", "blend",
)  # fmt: skip


@dataclass
class Kept:
    folder: Path
    case_id: str
    made: dict = field(default_factory=dict)

    def __getitem__(self, key: str) -> Any:
        return self.made[key]

    @property
    def case(self) -> Case:
        return cases.get(self.case_id)


def keep(tmp_path_factory, make: Callable[[], dict], name: str = "kept") -> Kept:
    """Build a case once (for a module) in a data folder of its own and close it again."""
    folder = tmp_path_factory.mktemp(name) / "data"
    before = settings.DATA_DIR
    settings.DATA_DIR = folder
    try:
        made = make()
        return Kept(folder, made["case"].id, {key: value for key, value in made.items() if key != "case"})
    finally:
        cases.close_all()
        settings.DATA_DIR = before


def use(kept: Kept, monkeypatch) -> Kept:
    """Make the kept case the one this test's client and cases.get() see."""
    monkeypatch.setattr(settings, "DATA_DIR", kept.folder)
    return kept


def _query(query: dict) -> dict:
    return {key: orjson.dumps(value).decode() if isinstance(value, (dict, list)) else value for key, value in query.items()}


def get(client, case_id: str, path: str, **query: Any) -> Any:
    response = client.get(f"/api/cases/{case_id}/{path}", params=_query(query))
    assert response.status_code == 200, response.text[:400]
    return response.json()


def post(client, case_id: str, path: str, body: dict) -> Any:
    response = client.post(f"/api/cases/{case_id}/{path}", json=body)
    assert response.status_code == 200, response.text[:400]
    return response.json()


def ask(client, case_id: str, path: str, **query: Any):
    """The raw response of a GET, for the requests that are meant to fail."""
    return client.get(f"/api/cases/{case_id}/{path}", params=_query(query))


def refused(response, status: int = 400) -> str:
    """The message (and hint) of an error answer; it must be in plain words."""
    assert response.status_code == status, response.text[:400]
    error = response.json()["error"]
    text = f'{error["message"]} {error.get("hint") or ""}'
    assert error["message"] and not any(re.search(rf"\b{re.escape(word)}\b", text.lower()) for word in BANNED), text
    return text


def read_csv(name: str) -> tuple[list[str], list[list[str]]]:
    with open(SAMPLE / name, newline="", encoding="utf-8") as handle:
        header, *rows = csv.reader(handle)
    return header, rows


def sample() -> dict:
    """The practice EDA as a drop of its four files leaves it: {"case", "shipments": nid, "lanes", "carriers", "dc_daily"}."""
    from tests.fixtures.practice import make_practice_case

    case = make_practice_case()
    return {"case": case, **{node["name"]: nid for nid, node in case.recipe["nodes"].items()}}


def add_generated(case: Case, name: str, header: list[str], select: str, rows: int, types: dict | None = None) -> str:
    """A file table of `rows` rows made in the database: `select` gives one text expression per
    column over range(rows) AS t(i). Row i is line i + 2 of the "file" (the header is line 1)."""
    file_id = ingest.load_rows(case, f"{name}.csv", [header])
    with case.db() as cur:
        cur.execute(f"INSERT INTO {ingest.raw_table(file_id, 0)} SELECT {select}, i + 2 FROM range({rows}) t(i)")
    params = {"file_id": file_id, "sheet": 0, "header_row": 1, "first_row": 2, "last_row": None, "columns": list(header)}
    nid = nodes.add_node(case, "source", [], params, name=name)
    if types:
        steps.add_step(case, nid, "set_types", {"columns": types}, auto=True)
    return nid


# ---------------------------------------------------------------- the rules, worked out in plain Python


def is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip(WHITE) == "")


def said(value: Any) -> str | None:
    """The plain text a value is compared and searched in (None for a blank that holds nothing)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return repr(value)
    return str(value)


def _same_kind(value: Any, wanted: Any) -> Any:
    """`wanted` (a JSON value, or the text of one) as the kind of value the cell holds."""
    if wanted is None:
        return wanted
    if isinstance(value, bool):
        return {"yes": True, "true": True, "no": False, "false": False}[wanted.lower()] if isinstance(wanted, str) else wanted
    if isinstance(value, datetime):
        return datetime.fromisoformat(wanted)
    if isinstance(value, date):
        return date.fromisoformat(wanted)
    if isinstance(value, (int, float)) and isinstance(wanted, str):
        return int(wanted) if re.fullmatch(r"-?\d+", wanted) else float(wanted)
    if isinstance(value, str) and not isinstance(wanted, str):  # a text column compares with the text of the value
        return ("true" if wanted else "false") if isinstance(wanted, bool) else str(wanted)
    return wanted


def passes(model: Any, row: dict) -> bool:
    """SPEC 2.1 on one row: a blank never matches a comparison; "in" with a null matches blanks."""
    if model is None:
        return True
    if "all" in model:
        return all(passes(part, row) for part in model["all"])
    if "any" in model:
        return any(passes(part, row) for part in model["any"])
    if "not" in model:
        return not passes(model["not"], row)
    value, op, wanted = row[model["col"]], model["op"], model.get("value")
    blank = is_blank(value)
    if op == "is_blank":
        return blank
    if op == "not_blank":
        return not blank
    if op in ("=", "!="):
        same = blank if is_blank(wanted) else (not blank and value == _same_kind(value, wanted))
        return same if op == "=" else not same
    if op in ("in", "not_in"):
        inside = (blank and any(is_blank(item) for item in wanted)) or (
            value is not None and any(not is_blank(item) and value == _same_kind(value, item) for item in wanted)
        )
        return inside if op == "in" else not inside
    if op in ("contains", "not_contains", "starts_with", "ends_with"):
        text, needle = said(value), str(wanted).lower()
        found = text is not None and {
            "contains": needle in text.lower(),
            "not_contains": needle in text.lower(),
            "starts_with": text.lower().startswith(needle),
            "ends_with": text.lower().endswith(needle),
        }[op]
        return not found if op == "not_contains" else found
    if op == "matches":
        return value is not None and re.search(wanted, said(value)) is not None
    if blank:
        return False
    if op == "between":
        low, high = (_same_kind(value, bound) for bound in wanted)
        return (low is None or value >= low) and (high is None or value <= high)
    wanted = _same_kind(value, wanted)
    return {">": value > wanted, ">=": value >= wanted, "<": value < wanted, "<=": value <= wanted}[op]


def found_by(q: Any, row: dict, kinds: dict[str, str]) -> bool:
    """The grid's search on one row: some visible column holds the text, ignoring case. A number is
    looked at in its plain form (and thousands separators typed into the search do not count), a
    yes/no value as "yes" or "no". `kinds` is {column: family}. Nothing typed finds every row."""
    needle = q.strip().lower() if isinstance(q, str) else ""
    if not needle:
        return True
    for name, family in kinds.items():
        value = row[name]
        if value is None:
            continue
        if family == "bool":
            hit = needle in ("yes" if value else "no")
        elif family in ("int", "decimal"):
            digits = needle.replace(",", "")
            hit = digits != "" and digits in said(value).lower()
        else:
            hit = needle in said(value).lower()
        if hit:
            return True
    return False


def sort_rows(rows: list[dict], sort: list[dict] | None) -> list[dict]:
    """The grid's order: by each key in turn, text ignoring case, blanks last whatever the
    direction, ties in display order."""
    ordered = sorted(rows, key=lambda row: row["__ord"])
    for item in reversed(sort or []):
        name, descending = item["col"], item.get("dir") == "desc"

        def key(row: dict) -> Any:
            value = row[name]
            return value.lower() if isinstance(value, str) else value

        filled = [row for row in ordered if not is_blank(row[name])]
        blank = [row for row in ordered if is_blank(row[name])]
        if descending:  # stable both ways: equal keys keep their display order
            filled.reverse()
            filled.sort(key=key)
            filled.reverse()
        else:
            filled.sort(key=key)
        ordered = filled + blank
    return ordered


def expected(rows: list[dict], kinds: dict[str, str], sort: Any = None, model: Any = None, q: Any = None) -> list[str]:
    """The row ids a page request for the whole table must return, in order."""
    kept = [row for row in rows if passes(model, row) and found_by(q, row, kinds)]
    return [row["__rid"] for row in sort_rows(kept, sort)]


# ---------------------------------------------------------------- tests of the helpers


def test_the_python_filter_follows_spec_2_1():
    row = {"city": "Reno NV", "units": 5, "day": date(2026, 3, 9), "note": "  ", "late": True, "gone": None}
    assert passes({"col": "city", "op": "contains", "value": "reno"}, row)
    assert passes({"col": "city", "op": "=", "value": "Reno NV"}, row) and not passes({"col": "city", "op": "=", "value": "reno nv"}, row)
    assert passes({"col": "units", "op": "between", "value": [5, 5]}, row) and not passes({"col": "units", "op": ">", "value": 5}, row)
    assert passes({"col": "day", "op": ">=", "value": "2026-03-09"}, row) and not passes({"col": "day", "op": "<", "value": "2026-03-09"}, row)
    assert passes({"col": "note", "op": "is_blank"}, row) and passes({"col": "note", "op": "in", "value": [None, "x"]}, row)
    assert not passes({"col": "gone", "op": "!=", "value": None}, row) and passes({"col": "gone", "op": "!=", "value": 3}, row)
    assert not passes({"col": "gone", "op": "<", "value": 3}, row) and passes({"not": {"col": "gone", "op": "<", "value": 3}}, row)
    assert passes({"col": "late", "op": "=", "value": True}, row) and passes({"col": "late", "op": "contains", "value": "TRU"}, row)
    assert passes({"col": "late", "op": "=", "value": "Yes"}, row) and not passes({"col": "late", "op": "=", "value": "no"}, row)
    assert passes({"col": "units", "op": "=", "value": "5"}, row) and passes({"col": "units", "op": "<", "value": "5.5"}, row)
    assert not passes({"col": "units", "op": "=", "value": "9007199254740993"}, {"units": 9007199254740992})
    assert passes({"col": "city", "op": "in", "value": [100, True]}, {"city": "100"}) and passes({"col": "city", "op": "=", "value": True}, {"city": "true"})
    assert passes({"col": "city", "op": "matches", "value": "^Re.o"}, row) and not passes({"col": "city", "op": "matches", "value": "^eno"}, row)
    assert passes({"all": []}, row) and not passes({"any": []}, row)


def test_the_python_sort_keeps_blanks_last_and_ties_in_display_order():
    rows = [{"__ord": n, "v": v} for n, v in enumerate(["b", None, "A", "a", " ", "C"])]
    assert [row["__ord"] for row in sort_rows(rows, [{"col": "v", "dir": "asc"}])] == [2, 3, 0, 5, 1, 4]
    assert [row["__ord"] for row in sort_rows(rows, [{"col": "v", "dir": "desc"}])] == [5, 0, 2, 3, 1, 4]
    assert [row["__ord"] for row in sort_rows(rows, None)] == [0, 1, 2, 3, 4, 5]


def test_the_python_search_follows_the_rules_of_the_grid():
    assert [said(v) for v in (5, 2.5, True, date(2026, 3, 9), datetime(2026, 3, 9, 14, 30), "x", None)] == [
        "5", "2.5", "true", "2026-03-09", "2026-03-09 14:30:00", "x", None,
    ]  # fmt: skip
    kinds = {"a": "text", "n": "int", "ok": "bool", "day": "date"}
    row = {"a": "Reno NV", "n": 24070, "ok": True, "day": date(2026, 3, 9)}
    assert found_by(" RENO ", row, kinds) and found_by("24,070", row, kinds) and found_by("407", row, kinds)
    assert found_by("yes", row, kinds) and found_by("ye", row, kinds) and not found_by("true", row, kinds)
    assert found_by("03-09", row, kinds) and not found_by("nope", row, kinds) and not found_by(",", {**row, "a": "x"}, kinds)
    assert found_by("", row, kinds) and found_by(None, row, kinds) and not found_by("reno", row, {})
