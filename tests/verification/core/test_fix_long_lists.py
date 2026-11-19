"""Fix 9 (found by the rows builder, .build/defects-rows.md 1): a long "is one of" list - the
thousands of row ids behind the "Show rows" of a check - is looked up instead of compared value by
value. The rows it selects are the ones Python finds with a set, for every kind of column, every
length of list and wherever a filter can stand; and it is no longer slower than a short list."""

from __future__ import annotations

import time
from datetime import date, datetime, timedelta

import pytest

from app import nodes, steps
from app import sqlutil as u
from app.filters import LONG_LIST, compile_filter
from tests.helpers import add_step, add_table, column, table

ROWS = 4000
START = datetime(2026, 1, 1)


def value_of(family: str, n: int):
    """The cell of row n in the column of this family (some rows are blank)."""
    if family == "text":
        return None if n % 53 == 0 else "" if n % 59 == 0 else f"v{n % 997}"
    if family == "int":
        return None if n % 61 == 0 else n % 1500
    if family == "decimal":
        return None if n % 67 == 0 else (n % 800) / 4
    if family == "bool":
        return None if n % 71 == 0 else n % 2 == 0
    if family == "date":
        return None if n % 73 == 0 else (START + timedelta(days=n % 500)).date()
    return None if n % 79 == 0 else START + timedelta(hours=n % 900)


FAMILIES = ("text", "int", "decimal", "bool", "date", "datetime")
TYPES = {"text": "VARCHAR", "int": "BIGINT", "decimal": "DOUBLE", "bool": "BOOLEAN", "date": "DATE", "datetime": "TIMESTAMP"}


@pytest.fixture(scope="module")
def cur():
    con = u.connect(threads=2)
    cursor = con.cursor()
    cursor.execute("CREATE TABLE t (id INTEGER, " + ", ".join(f'"{family}" {TYPES[family]}' for family in FAMILIES) + ")")
    rows = [[n, *(value_of(family, n) for family in FAMILIES)] for n in range(ROWS)]
    cursor.execute("INSERT INTO t VALUES " + ", ".join("(" + ", ".join(u.lit(value) for value in row) + ")" for row in rows))
    yield cursor
    con.close()


@pytest.fixture(scope="module")
def columns(cur):
    return u.columns_of(cur, "t")


def sent(value):
    """A value as a client sends it in a filter."""
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    return value.isoformat() if isinstance(value, date) else value


def some_values(family: str, size: int) -> list:
    """`size` different values to look for: every other one is in the column, the rest are not."""
    there = list(dict.fromkeys(value for value in (value_of(family, n) for n in range(0, ROWS, 3)) if value not in (None, "")))
    absent = {
        "text": lambda n: f"nothing {n}",
        "int": lambda n: 100000 + n,
        "decimal": lambda n: 0.125 + n,
        "bool": lambda n: True,
        "date": lambda n: date(1990, 1, 1) + timedelta(days=n),
        "datetime": lambda n: datetime(1990, 1, 1, 0, 30) + timedelta(hours=n),
    }[family]
    picked = [there[n // 2 % len(there)] if n % 2 == 0 else absent(n) for n in range(size * 2)]
    return list(dict.fromkeys(picked))[:size]


def ids(cur, where: str) -> list[int]:
    return [row[0] for row in cur.execute(f"SELECT id FROM t WHERE {where} ORDER BY id").fetchall()]


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("size", [0, 1, LONG_LIST, LONG_LIST + 1, 60, 400, 3000])
def test_a_list_of_any_length_selects_the_rows_python_finds(cur, columns, family, size):
    values = some_values(family, size)
    wanted = set(values)
    for with_blank in (False, True):
        asked = [sent(value) for value in values] + ([None, values[0]] if with_blank and values else [None] if with_blank else [])
        found = [n for n in range(ROWS) if value_of(family, n) in wanted or (with_blank and value_of(family, n) in (None, ""))]
        assert ids(cur, compile_filter({"col": family, "op": "in", "value": asked}, columns, "t")) == found
        rest = sorted(set(range(ROWS)) - set(found))
        assert ids(cur, compile_filter({"col": family, "op": "not_in", "value": asked}, columns, "t")) == rest
    if size in (1, 400) and family != "bool":
        assert 0 < len(found) < ROWS  # the question was a real one


def test_only_a_long_list_is_written_as_a_look_up(columns):
    short = compile_filter({"col": "int", "op": "in", "value": list(range(LONG_LIST)) + [None, ""]}, columns)
    long = compile_filter({"col": "int", "op": "in", "value": list(range(LONG_LIST + 1))}, columns)
    assert "unnest" not in short and short.count(",") == LONG_LIST  # the values, then ", FALSE"
    assert f'"int" IN (SELECT unnest([0, 1, 2, ' in long and long.endswith("20])), FALSE))")


def test_long_lists_of_mixed_spellings(cur, columns):
    numbers = [n if n % 3 else float(n) if n % 2 else str(n) for n in range(0, 90, 2)] + ["1,000", "$12", 7.25]
    found = [n for n in range(ROWS) if value_of("decimal", n) is not None and (value_of("decimal", n) in set(range(0, 90, 2)) or value_of("decimal", n) in (1000.0, 12.0, 7.25))]
    assert ids(cur, compile_filter({"col": "decimal", "op": "in", "value": numbers}, columns)) == found and found
    days = [(START + timedelta(days=n)).date() for n in range(0, 60, 2)]
    spelled = [day.isoformat() if n % 2 else f"{day.month}/{day.day}/{day.year}" for n, day in enumerate(days)]
    spelled += ["2026-01-02 08:00:00", "2026-01-04T00:00"]  # a time of day never is a date; midnight is the day itself
    wanted = {*days, date(2026, 1, 4)}
    found = [n for n in range(ROWS) if value_of("date", n) in wanted]
    assert ids(cur, compile_filter({"col": "date", "op": "in", "value": spelled}, columns)) == found and found
    months = [f"2026-{month:02d}-01" for month in range(1, 13)] + [f"2027-{month:02d}-01" for month in range(1, 13)]
    in_months = [n for n in range(ROWS) if value_of("date", n) is not None]  # every day of 2026 and early 2027 falls in one
    assert ids(cur, compile_filter({"col": "date", "grain": "month", "op": "in", "value": months}, columns)) == in_months
    repeated = [True] * 30 + ["yes", "TRUE", 1]  # the same value many times is still one value
    assert ids(cur, compile_filter({"col": "bool", "op": "in", "value": repeated}, columns)) == [n for n in range(ROWS) if value_of("bool", n) is True]
    assert ids(cur, compile_filter({"col": "bool", "op": "not_in", "value": [*repeated, None]}, columns)) == [n for n in range(ROWS) if value_of("bool", n) is False]
    odd = ["it's", 'say "hi"', "Zoë 日本", "a\x00b", "'); DROP TABLE t; --", "v5", *(f"none {n}" for n in range(30))]
    assert ids(cur, compile_filter({"col": "text", "op": "in", "value": odd}, columns)) == [n for n in range(ROWS) if value_of("text", n) == "v5"]


def test_a_long_list_wherever_a_filter_stands(case):
    rows = [[f"S{n}", str(n % 9), "x"] for n in range(300)]
    nid = add_table(case, "ship ments", ["id", "units", "note"], rows, types={"units": "int"})
    picked = [f"S{n}" for n in range(0, 300, 2)] + ["nowhere"]  # 151 values
    assert len(picked) > LONG_LIST
    counted = nodes.add_node(case, "group", [nid], {"by": [], "aggs": [{"name": "picked", "agg": "sum", "col": "units", "where": {"col": "id", "op": "in", "value": picked}}, {"name": "rest", "agg": "count", "where": {"col": "id", "op": "not_in", "value": picked}}]})
    assert table(case, counted) == [(sum(n % 9 for n in range(0, 300, 2)), 150)]
    add_step(case, nid, "update", set=[{"col": "note", "expr": "'even'"}], where={"col": "id", "op": "in", "value": picked})
    assert column(case, nid, "note") == ["even" if n % 2 == 0 else "x" for n in range(300)]
    nested = {"not": {"any": [{"col": "id", "op": "in", "value": picked}, {"col": "units", "op": "in", "value": list(range(3, 30))}]}}
    sid = add_step(case, nid, "filter", where=nested)
    assert column(case, nid, "id") == [f"S{n}" for n in range(300) if n % 2 and n % 9 < 3]
    steps.update_step(case, nid, sid, {"where": {"col": "id", "op": "not_in", "value": picked}, "mode": "remove"})
    assert column(case, nid, "id") == [f"S{n}" for n in range(0, 300, 2)]
    assert steps.describe(case.recipe["nodes"][nid]["steps"][-1]).startswith('Filter: Remove id Not in ("S0", "S2"')


def test_a_long_list_costs_no_more_than_a_short_one():
    con = u.connect(threads=2)
    try:
        cur = con.cursor()
        cur.execute("CREATE TABLE big AS SELECT CAST(i AS VARCHAR) AS r, i % 7 AS g FROM range(300000) t(i)")
        columns = u.columns_of(cur, "big")
        wanted = [str(n) for n in range(0, 300000, 100)]  # 3,000 row ids

        def timed(sql: str) -> tuple[float, list]:
            started = time.monotonic()
            found = cur.execute(sql).fetchall()
            return time.monotonic() - started, found

        where = compile_filter({"col": "r", "op": "in", "value": wanted}, columns)
        compared = f"coalesce(r IN ({', '.join(u.lit(value) for value in wanted)}), FALSE)"  # how it was written before
        for query in ("SELECT count(*) FROM big WHERE NOT {}", "SELECT g, count(*) FILTER (WHERE {}) FROM big GROUP BY g ORDER BY g"):
            slow, old = timed(query.format(compared))
            quick, new = min(timed(query.format(where)) for _ in range(3))
            assert new == old and quick < slow / 3, (quick, slow)
    finally:
        con.close()
