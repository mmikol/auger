"""Backend gaps of the Data view (the sheets): a summary holds "Percent where ..." without helper
columns, and a stack can be told which column goes where without rename steps on its inputs.

Every number is checked against the rows themselves, counted in Python."""

from __future__ import annotations

import re

import pytest

from app import catalog, measures, nodes
from app.errors import UserError
from tests.helpers import add_step, add_table, names, status, table

BANNED = ("null", "tuple", "cardinality", "predicate", "avg", "count_distinct", "p90", "regex")
SHIPMENTS = [
    ["S1", "Kestrel", "Late", "10", "true"],
    ["S2", "Kestrel", "Delivered", "5", "false"],
    ["S3", "Kestrel", "Late", "", "true"],
    ["S4", "Summit", "Delivered", "8", "false"],
    ["S5", "Summit", "", "2", ""],
    ["S6", "Osprey", "Late", "7", "true"],
    ["S7", "Kestrel", "Delivered", "1", "false"],
]
LATE = {"col": "status", "op": "=", "value": "Late"}


@pytest.fixture
def shipments(case) -> str:
    return add_table(case, "shipments", ["id", "carrier", "status", "units", "late"], SHIPMENTS, {"units": "int", "late": "bool"})


def plain(error: UserError) -> str:
    text = f"{error.message} {error.hint or ''}"
    assert not any(re.search(rf"\b{word}\b", text.lower()) for word in BANNED), text
    return text


# ---------------------------------------------------------------- 5: Percent where


def test_a_summary_holds_the_share_of_rows_that_meet_a_condition(case, shipments) -> None:
    aggs = [{"kind": "share", "where": LATE}, {"agg": "count"}, {"kind": "share", "where": {"col": "units", "op": ">", "value": 4}, "name": "big"}]
    nid = nodes.add_node(case, "group", [shipments], {"by": [{"col": "carrier"}], "aggs": aggs})
    assert names(case, nid) == ["carrier", 'share where status = "Late"', "count", "big"]
    expected = []
    for carrier in sorted({row[1] for row in SHIPMENTS}):
        rows = [row for row in SHIPMENTS if row[1] == carrier]
        late = sum(row[2] == "Late" for row in rows) / len(rows)
        big = sum(row[3] != "" and int(row[3]) > 4 for row in rows) / len(rows)  # a blank is not more than 4
        expected.append((carrier, pytest.approx(late), len(rows), pytest.approx(big)))
    assert sorted(table(case, nid)) == expected
    assert dict((row[0], row[1]) for row in table(case, nid)) == {"Kestrel": 0.5, "Osprey": 1.0, "Summit": 0.0}
    saved = case.recipe["nodes"][nid]["params"]["aggs"]
    assert saved[0] == {"name": 'share where status = "Late"', "kind": "share", "where": LATE, "format": "percent"}
    assert saved[1] == {"name": "count", "agg": "count"}  # an ordinary number is saved as it always was (names: SPEC 31)
    assert [column["family"] for column in status(case, nid)["columns"]] == ["text", "decimal", "int", "decimal"]
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files) == (
        'Group by carrier: Percent where status = "Late", Count, Percent where units > 4'
    )


def test_a_share_over_the_whole_table_and_of_a_yes_no_column(case, shipments) -> None:
    whole = nodes.add_node(case, "group", [shipments], {"by": [], "aggs": [{"kind": "share", "where": {"col": "late", "op": "=", "value": True}}]})
    assert names(case, whole) == ["share_late"]
    assert table(case, whole) == [(pytest.approx(3 / 7),)]


def test_the_condition_of_a_share_follows_a_rename(case, shipments) -> None:
    nid = nodes.add_node(case, "group", [shipments], {"by": [{"col": "carrier"}], "aggs": [{"kind": "share", "where": LATE, "name": "late share"}]})
    before = table(case, nid)
    add_step(case, shipments, "rename", map={"status": "state"})
    assert case.recipe["nodes"][nid]["params"]["aggs"][0]["where"] == {"col": "state", "op": "=", "value": "Late"}
    assert status(case, nid)["status"] == "ok" and table(case, nid) == before


def test_a_share_needs_a_condition_and_names_a_missing_column(case, shipments) -> None:
    with pytest.raises(UserError) as refused:
        nodes.add_node(case, "group", [shipments], {"by": [], "aggs": [{"kind": "share"}]})
    assert plain(refused.value).startswith("Pick the condition: the % of rows where what?")
    with pytest.raises(UserError) as refused:
        nodes.add_node(case, "group", [shipments], {"by": [], "aggs": [{"kind": "share", "where": {"col": "nope", "op": "=", "value": 1}}]})
    assert 'The column "nope" no longer exists in shipments.' in plain(refused.value)


@pytest.mark.parametrize("part", [{"kind": "ratio"}, {"agg": "mean", "col": "units"}, {"kind": "agg"}, "sum", None])
def test_an_unknown_number_is_refused_in_plain_words(case, shipments, part) -> None:
    with pytest.raises(UserError) as refused:
        nodes.add_node(case, "group", [shipments], {"by": [{"col": "carrier"}], "aggs": [part]})
    assert plain(refused.value).strip() == (
        "Pick what to calculate: a total, an average, a median, the lowest value, the highest value, a count, "
        "a count of different values, the value 9 in 10 rows stay under or a % of rows where a condition holds."
    )
    with pytest.raises(UserError) as refused:
        nodes.add_node(case, "pivot", [shipments], {"rows": [{"col": "carrier"}], "columns": {"col": "status"}, "value": part})
    assert plain(refused.value).strip().endswith("a count of different values or the value 9 in 10 rows stay under.")


def test_the_catalog_lists_the_numbers_and_where_bands_come_from() -> None:
    group = {field["name"]: field for field in catalog.node("group")["fields"]}
    listed = [option["value"] for option in group["aggs"]["numbers"]]
    assert listed[:8] == [*nodes.NUMBERS][:8] and listed == [*measures.AGGS, "share"]  # the newer ones: parity/test_reshape_aggs.py
    assert group["aggs"]["numbers"][-1] == {"value": "share", "label": "Percent where"}
    assert group["by"]["bands"] == "nodes/{nid}/bins"
    pivot = {field["name"]: field for field in catalog.node("pivot")["fields"]}
    assert "share" not in [option["value"] for option in pivot["value"]["numbers"]]
    assert all(field["kind"] in catalog.FIELD_KINDS for entry in (*catalog.STEPS, *catalog.NODES) for field in entry["fields"])


# ---------------------------------------------------------------- 6: a stack told which column goes where


@pytest.fixture
def pair(case) -> tuple[str, str]:
    first = add_table(case, "shipments", ["origin_dc", "units", "week"], [["RNO", "10", "1"], ["MEM", "5", "2"]], {"units": "int"})
    second = add_table(case, "dc_daily", ["day", "dc", "Units", "staff"], [["Mon", "RNO", "3", "40"], ["Tue", "DFW", "4", "41"]], {"Units": "int"})
    return first, second


def test_a_stack_sends_a_column_to_the_output_column_it_is_told(case, pair) -> None:
    first, second = pair
    plain_stack = nodes.add_node(case, "append", list(pair), {"by": "name"})
    assert names(case, plain_stack) == ["origin_dc", "units", "week", "day", "dc", "staff", "source_table"]
    assert case.recipe["nodes"][plain_stack]["params"] == {"by": "name", "mapping": None, "columns": "all", "label": True}
    nid = nodes.add_node(case, "append", list(pair), {"by": "name", "mapping": {"origin_dc": {second: "dc"}, "period": {first: "week", second: "day"}}})
    assert names(case, nid) == ["origin_dc", "units", "period", "staff", "source_table"]
    assert table(case, nid) == [
        ("RNO", 10, "1", None, "shipments"),
        ("MEM", 5, "2", None, "shipments"),
        ("RNO", 3, "Mon", "40", "dc_daily"),
        ("DFW", 4, "Tue", "41", "dc_daily"),
    ]
    assert case.recipe["nodes"][first]["steps"] == [step for step in case.recipe["nodes"][first]["steps"] if step["op"] == "set_types"]
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files) == (
        "Union shipments, dc_daily, column mapping origin_dc, period"
    )


def test_a_stack_by_position_takes_a_mapping_too(case, pair) -> None:
    first, second = pair
    nid = nodes.add_node(case, "append", list(pair), {"by": "position", "mapping": {"staff": {second: "staff"}, "day": {second: "day"}, "origin_dc": {second: "dc"}}})
    assert names(case, nid) == ["origin_dc", "units", "week", "day", "staff", "source_table"]
    # Units is the third column of dc_daily and nothing says where it goes: it lines up with the third column, week
    assert table(case, nid)[2:] == [("RNO", None, "3", "Mon", "40", "dc_daily"), ("DFW", None, "4", "Tue", "41", "dc_daily")]


def test_a_mapping_follows_renames_of_the_input_tables(case, pair) -> None:
    first, second = pair
    nid = nodes.add_node(case, "append", list(pair), {"by": "name", "mapping": {"origin_dc": {second: "dc"}}})
    before = table(case, nid)
    add_step(case, second, "rename", map={"dc": "site"})
    assert case.recipe["nodes"][nid]["params"]["mapping"] == {"origin_dc": {second: "site"}}
    assert names(case, nid) == ["origin_dc", "units", "week", "day", "staff", "source_table"] and table(case, nid) == before
    add_step(case, first, "rename", map={"origin_dc": "origin"})
    assert case.recipe["nodes"][nid]["params"]["mapping"] == {"origin": {second: "site"}}
    assert names(case, nid) == ["origin", "units", "week", "day", "staff", "source_table"] and table(case, nid) == before


def test_a_mapping_that_cannot_work_is_refused_in_plain_words(case, pair) -> None:
    first, second = pair
    other = add_table(case, "lanes", ["lane"], [["a"]])

    def refused(mapping) -> str:
        with pytest.raises(UserError) as error:
            nodes.add_node(case, "append", list(pair), {"by": "name", "mapping": mapping})
        return plain(error.value)

    assert 'The column "nope" no longer exists in dc_daily.' in refused({"origin_dc": {second: "nope"}})
    assert refused({"units": {second: "staff"}}).startswith('dc_daily maps "Units" and "staff" to one column, "units".')
    assert refused({"a": {second: "dc"}, "b": {second: "DC"}}).startswith('Column "DC" of dc_daily maps to two columns.')
    assert refused({"a": {other: "lane"}}).startswith('Column "a" maps a table that is not in the Union.')
    assert refused({"a": {second: "dc"}, "A ": {first: "week"}}).startswith('The stacked table would have two columns called "A".')
    assert refused({"  ": {second: "dc"}}).startswith("Give the column a name.")
    assert refused({"a": "dc"}).startswith("The columns lined up by hand cannot be read.")
    assert len(case.recipe["nodes"]) == 3  # nothing was saved


def test_moved_knows_the_columns_a_stack_lines_up_by_hand() -> None:
    params = {"by": "name", "mapping": {"origin_dc": {"n1": "Origin_DC", "n2": "dc"}, "x": {"n9": "dc"}}}
    moved = catalog.moved(catalog.node("append"), params, [{"origin_dc": "origin"}, {"DC": "site"}], ["n1", "n2"])
    assert moved == {"by": "name", "mapping": {"origin_dc": {"n1": "origin", "n2": "site"}, "x": {"n9": "dc"}}}
