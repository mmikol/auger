"""Every sort, filter and search of the grid against an independent computation (SPEC 2.1, 4).

The table mixes every family with blanks, ties, capitals, white space and values that look like
something else. What a request must return is worked out by the plain-Python rules of
test_rows_kit; the database is only asked through the functions under test.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta

import pytest

from app import cases, rows
from tests.helpers import add_table, table
from tests.verification.rows_api.test_rows_kit import expected, get, keep, post, use

KINDS = {"code": "text", "name": "text", "qty": "int", "price": "decimal", "ok": "bool", "day": "date", "seen": "datetime"}
NAMES = [
    "Reno NV", "reno nv", "RENO NV", "Reno, NV", "Memphis TN", " Memphis TN", "Dallas TX ", "dallas tx", "Zürich",
    "zürich", "Ångström", "é", "a,b", "100", "24,070", "yes", "No way", "O'Hare \"East\"", "50% off", "under_score",
    "", "  ", "\t", None, None,
]  # fmt: skip
QTYS = [None, 0, 1, -1, 5, 5, 5, 40, 4000, 24070, -20, 9007199254740993]
PRICES = [(None, None), ("0", 0.0), ("0.5", 0.5), ("12.5", 12.5), ("-3.25", -3.25), ("100", 100.0), ("1234567.89", 1234567.89), ("0.0000001", 1e-07)]
FLAGS = [None, True, False, False]
DAYS = [None, *(date(2026, 3, 1) + timedelta(days=offset) for offset in (0, 1, 8, 8, 9, 15, 19, 30))]
MOMENTS = [None, datetime(2026, 3, 9, 14, 30), datetime(2026, 3, 9, 14, 30, 15), datetime(2026, 3, 9), datetime(2025, 12, 31, 23, 59, 59)]


def _table() -> tuple[list[list], list[dict]]:
    """(cells as text for the file, the same rows as typed values with their row id and order)."""
    pick = random.Random(11)
    cells, typed = [], []
    for number in range(260):
        name, qty, (price_text, price) = pick.choice(NAMES), pick.choice(QTYS), pick.choice(PRICES)
        ok, day, seen = pick.choice(FLAGS), pick.choice(DAYS), pick.choice(MOMENTS)
        code = f"K{number:04d}"
        flag = None if ok is None else "true" if ok else "false"
        cells.append([code, name, qty, price_text, flag, day and day.isoformat(), seen and seen.isoformat(sep=" ")])
        typed.append({"__rid": str(number + 2), "__ord": number + 2, "code": code, "name": name, "qty": qty, "price": price, "ok": ok, "day": day, "seen": seen})
    return cells, typed


CELLS, ROWS = _table()

SORTS = [
    None,
    *([{"col": name, "dir": direction}] for name in ("name", "qty", "price", "ok", "day", "seen") for direction in ("asc", "desc")),
    [{"col": "name", "dir": "asc"}, {"col": "qty", "dir": "desc"}],
    [{"col": "ok", "dir": "desc"}, {"col": "day", "dir": "asc"}, {"col": "price", "dir": "asc"}],
    [{"col": "day", "dir": "desc"}, {"col": "name", "dir": "desc"}],
    [{"col": "qty", "dir": "asc"}, {"col": "qty", "dir": "desc"}],
    [{"col": "CODE", "dir": "DESC"}],
]


def _where(col: str, op: str, value=None) -> dict:
    return {"col": col, "op": op, "value": value}


FILTERS = [
    None,
    _where("name", "=", "Reno NV"), _where("name", "=", "reno nv"), _where("name", "=", " Memphis TN"), _where("name", "=", None),
    _where("name", "=", "  "), _where("name", "!=", "Reno NV"), _where("name", "!=", ""), _where("name", "=", "O'Hare \"East\""),
    _where("qty", "=", 5), _where("qty", "=", "5"), _where("qty", "!=", 5), _where("qty", "=", 9007199254740993), _where("qty", "=", None),
    _where("price", "=", 12.5), _where("price", "=", "100"), _where("price", "!=", 0), _where("price", "=", 1e-07),
    _where("ok", "=", True), _where("ok", "=", False), _where("ok", "!=", True), _where("ok", "=", None),
    _where("day", "=", "2026-03-09"), _where("day", "!=", "2026-03-09"), _where("seen", "=", "2026-03-09 14:30:00"),
    _where("seen", "=", "2026-03-09"), _where("qty", ">", 5), _where("qty", ">=", 5), _where("qty", "<", 0), _where("qty", "<=", 0),
    _where("price", ">", 0.5), _where("price", "<=", -3.25), _where("day", ">", "2026-03-09"), _where("day", "<=", "2026-03-09"),
    _where("seen", ">=", "2026-03-09 14:30:00"), _where("seen", "<", "2026-03-09"), _where("name", ">", "M"), _where("name", "<=", "Reno NV"),
    _where("qty", "between", [1, 40]), _where("qty", "between", [None, 0]), _where("qty", "between", [5, None]),
    _where("day", "between", ["2026-03-02", "2026-03-10"]), _where("price", "between", [0, 100]), _where("name", "between", ["a", "z"]),
    _where("name", "in", ["Reno NV", "é", None]), _where("name", "not_in", ["Reno NV", "é", None]), _where("name", "in", ["", "100"]),
    _where("qty", "in", [5, 40, "4000"]), _where("qty", "not_in", [5, None]), _where("day", "in", ["2026-03-09", "2026-03-31"]),
    _where("ok", "in", [True]), _where("name", "in", []), _where("name", "not_in", []),
    _where("name", "contains", "reno"), _where("name", "contains", "NV"), _where("name", "not_contains", "reno"), _where("name", "contains", ","),
    _where("name", "contains", "%"), _where("name", "contains", "_"), _where("name", "contains", "'"), _where("name", "starts_with", "re"),
    _where("name", "starts_with", " m"), _where("name", "ends_with", "tx"), _where("name", "ends_with", "x "), _where("qty", "contains", "40"),
    _where("qty", "starts_with", "-"), _where("price", "contains", ".5"), _where("day", "contains", "03-1"), _where("day", "ends_with", "9"),
    _where("seen", "contains", "14:30"), _where("ok", "contains", "tru"), _where("code", "ends_with", "7"),
    _where("name", "matches", "^[Rr]eno"), _where("name", "matches", "N.$"), _where("code", "matches", "K00[0-3]\\d"),
    *(_where(name, op) for name in KINDS for op in ("is_blank", "not_blank")),
    {"all": [_where("name", "contains", "reno"), _where("qty", ">", 0)]},
    {"any": [_where("name", "is_blank"), _where("qty", "<", 0), _where("ok", "=", True)]},
    {"not": _where("name", "contains", "reno")},
    {"not": {"any": [_where("qty", ">", 5), _where("price", "is_blank")]}},
    {"all": [{"any": [_where("day", "<", "2026-03-09"), _where("day", "is_blank")]}, {"not": _where("ok", "=", False)}, None]},
    {"all": []}, {"any": []},
    _where("__rid", "in", [str(number) for number in range(2, 262, 7)]), _where("__rid", "=", "5"), _where("__rid", "not_in", ["2", "3"]),
    {"all": [_where("__rid", "in", ["10", "11", "12", "999"]), _where("qty", "not_blank")]},
    # lists long enough to be looked up instead of compared value by value, in every position
    _where("name", "in", NAMES), _where("name", "not_in", NAMES), _where("name", "in", [name for name in NAMES if name and name.strip()]),
    _where("name", "not_in", [*NAMES[:12], *(f"nobody {number}" for number in range(40))]),
    _where("code", "in", [f"K{number:04d}" for number in range(0, 400, 3)]), _where("code", "not_in", [f"K{number:04d}" for number in range(0, 400, 3)]),
    _where("name", "in", ["Reno NV", 100, True, *(f"nobody {number}" for number in range(40))]),
    _where("name", "in", [None] * 30), _where("name", "not_in", ["", "  "] * 15),
    _where("qty", "in", list(range(-5, 45))), _where("day", "in", [f"2026-03-{day:02d}" for day in range(1, 29)]),
    {"not": {"any": [_where("__rid", "in", [str(number) for number in range(2, 262, 2)]), _where("name", "in", NAMES[:22])]}},
    {"all": [_where("__rid", "not_in", [str(number) for number in range(100, 200)]), {"any": [_where("code", "in", [f"K{number:04d}" for number in range(90, 130)]), _where("ok", "=", True)]}]},
]  # fmt: skip

SEARCHES = [
    None, "", "   ", "reno", "RENO NV", " memphis ", "5", "24,070", "4000", "4,000", "12.5", "yes", "no", "o", "y", "2026-03-1",
    "14:30", "zü", "K000", "zzz-nothing", ",", "é", "-", ".", "9007", "1e-07", "'", "\"east\"", "%", "true",
]  # fmt: skip


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    def make() -> dict:
        case = cases.create("Combinations")
        types = {"qty": "int", "price": "decimal", "ok": "bool", "day": "date", "seen": "datetime"}
        return {"case": case, "mix": add_table(case, "mix", list(KINDS), CELLS, types)}

    return keep(tmp_path_factory, make)


@pytest.fixture
def mix(kept, monkeypatch):
    use(kept, monkeypatch)
    return kept.case, kept["mix"]


def rids(case, nid, sort=None, model=None, q=None, **more) -> list[str]:
    found = rows.page(case, nid, 0, 1000, sort, model, q, **more)
    assert found["total"] == len(ROWS) and found["matched"] == len(found["rows"])
    return [line[0] for line in found["rows"]]


def test_the_table_holds_the_values_the_reference_is_worked_out_on(mix):
    case, nid = mix
    assert table(case, nid) == [tuple(row[name] for name in KINDS) for row in ROWS]


@pytest.mark.parametrize("position", range(len(SORTS)))
def test_every_filter_under_this_sort(mix, position):
    case, nid = mix
    sort = SORTS[position]
    reference = None if sort is None else [{**item, "col": item["col"].lower(), "dir": item["dir"].lower()} for item in sort]
    for model in FILTERS:
        assert rids(case, nid, sort, model) == expected(ROWS, KINDS, reference, model), (sort, model)


@pytest.mark.parametrize("q", SEARCHES, ids=[repr(q) for q in SEARCHES])
def test_every_sort_and_every_filter_under_this_search(mix, q):
    case, nid = mix
    for sort in SORTS[:-1]:
        assert rids(case, nid, sort, None, q) == expected(ROWS, KINDS, sort, None, q), (sort, q)
    for model in FILTERS:
        assert rids(case, nid, None, model, q) == expected(ROWS, KINDS, None, model, q), (model, q)


def test_a_sample_of_all_three_together_page_by_page(mix):
    case, nid = mix
    pick = random.Random(5)
    for _ in range(250):
        sort, model, q = pick.choice(SORTS[:-1]), pick.choice(FILTERS), pick.choice(SEARCHES)
        wanted = expected(ROWS, KINDS, sort, model, q)
        assert rids(case, nid, sort, model, q) == wanted, (sort, model, q)
        size, seen = pick.choice([1, 7, 37, 100]), []
        for offset in range(0, len(wanted) + size, size):
            found = rows.page(case, nid, offset, size, sort, model, q)
            assert found["matched"] == len(wanted)
            seen += [line[0] for line in found["rows"]]
            if size == 1 and offset > 20:
                break
        assert seen == wanted[: len(seen)] and (size == 1 or len(seen) == len(wanted)), (sort, model, q, size)


def test_the_answers_are_the_same_when_too_many_rows_pass_to_remember_them(mix, monkeypatch):
    """Up to rows.POSITIONS_MAX passing rows are remembered by position and paged from memory; past
    that every page tries the condition again. Both ways must give the same pages."""
    case, nid = mix
    monkeypatch.setattr(rows, "POSITIONS_MAX", 3)
    pick = random.Random(21)
    combos = [(sort, model, None) for sort in SORTS[:-1] for model in pick.sample(FILTERS, 30)]
    combos += [(pick.choice(SORTS[:-1]), pick.choice(FILTERS), q) for q in SEARCHES for _ in range(4)]
    seen_both = set()
    for sort, model, q in combos:
        wanted = expected(ROWS, KINDS, sort, model, q)
        assert rids(case, nid, sort, model, q) == wanted, (sort, model, q)
        assert [line[0] for line in rows.page(case, nid, 3, 9, sort, model, q)["rows"]] == wanted[3:12], (sort, model, q)
        seen_both.add(0 < len(wanted) <= 3)
    assert seen_both == {True, False}  # some results were small enough to remember even so
    remembered = case.memo["rows"].counts
    assert all((positions is None) == (matched > 3) for matched, positions in remembered.values()) and len(remembered) > 50


def test_the_same_answers_come_through_the_api(mix, client):
    case, nid = mix
    pick = random.Random(8)
    for number in range(80):
        sort, model, q = pick.choice(SORTS[:-1]), pick.choice(FILTERS), pick.choice(SEARCHES)
        wanted = expected(ROWS, KINDS, sort, model, q)
        query = {key: value for key, value in (("sort", sort), ("filter", model), ("q", q)) if value is not None}
        if number % 2:
            found = get(client, case.id, f"nodes/{nid}/rows", limit=1000, **query)
        else:
            found = post(client, case.id, f"nodes/{nid}/rows", {"limit": 1000, **query})
        assert [line[0] for line in found["rows"]] == wanted and found["matched"] == len(wanted), (sort, model, q)


def test_the_search_filter_recorded_as_a_step_keeps_the_rows_that_were_shown(mix):
    case, nid = mix
    for model in (None, _where("qty", ">", 0), _where("__rid", "not_in", ["2", "3"])):
        for q in ("reno", "5", "yes", "24,070", "o", "zzz-nothing", "2026-03"):
            found = rows.page(case, nid, 0, 1000, None, model, q)
            both = {"all": [model, found["search"]]}
            assert rids(case, nid, None, both) == [line[0] for line in found["rows"]], (model, q)
            assert rows.search_filter(q, found["columns"]) == found["search"]
    assert rows.page(case, nid, q="  ")["search"] is None and rows.search_filter(None, []) is None
    assert rows.search_filter("x", []) == {"any": []}


def test_a_long_list_of_row_ids_is_looked_up_not_compared_row_by_value(mix):
    """The "Show rows" of a check lists up to 5,000 row ids. Compared value by value that took 3 s
    per statement on two million rows (.build/defects-rows.md); as a look-up it takes 20 ms."""
    case, nid = mix
    many = [str(number) for number in range(2, 5002)]
    with case.lock:
        view = rows._view(case, nid, None, {"not": _where("__rid", "in", many)}, "reno")
    assert "IN (SELECT unnest([" in view.where and view.where.count("'2'") == 1
    assert rids(case, nid, None, _where("__rid", "in", many), "reno") == expected(ROWS, KINDS, None, None, "reno")
    assert rids(case, nid, None, _where("__rid", "not_in", many)) == []
    quoted = _where("name", "in", ["it's", 'say "hi"', "Reno NV", *many])
    assert rids(case, nid, None, quoted) == expected(ROWS, KINDS, None, _where("name", "in", ["Reno NV", "100"]))  # "100" is a row id too


def test_a_date_grain_and_number_ranges_filter_like_the_dimensions(mix):
    case, nid = mix
    week = {"col": "day", "grain": "week", "op": "=", "value": "2026-03-09"}
    in_week = [row["__rid"] for row in ROWS if row["day"] and date(2026, 3, 9) <= row["day"] <= date(2026, 3, 15)]
    assert rids(case, nid, None, week) == in_week and in_week
    month = {"col": "seen", "grain": "month", "op": "=", "value": "2025-12-01"}
    assert rids(case, nid, None, month) == [row["__rid"] for row in ROWS if row["seen"] and row["seen"].year == 2025]


def test_a_free_condition_is_part_of_the_filter(mix):
    case, nid = mix
    model = {"all": [{"sql": "qty * 2 > 50 and price is not null"}, _where("name", "not_blank")]}
    wanted = [
        row["__rid"]
        for row in ROWS
        if row["qty"] is not None and row["qty"] * 2 > 50 and row["price"] is not None and (row["name"] or "").strip()
    ]
    assert rids(case, nid, None, model) == wanted and wanted
