"""GET C/search (SPEC 14): finding a typed value in the label-like columns of every built table,
for the command palette. What must be found is worked out from the practice files with Python's
csv module."""

from __future__ import annotations

import time
from collections import Counter

import pytest

from app import engine, nodes, rows
from tests.helpers import add_step, add_table
from tests.verification.rows_api.test_rows_kit import add_generated, get, keep, read_csv, refused, sample, use

TIDIED = ("carrier", "status")
CARRIERS = {  # carriers.xlsx, sheet "Carriers": the label columns, as the sheet shows them
    "Carrier Code": ["BLE", "IRN", "KES", "SUM"],
    "Carrier Name": ["BlueLine Express", "Ironwood Freight", "Kestrel Logistics", "Summit Parcel"],
    "Contract Type": ["Primary", "Regional", "Spot / overflow", "Primary"],
}


def labels(name: str, limit: int = 3000) -> tuple[int, dict[str, Counter]]:
    """(rows, {column: Counter of its values}) for the text columns of a practice file that hold labels."""
    header, lines = read_csv(f"{name}.csv")
    if name == "dc_daily":
        lines = lines[:-1]  # the TOTAL row is removed by the import
    found = {}
    for position, column in enumerate(header):
        values = [" ".join(line[position].split()) if column in TIDIED else line[position] for line in lines]
        counts = Counter(value for value in values if value.strip())
        numbers = all(value.replace(".", "", 1).replace("-", "", 1).isdigit() for value in counts)
        dates = column.endswith("date")
        if not numbers and not dates and len(counts) <= limit:
            found[column] = counts
    return len(lines), found


def wanted(tables: dict, q: str, starred: str | None = None, limit: int = 8) -> list[dict]:
    """The hits the palette must show: the starred table first, then the values on most rows."""
    needle, ranked = q.strip().casefold(), []
    sized = {
        tables["shipments"]: ("shipments", *labels("shipments")),
        tables["lanes"]: ("lanes", *labels("lanes")),
        tables["dc_daily"]: ("dc_daily", *labels("dc_daily")),
        tables["carriers"]: ("carriers", 4, {column: Counter(values) for column, values in CARRIERS.items()}),
    }
    order = sorted(sized, key=lambda nid: (nid != starred, -sized[nid][1]))
    for place, nid in enumerate(order):
        name, size, columns = sized[nid]
        for position, (column, counts) in enumerate(columns.items()):
            for value, count in counts.items():
                if needle in value.casefold():
                    hit = {"node": nid, "table": name, "col": column, "value": value, "rows": count}
                    ranked.append(((nid != starred, -count, -size, place, position, value.casefold()), hit))
    return [hit for _, hit in sorted(ranked, key=lambda item: item[0])][:limit]


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    return keep(tmp_path_factory, sample)


@pytest.fixture
def shared(kept, monkeypatch, client):
    """(client, case, {table name: node id}) of a practice case that the tests only read."""
    use(kept, monkeypatch)
    return client, kept.case, kept.made


@pytest.fixture
def practice(client):
    """The same of a practice case of its own, for a test that changes things."""
    made = sample()
    case = made.pop("case")
    return client, case, made


def search(practice, q, **query) -> list[dict]:
    client, case, _ = practice
    found = get(client, case.id, "search", q=q, **query)
    assert set(found) == {"hits", "not_searched", "note"}
    return found["hits"]


def test_a_typed_value_is_found_with_its_table_column_and_rows(shared):
    _, _, tables = shared
    hits = search(shared, "kestrel")
    assert hits == wanted(tables, "kestrel")
    assert hits[0] == {"node": tables["shipments"], "table": "shipments", "col": "carrier", "value": "Kestrel Logistics", "rows": 4062}
    assert [hit["value"] for hit in hits] == ["Kestrel Logistics", "KESTREL LOGISTICS", "Kestrel Logisitcs", "Kestrel Logistics"]
    assert hits[-1]["table"] == "carriers" and hits[-1]["col"] == "Carrier Name" and hits[-1]["rows"] == 1


@pytest.mark.parametrize("q", ["RENO", "reno nv", " Reno ", "us", "express", "ground", "o", "lb", "cartons (10", "delivered", "IN TRANSIT", "primary", "/", ","])
def test_the_search_ignores_case_and_looks_inside_values(shared, q):
    _, _, tables = shared
    hits = search(shared, q, limit=50)
    assert hits == wanted(tables, q, limit=50) and hits, q
    client, case, _ = shared
    for hit in hits[:5]:  # a hit leads to exactly its rows in the grid
        model = {"col": hit["col"], "op": "=", "value": hit["value"]}
        assert get(client, case.id, f"nodes/{hit['node']}/rows", filter=model, limit=0)["matched"] == hit["rows"]


def test_columns_that_are_not_labels_are_not_searched(shared):
    assert search(shared, "SH507332") == []  # 24,016 different shipment ids: not a label
    assert search(shared, "ORD-095") == []
    assert search(shared, "2026") == [] and search(shared, "12.5") == []  # dates and numbers are not labels either
    assert search(shared, "no such value") == []
    assert search(shared, "") == [] and search(shared, "   ") == []


def test_the_starred_table_comes_first_then_the_most_rows(practice):
    client, case, tables = practice
    plain = search(practice, "reno")
    assert plain == wanted(tables, "reno") and [hit["table"] for hit in plain] == ["shipments", "dc_daily", "lanes"]
    case.put_doc("ui", {"starred": tables["lanes"]})
    starred = search(practice, "reno")
    assert starred == wanted(tables, "reno", starred=tables["lanes"]) and starred[0]["value"] == "Reno, NV"
    case.put_doc("ui", {"starred": [tables["dc_daily"], "n404"]})
    assert search(practice, "reno") == wanted(tables, "reno", starred=tables["dc_daily"])


def test_the_number_of_hits_is_limited(shared):
    _, _, tables = shared
    every = wanted(tables, "e", limit=10_000)
    assert len(every) > 20
    assert search(shared, "e") == every[:8]
    assert search(shared, "e", limit=3) == every[:3]
    assert search(shared, "e", limit=0) == every[:1] and search(shared, "e", limit=10_000) == every
    client, kept_case, _ = shared
    assert refused(client.get(f"/api/cases/{kept_case.id}/search", params={"q": "e", "limit": "lots"})) == "That request cannot be read. "


def test_at_most_fifty_hits_whatever_is_asked(case):
    nid = add_generated(case, "many labels", ["label"], "'label ' || CAST(i % 120 AS VARCHAR)", 600)
    engine.node_status(case, nid)
    hits = rows.search(case, "LABEL", limit=500)["hits"]
    assert len(hits) == 50 and all(hit["rows"] == 5 for hit in hits)
    assert [hit["value"] for hit in hits] == sorted(f"label {number}" for number in range(120))[:50]  # equal rows: by name
    assert len(rows.search(case, "label")["hits"]) == 8


def test_yes_no_columns_are_found_by_yes_and_no(case, client):
    cells = [[f"p{number}", "true" if number % 4 == 0 else "false", "yes please" if number == 3 else "plain"] for number in range(20)]
    nid = add_table(case, "flags", ["id", "late", "note"], cells, {"late": "bool"})
    engine.node_status(case, nid)
    hits = get(client, case.id, "search", q="yes")["hits"]
    assert hits == [
        {"node": nid, "table": "flags", "col": "late", "value": True, "rows": 5},
        {"node": nid, "table": "flags", "col": "note", "value": "yes please", "rows": 1},
    ]
    assert get(client, case.id, "search", q="NO")["hits"] == [{"node": nid, "table": "flags", "col": "late", "value": False, "rows": 15}]
    assert get(client, case.id, "search", q="true")["hits"] == []


def test_blank_values_and_columns_with_too_many_values_are_left_out(case):
    cells = [["", "x"], ["  ", "x"], [None, "y"], ["real", "y"]]
    small = add_table(case, "small", ["label", "other"], cells)
    select = "'v' || CAST(i % 40 AS VARCHAR), CASE WHEN i < 25000 THEN 'early' ELSE 'late ' || CAST(i AS VARCHAR) END, 'id-' || CAST(i AS VARCHAR)"
    big = add_generated(case, "big", ["few", "late many", "many"], select, 30_000)
    engine.statuses(case)
    assert rows.search(case, "v1", limit=50)["hits"] == [
        {"node": big, "table": "big", "col": "few", "value": f"v{number}", "rows": 750} for number in (1, *range(10, 20))
    ]
    assert rows.search(case, "early")["hits"] == []  # 5,001 different values in all, though the first 20,000 rows show one
    assert rows.search(case, "id-7")["hits"] == [] and rows.search(case, "late")["hits"] == []
    said = rows.search(case, "v1")  # the two columns left out are counted and said, with the setting
    assert said["not_searched"] == 2 and said["note"] == "Not searched: 2 columns over 3,000 values (AUGER_SEARCH_VALUES_MAX)"
    read = case.memo["rows"].labels[engine.ensure(case, big)]
    assert [name for name, _ in read["done"]] == ["few"] and read["todo"] == []
    assert rows.search(case, "real")["hits"] == [{"node": small, "table": "small", "col": "label", "value": "real", "rows": 1}]
    assert rows.search(case, " ")["hits"] == [] and [hit["value"] for hit in rows.search(case, "x")["hits"]] == ["x"]


def test_the_search_answers_within_its_time_and_gets_further_each_call(practice, monkeypatch):
    _, case, tables = practice
    assert rows.search(case, "reno", budget_s=0) == {"hits": [], "not_searched": 0, "note": None}  # no time to read anything: an empty answer, not an error
    read_one = rows._label_values

    def slowly(cur, view, column):
        time.sleep(0.05)
        return read_one(cur, view, column)

    monkeypatch.setattr(rows, "_label_values", slowly)
    seen, complete = [], wanted(tables, "e", limit=50)
    for _ in range(12):
        started = time.monotonic()
        seen.append(rows.search(case, "e", limit=50, budget_s=0.12)["hits"])
        assert time.monotonic() - started < 1.0
        if seen[-1] == complete:
            break
    assert seen[-1] == complete and 2 < len(seen) < 12  # every call read a little more
    assert all(len(earlier) <= len(later) for earlier, later in zip(seen, seen[1:])) and len(seen[0]) < len(complete)
    monkeypatch.setattr(rows, "_label_values", lambda cur, view, column: pytest.fail("everything is remembered"))
    assert rows.search(case, "e", limit=50, budget_s=0)["hits"] == complete


def test_tables_that_are_not_built_are_skipped_and_stay_unbuilt(practice):
    client, case, tables = practice
    params = {"how": "left", "on": [{"left": "carrier", "right": "Carrier Name"}], "match": "exact", "take": None}
    joined = nodes.add_node(case, "join", [tables["shipments"], tables["carriers"]], params)
    assert engine.statuses(case, 0)[joined]["status"] == "pending"
    assert search(practice, "kestrel") == wanted(tables, "kestrel")
    assert engine.statuses(case, 0)[joined]["status"] == "pending"
    engine.node_status(case, joined)
    hits = search(practice, "kestrel", limit=50)
    assert [hit["node"] for hit in hits].count(joined) == 3  # its carrier column; the key of the right side is not repeated


def test_the_search_follows_the_data(practice):
    client, case, tables = practice
    assert [hit["rows"] for hit in search(practice, "logisitcs")] == [77]
    add_step(case, tables["shipments"], "map_values", col="carrier", map={"Kestrel Logisitcs": "Kestrel Logistics"})
    get(client, case.id, "state", wait=1)
    assert search(practice, "logisitcs") == []
    assert search(practice, "kestrel logistics")[0]["rows"] == 4062 + 77
    case.undo()
    get(client, case.id, "state", wait=1)
    assert [hit["rows"] for hit in search(practice, "logisitcs")] == [77]


def test_names_with_quotes_and_keywords_are_searched_like_any_other(case, client):
    header = ["select", 'a "quoted" name', "it's", "naïve café", "rowid"]
    cells = [["from", 'say "hi"', "o'clock", "crème", "r1"], ["where", "plain", "o'clock", "brûlée", "r2"]]
    nid = add_table(case, 'my "table" o\'clock', header, cells)
    engine.node_status(case, nid)
    hits = get(client, case.id, "search", q="O'CLOCK")["hits"]
    assert hits == [{"node": nid, "table": 'my "table" o\'clock', "col": "it's", "value": "o'clock", "rows": 2}]
    assert [hit["col"] for hit in get(client, case.id, "search", q='"hi"')["hits"]] == ['a "quoted" name']
    assert [hit["value"] for hit in get(client, case.id, "search", q="È")["hits"]] == ["crème"]
    assert [hit["col"] for hit in get(client, case.id, "search", q="r")["hits"]] == ["select", "select", "naïve café", "naïve café", "rowid", "rowid"]
