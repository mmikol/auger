"""The awkward tables: names with quotes, keywords and a column called "rowid"; no rows; one row;
many columns; long and odd cells. And every request that cannot be answered says why in plain words."""

from __future__ import annotations

from datetime import date

import pytest

from app import engine, nodes, rows
from tests.helpers import add_step, add_table
from tests.verification.rows_api.test_rows_kit import add_generated, ask, expected, get, post, refused

TABLE = 'my "table" o\'clock; drop'
NASTY = ["select", "from", 'a "quoted" name', "it's", "naïve café", "rowid", "order by", "1st", "x.y", "%", "📦 units", "NULL", "count(*)", "q", "at"]
KINDS = {name: "text" for name in NASTY} | {"1st": "int", "📦 units": "decimal", "NULL": "bool", "count(*)": "date"}


def _nasty_rows() -> tuple[list[list], list[dict]]:
    cells, typed = [], []
    for number in range(60):
        text = {name: f"{name[:3]}-{number % 7}" if number % 11 else None for name in NASTY}
        text |= {"it's": ["O'Brien", 'say "hi"', "50%", "a_b", "back\\slash", "tab\there", "new\nline", "sémi; colon", ""][number % 9]}
        values = {
            **text,
            "1st": number % 5 - 2,
            "📦 units": (number * 37 % 100) / 4,
            "NULL": number % 3 == 0,
            "count(*)": f"2026-03-{number % 28 + 1:02d}",
            "rowid": f"r{59 - number:02d}",
        }
        cells.append([None if values[name] is None else str(values[name]).lower() if isinstance(values[name], bool) else str(values[name]) for name in NASTY])
        typed.append({**values, "count(*)": date.fromisoformat(values["count(*)"]), "__rid": str(number + 2), "__ord": number + 2})
    return cells, typed


CELLS, ROWS = _nasty_rows()


@pytest.fixture
def nasty(case):
    types = {"1st": "int", "📦 units": "decimal", "NULL": "bool", "count(*)": "date"}
    return case, add_table(case, TABLE, NASTY, CELLS, types)


def rids(found: dict) -> list[str]:
    return [line[0] for line in found["rows"]]


def test_every_read_works_on_names_that_look_like_sql(nasty, client):
    case, nid = nasty
    plain = get(client, case.id, f"nodes/{nid}/rows", limit=1000)
    assert [column["name"] for column in plain["columns"]] == NASTY and rids(plain) == expected(ROWS, KINDS)
    for name in NASTY:
        for direction in ("asc", "desc"):
            sort = [{"col": name, "dir": direction}]
            assert rids(get(client, case.id, f"nodes/{nid}/rows", sort=sort, limit=1000)) == expected(ROWS, KINDS, sort), sort
        model = {"col": name, "op": "not_blank"}
        assert rids(get(client, case.id, f"nodes/{nid}/rows", filter=model, limit=1000)) == expected(ROWS, KINDS, None, model)
        listed = get(client, case.id, f"nodes/{nid}/values", col=name, limit=1000)
        assert sum(item["n"] for item in listed["values"]) + listed["blank"] == 60, name
        footer = get(client, case.id, f"nodes/{nid}/aggregates", col=name)
        assert footer["rows"] == 60 and footer["filled"] == 60 - listed["blank"] and footer["distinct"] == listed["distinct"], name
        value = next(row[name] for row in ROWS if row[name] not in (None, ""))
        same = sum(1 for row in ROWS if row[name] == value)
        sent = str(value).lower() if isinstance(value, bool) else str(value)
        assert get(client, case.id, f"nodes/{nid}/similar", col=name, value=sent) == {"rows": same}, name
    for q in ("o'b", '"hi"', "50%", "a_b", "back\\", "tab\the", "new\nli", "; colon", "sel-3", "📦", "yes", "2026-03-0", "-2", "6.25"):
        assert rids(get(client, case.id, f"nodes/{nid}/rows", q=q, limit=1000)) == expected(ROWS, KINDS, None, None, q), q
    both = {"all": [{"col": "it's", "op": "contains", "value": "'"}, {"col": 'a "quoted" name', "op": "starts_with", "value": 'a "'}]}
    sort = [{"col": "rowid", "dir": "desc"}, {"col": "select", "dir": "asc"}]
    assert rids(post(client, case.id, f"nodes/{nid}/rows", {"filter": both, "sort": sort, "q": "o'"})) == expected(ROWS, KINDS, sort, both, "o'")


def test_a_column_called_rowid_does_not_confuse_the_paging(nasty):
    case, nid = nasty
    assert case.memo.get("rows") is None or engine.ensure(case, nid) not in case.memo["rows"].facts
    order = expected(ROWS, KINDS)
    for offset, limit in ((0, 7), (7, 7), (53, 20), (59, 1), (60, 5)):
        found = rows.page(case, nid, offset, limit)
        assert rids(found) == order[offset : offset + limit] and (found["total"], found["matched"]) == (60, 60)
    assert case.memo["rows"].facts[engine.ensure(case, nid)] == (60, False)  # no row positions to read by: sorted instead
    by_own_rowid = expected(ROWS, KINDS, [{"col": "rowid", "dir": "asc"}])
    assert rids(rows.page(case, nid, 10, 15, [{"col": "rowid", "dir": "asc"}])) == by_own_rowid[10:25] and by_own_rowid[0] == "61"
    assert rids(rows.page(case, nid, filter={"col": "rowid", "op": "<", "value": "r03"})) == ["59", "60", "61"]
    assert rows.page(case, nid, q="r59")["matched"] == 1 and rows.similar(case, nid, "ROWID", "r00") == {"rows": 1}


def test_profile_checks_and_search_take_the_same_names(nasty, client):
    case, nid = nasty
    profiled = get(client, case.id, f"nodes/{nid}/profile")
    assert [column["name"] for column in profiled["columns"]] == NASTY and profiled["rows"] == 60
    assert set(profiled["widths"]) == set(NASTY) and profiled["grain"]["sentence"] == "One row = one rowid."
    found = get(client, case.id, f"nodes/{nid}/checks")
    assert found["grain"]["sentence"] == profiled["grain"]["sentence"]
    for check in found["checks"]:
        assert not check["id"].endswith(":failed"), check["id"]
        if check["show"] is not None:
            assert post(client, case.id, f"nodes/{nid}/rows", {"filter": check["show"], "limit": 0})["matched"] >= 1, check["id"]
    hits = get(client, case.id, "search", q="o'brien")["hits"]
    assert hits == [{"node": nid, "table": TABLE, "col": "it's", "value": "O'Brien", "rows": 7}]
    assert 'in my "table" o\'clock; drop.' in refused(ask(client, case.id, f"nodes/{nid}/rows", sort=[{"col": "nope", "dir": "asc"}]))


def test_a_table_without_rows(case, client):
    nid = add_table(case, "empty", ["a", "b", "c"], [], {"b": "int", "c": "date"})
    found = get(client, case.id, f"nodes/{nid}/rows", sort=[{"col": "b", "dir": "desc"}], filter={"col": "a", "op": "=", "value": "x"}, q="x")
    assert found["rows"] == [] and (found["total"], found["matched"], found["edited"]) == (0, 0, {})
    assert [column["family"] for column in found["columns"]] == ["text", "int", "date"]
    assert get(client, case.id, f"nodes/{nid}/rows", offset=5)["rows"] == []
    assert get(client, case.id, f"nodes/{nid}/values", col="a") == {"values": [], "distinct": 0, "blank": 0}
    assert get(client, case.id, f"nodes/{nid}/aggregates", col="b") == {"rows": 0, "filled": 0, "distinct": 0, "sum": None, "avg": None, "min": None, "max": None}
    assert get(client, case.id, f"nodes/{nid}/aggregates", col="c") == {"rows": 0, "filled": 0, "distinct": 0, "min": None, "max": None}
    assert get(client, case.id, f"nodes/{nid}/similar", col="a", value="x") == {"rows": 0}
    profiled = get(client, case.id, f"nodes/{nid}/profile")
    assert profiled["rows"] == profiled["total"] == 0 and profiled["grain"]["sentence"] == "The table has no rows."
    assert [column["blank"] for column in profiled["columns"]] == [0, 0, 0] and set(profiled["widths"]) == {"a", "b", "c"}
    checked = get(client, case.id, f"nodes/{nid}/checks")
    assert checked["checks"] == [] and checked["grain"]["sentence"] == "The table has no rows."
    assert get(client, case.id, "search", q="x") == {"hits": [], "not_searched": 0, "note": None}
    assert get(client, case.id, "checks/summary") == {"nodes": {nid: {"red": 0, "amber": 0, "note": 0}}}


def test_a_table_with_one_row_and_one_column(case, client):
    nid = add_table(case, "one", ["only"], [["  The Value  "]])
    found = get(client, case.id, f"nodes/{nid}/rows", sort=[{"col": "only", "dir": "desc"}], q="value")
    assert found["rows"] == [["2", "  The Value  "]] and (found["total"], found["matched"]) == (1, 1)
    assert get(client, case.id, f"nodes/{nid}/rows", offset=1)["rows"] == []
    assert get(client, case.id, f"nodes/{nid}/values", col="only") == {"values": [{"value": "  The Value  ", "n": 1}], "distinct": 1, "blank": 0}
    assert get(client, case.id, f"nodes/{nid}/aggregates", col="only") == {"rows": 1, "filled": 1, "distinct": 1}
    assert get(client, case.id, f"nodes/{nid}/similar", col="only", value="  The Value  ", rid="2") == {"rows": 0}
    assert get(client, case.id, f"nodes/{nid}/profile")["grain"]["sentence"] == "One row = one only."
    assert get(client, case.id, "search", q="the val")["hits"] == [{"node": nid, "table": "one", "col": "only", "value": "  The Value  ", "rows": 1}]


def test_many_columns_and_long_or_odd_cells(case, client):
    wide = add_generated(case, "wide", [f"c{number}" for number in range(300)], ", ".join(f"CAST(i * {number} AS VARCHAR)" for number in range(300)), 40)
    found = get(client, case.id, f"nodes/{wide}/rows", q="11661", limit=5)  # 39 * 299, the last cell of the last row
    assert rids(found) == ["41"] and found["rows"][0][-1] == "11661" and len(found["search"]["any"]) == 300
    assert len(get(client, case.id, f"nodes/{wide}/profile")["columns"]) == 300
    long = "x" * 200_000
    odd = add_table(case, "odd", ["cell"], [[long], ["line one\nline two\ttabbed"], ["‮right to left"], ["nul\x00inside"], ["ünï©ødé 🚚"], ["</script>"]])
    cells = [line[1] for line in get(client, case.id, f"nodes/{odd}/rows")["rows"]]
    assert cells == [long, "line one\nline two\ttabbed", "‮right to left", "nul\x00inside", "ünï©ødé 🚚", "</script>"]
    assert rids(get(client, case.id, f"nodes/{odd}/rows", q="LINE TWO")) == ["3"]
    assert get(client, case.id, f"nodes/{odd}/similar", col="cell", value="nul\x00inside") == {"rows": 1}
    by_text = sorted(range(6), key=lambda number: cells[number].lower(), reverse=True)
    assert rids(get(client, case.id, f"nodes/{odd}/rows", sort=[{"col": "cell", "dir": "desc"}])) == [str(number + 2) for number in by_text]


def test_a_table_that_cannot_be_built_says_so(case, client):
    orders = add_table(case, "orders", ["k", "v"], [["1", "a"], ["2", "b"]])
    names = add_table(case, "names", ["k", "w"], [["1", "x"]])
    params = {"how": "left", "on": [{"left": "k", "right": "k"}], "match": "exact", "take": None}
    joined = nodes.add_node(case, "join", [orders, names], params)
    assert get(client, case.id, f"nodes/{joined}/rows")["total"] == 2
    add_step(case, orders, "drop_columns", cols=["k"])  # the join has lost the column it matches on
    for path in ("rows", "profile", "checks", "values?col=v", "aggregates?col=v", "similar?col=v"):
        message = refused(client.get(f"/api/cases/{case.id}/nodes/{joined}/{path}"))
        assert message.startswith('The column "k" no longer exists in orders.'), message
    assert get(client, case.id, "checks/summary")["nodes"].keys() == {orders, names}
    assert get(client, case.id, "search", q="a")["hits"] == [{"node": orders, "table": "orders", "col": "v", "value": "a", "rows": 1}]


BAD = [
    ({"sort": "units"}, "The sort order in the address cannot be read."),
    ({"sort": {"col": "a"}}, "The sort order is not in a form Auger understands."),
    ({"sort": ["a"]}, "The sort order is not in a form Auger understands."),
    ({"sort": [{"col": "zz", "dir": "asc"}]}, 'The column "zz" no longer exists in t.'),
    ({"sort": [{"dir": "asc"}]}, "Pick a column."),
    ({"sort": [{"col": "a", "dir": "up"}]}, 'A column is sorted "asc" or "desc", not "up".'),
    ({"filter": "{"}, "The filter in the address cannot be read."),
    ({"filter": [1, 2]}, "That filter is not in a form Auger understands."),
    ({"filter": {"col": "zz", "op": "=", "value": 1}}, 'The column "zz" no longer exists in t.'),
    ({"filter": {"col": "a", "op": "~", "value": 1}}, '"~" is not a comparison Auger knows.'),
    ({"filter": {"col": "n", "op": ">", "value": "big"}}, 'The filter on "n" needs a number, but got "big".'),
    ({"filter": {"col": "n", "op": ">"}}, 'The filter on "n" needs a value to compare with.'),
    ({"filter": {"col": "a", "op": "in", "value": "x"}}, 'The filter on "a" needs a list of values.'),
    ({"filter": {"col": "a", "op": "between", "value": [1]}}, 'The filter on "a" needs a lowest and a highest value.'),
    ({"filter": {"col": "a", "op": "contains", "value": " "}}, 'The filter on "a" needs some text to look for.'),
    ({"filter": {"col": "a", "op": "matches", "value": "(unclosed"}}, 'The pattern "(unclosed" is not valid'),
    ({"filter": {"sql": "n >"}}, 'The condition "n >" does not work: it stops too early'),
    ({"filter": {"sql": "nn > 1"}}, 'The filter does not work: there is no column called "nn".'),
    ({"filter": {"sql": "CAST(a AS INTEGER) > 1"}}, 'The filter does not work: the value "x" cannot be read as a whole number.'),
    ({"filter": {"sql": "(select count(*) from t) > 1"}}, 'reads the table "t"'),
    ({"filter": {"col": "__ord", "op": ">", "value": 1}}, 'The column "__ord" no longer exists in t.'),
    ({"offset": "x"}, "That request cannot be read."),
    ({"limit": "1.5"}, "That request cannot be read."),
]


@pytest.mark.parametrize("query, message", BAD, ids=[str(number) for number in range(len(BAD))])
def test_a_request_that_cannot_be_answered_says_why_in_plain_words(case, client, query, message):
    nid = add_table(case, "t", ["a", "n"], [["x", "1"], ["y", "2"]], {"n": "int"})
    assert message in refused(ask(client, case.id, f"nodes/{nid}/rows", **query))
    as_json = all(isinstance(value, (dict, list)) for value in query.values())
    if as_json:  # the same through the body of a POST
        response = client.post(f"/api/cases/{case.id}/nodes/{nid}/rows", json=query)
        assert message in refused(response)
    assert get(client, case.id, f"nodes/{nid}/rows")["total"] == 2  # and the table still answers


def test_a_count_too_large_for_any_table_is_simply_past_the_end(case, client):
    """An offset beyond 64 bits used to be a 500: the answer could not be written."""
    nid = add_table(case, "t", ["a"], [["x"], ["y"]])
    for offset in (2**53, 2**63, 10**30, 99999999999999999999999999999999):
        for query in ({}, {"sort": [{"col": "a", "dir": "desc"}]}, {"q": "x"}, {"filter": {"col": "a", "op": "not_blank"}}):
            found = get(client, case.id, f"nodes/{nid}/rows", offset=offset, limit=10**40, **query)
            assert found["rows"] == [] and found["total"] == 2 and found["offset"] == 2**53 - 1, (offset, query)
        assert post(client, case.id, f"nodes/{nid}/rows", {"offset": offset, "limit": 10**40})["rows"] == []
    assert len(get(client, case.id, f"nodes/{nid}/values", col="a", limit=10**40)["values"]) == 2
    assert get(client, case.id, "search", q="x", limit=10**40)["hits"][0]["value"] == "x"


def test_wrong_kinds_of_values_in_a_body_are_refused_too(case, client):
    nid = add_table(case, "t", ["a"], [["x"]])
    path = f"/api/cases/{case.id}/nodes/{nid}/rows"
    assert "The offset must be a whole number." in refused(client.post(path, json={"offset": "3"}))
    assert "The limit must be a whole number." in refused(client.post(path, json={"limit": 2.5}))
    assert "The limit must be a whole number." in refused(client.post(path, json={"limit": True}))
    assert "step no longer exists" in refused(client.post(path, json={"at": 5}), 404)
    assert client.post(path, json=[1]).status_code == 400 and client.post(path, content=b"{").status_code == 400
    assert client.post(path, json={"q": 12, "sort": None, "filter": None, "offset": None, "limit": None, "at": None}).json()["matched"] == 1
