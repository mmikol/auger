"""nodes: every kind of table - its settings, its data and row identities, its default name and
its sentence - and the operations that add, change, delete and duplicate tables (SPEC 3.4)."""

from datetime import date

import pytest

from app import ingest, nodes, steps
from app.errors import NotFound, UserError
from tests.helpers import add_step, add_table, column, rids, status, table

SHIPMENTS = [
    ["S1", "Kestrel", "5", "2026-03-09", "note a"],
    ["S2", "kestrel ", "7", "2026-03-10", "note b"],
    ["S3", "Summit", "1", "2026-03-16", None],
    ["S4", None, "2", "2026-03-17", None],
    ["S5", "", "3", None, None],
    ["S6", "Ghost", None, "2026-04-01", None],
]
CARRIERS = [["Kestrel", "LTL", "k"], ["Summit", "Parcel", "s"], ["Summit", "Air", "s2"], ["Unused", "Rail", "u"], [None, "None", "n"], ["", "Empty", "e"]]


@pytest.fixture
def shipments(case) -> str:
    return add_table(case, "shipments", ["id", "carrier", "units", "ship_date", "note"], SHIPMENTS, types={"units": "int", "ship_date": "date"})


@pytest.fixture
def carriers(case) -> str:
    return add_table(case, "carriers", ["Carrier Name", "mode", "note"], CARRIERS)


def names(case, nid) -> list[str]:
    return [c["name"] for c in status(case, nid)["columns"]]


def say(case, nid) -> str:
    return nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files)


def refused(case, *args, **kwargs) -> UserError:
    before = case.recipe
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, *args, **kwargs)
    assert case.recipe is before
    return caught.value


# ---------------------------------------------------------------- source


def test_source_reads_a_sheet_with_the_given_layout(case):
    sheet = [["Carrier report", None, None], [None, None, None], ["Name", "name", ""], ["a", "1", "x"], ["b", "2", "y"], ["Total", "3", None], ["printed 3/1", None, None]]
    fid = ingest.load_rows(case, "report.xlsx", sheet, sheet_name="Rates")
    nid = nodes.add_node(case, "source", [], {"file_id": fid, "header_row": 3, "first_row": 4, "last_row": 5})
    node = case.recipe["nodes"][nid]
    assert node["name"] == "report" and node["inputs"] == [] and node["steps"] == [] and node["pos"] is None and node["note"] == ""
    assert node["params"] == {"file_id": fid, "sheet": 0, "header_row": 3, "first_row": 4, "last_row": 5, "columns": ["Name", "name_2", "column_3"]}
    assert table(case, nid) == [("a", "1", "x"), ("b", "2", "y")]
    assert rids(case, nid) == ["4", "5"]  # the row numbers in the file
    assert say(case, nid) == "File report.xlsx (header row 3, data rows 4 to 5)"
    assert case.log()[-1]["label"] == "Added table report"


def test_source_defaults_no_header_and_dropped_columns(case):
    fid = ingest.load_rows(case, "plain.csv", [["a", "1", "x"], ["b", "2", "y"], ["c"]])
    plain = nodes.add_node(case, "source", [], {"file_id": fid})  # row 1 holds the names by default
    assert names(case, plain) == ["a", "1", "x"] and table(case, plain) == [("b", "2", "y"), ("c", None, None)]
    assert say(case, plain) == "File plain.csv"
    bare = nodes.add_node(case, "source", [], {"file_id": fid, "header_row": None})
    assert names(case, bare) == ["column_1", "column_2", "column_3"] and len(table(case, bare)) == 3
    assert case.recipe["nodes"][bare]["name"] == "plain_2" and say(case, bare) == "File plain.csv (no header row, data from row 1)"
    picked = nodes.add_node(case, "source", [], {"file_id": fid, "header_row": None, "columns": ["Key", None, "KEY", "extra", "__x"]})
    assert names(case, picked) == ["Key", "KEY_2", "extra", "x"]  # null drops a column; names are made usable
    assert table(case, picked)[0] == ("a", "x", None, None)  # a column the file does not have stays, blank
    first_is_data = nodes.add_node(case, "source", [], {"file_id": fid, "header_row": 1, "first_row": 1})
    assert len(table(case, first_is_data)) == 2  # the header row is never data


def test_source_names_survive_quotes_keywords_and_unicode(case):
    header = ['say "hi"', "it's", "select", "Ünï côdé", "a b", "A B", "from"]
    nid = add_table(case, 'we"ird \'table\'', header, [["1", "2", "3", "4", "5", "6", "7"]])
    assert names(case, nid) == ['say "hi"', "it's", "select", "Ünï côdé", "a b", "A B_2", "from"]
    assert table(case, nid) == [("1", "2", "3", "4", "5", "6", "7")]
    assert case.query('SELECT "select", "from" FROM "we""ird \'table\'"')[1] == [("3", "7")]


@pytest.mark.parametrize(
    "params, words",
    [
        ({"file_id": "f9"}, "not part of this EDA"),
        ({}, "not part of this EDA"),
        ({"file_id": "f1", "sheet": 3}, "has no sheet number 3"),
        ({"file_id": "f1", "sheet": "0"}, "has no sheet number"),
        ({"file_id": "f1", "header_row": 0}, "header row must be a row number"),
        ({"file_id": "f1", "first_row": "2"}, "first row must be a row number"),
        ({"file_id": "f1", "first_row": 5, "last_row": 4}, "last row comes before the first row"),
        ({"file_id": "f1", "columns": [None, None]}, "Keep at least one column"),
        ({"file_id": "f1", "columns": "a,b"}, "must be a list of names"),
    ],
)
def test_source_settings_are_checked(case, params, words):
    ingest.load_rows(case, "x.csv", [["a", "b"], ["1", "2"]])
    assert words in refused(case, "source", [], params).message


def test_a_source_whose_data_is_gone_says_so(case, shipments):
    case.query("DROP TABLE x.raw_f1_0")
    add_step(case, shipments, "sort", by=[{"col": "units"}])  # any change forces a rebuild
    result = status(case, shipments)
    assert result["status"] == "error" and result["rows"] is None
    assert result["error"] == {"message": 'The data of "shipments.csv" is not loaded. Add the file to the EDA again.', "step_id": None}


# ---------------------------------------------------------------- join


def join(case, left, right, **params) -> str:
    params.setdefault("on", [{"left": "carrier", "right": "Carrier Name"}])
    return nodes.add_node(case, "join", [left, right], params)


def test_left_join_keeps_every_left_row(case, shipments, carriers):
    nid = join(case, shipments, carriers)
    assert case.recipe["nodes"][nid]["name"] == "shipments_carriers"
    assert case.recipe["nodes"][nid]["params"] == {"how": "left", "on": [{"left": "carrier", "right": "Carrier Name"}], "match": "exact", "take": None, "one": "all", "prefix": None}
    # the right key is not repeated; the right "note" clashes and is renamed after its table
    assert names(case, nid) == ["id", "carrier", "units", "ship_date", "note", "mode", "note (carriers)"]
    assert table(case, nid, "id", "mode", "note (carriers)") == [
        ("S1", "LTL", "k"), ("S2", None, None), ("S3", "Parcel", "s"), ("S3", "Air", "s2"),
        ("S4", None, None), ("S5", None, None), ("S6", None, None),
    ]  # fmt: skip
    assert rids(case, nid) == ["2-2", "3-", "4-3", "4-4", "5-", "6-", "7-"]  # left row - right row
    assert say(case, nid) == "Left join carriers on carrier = Carrier Name"


def test_blank_keys_never_match_each_other(case, shipments, carriers):
    nid = join(case, shipments, carriers)
    blank_keyed = [row for row in table(case, nid, "id", "mode") if row[0] in ("S4", "S5")]
    assert blank_keyed == [("S4", None), ("S5", None)]  # not matched to the right rows with a blank name


def test_inner_full_and_left_only(case, shipments, carriers):
    nid = join(case, shipments, carriers, how="inner")
    assert column(case, nid, "id") == ["S1", "S3", "S3"] and rids(case, nid) == ["2-2", "4-3", "4-4"]
    assert say(case, nid).startswith("Inner join carriers on ")
    nodes.update_node(case, nid, {"params": {"how": "full", "on": [{"left": "carrier", "right": "Carrier Name"}]}})
    assert names(case, nid) == ["id", "carrier", "units", "ship_date", "note", "Carrier Name", "mode", "note (carriers)"]
    assert table(case, nid, "id", "Carrier Name", "mode")[7:] == [(None, "Unused", "Rail"), (None, None, "None"), (None, "", "Empty")]
    assert rids(case, nid) == ["2-2", "3-", "4-3", "4-4", "5-", "6-", "7-", "-5", "-6", "-7"]  # left order, then right order
    assert say(case, nid).startswith("Full outer join carriers on ")
    nodes.update_node(case, nid, {"params": {"how": "left_only", "on": [{"left": "carrier", "right": "Carrier Name"}]}})
    assert names(case, nid) == ["id", "carrier", "units", "ship_date", "note"]
    assert column(case, nid, "id") == ["S2", "S4", "S5", "S6"] and rids(case, nid) == ["3-", "5-", "6-", "7-"]
    assert say(case, nid).startswith("Left anti join carriers on ")


def test_loose_matching_finds_keys_whatever_their_capitals_and_spaces(case, shipments, carriers):
    nid = join(case, shipments, carriers, match="loose", take=["mode"])
    assert names(case, nid) == ["id", "carrier", "units", "ship_date", "note", "mode"]
    assert table(case, nid, "id", "mode")[:2] == [("S1", "LTL"), ("S2", "LTL")]  # "kestrel " found Kestrel
    assert table(case, nid, "id", "mode")[4:6] == [("S4", None), ("S5", None)]  # blanks still match nothing
    assert say(case, nid).endswith(", normalized keys")


def test_a_column_to_bring_in_named_in_two_spellings_comes_once(case, shipments, carriers):
    nid = join(case, shipments, carriers, take=["mode", "MODE", "Mode", "mode"])
    assert names(case, nid) == ["id", "carrier", "units", "ship_date", "note", "mode"]
    assert case.recipe["nodes"][nid]["params"]["take"] == ["mode", "MODE", "Mode", "mode"]  # stored as it was asked


def test_join_on_several_keys_and_keys_of_different_kinds(case):
    left = add_table(case, "orders", ["region", "sku", "qty"], [["East", "1", "5"], ["East", "2", "6"], ["West", "1", "7"], ["West", "02", "8"]], types={"sku": "int"})
    right = add_table(case, "prices", ["region", "sku", "price"], [["East", "1", "10"], ["West", "1", "20"], ["West", "2", "30"]])
    nid = nodes.add_node(case, "join", [left, right], {"on": [{"left": "region", "right": "region"}, {"left": "sku", "right": "sku"}]})
    assert names(case, nid) == ["region", "sku", "qty", "price"]
    assert column(case, nid, "price") == ["10", None, "20", "30"]  # whole number 2 and text "2" compare as text
    assert say(case, nid) == "Left join prices on region and sku"


def test_a_table_can_be_joined_with_itself(case, shipments):
    nid = nodes.add_node(case, "join", [shipments, shipments], {"how": "inner", "on": [{"left": "id", "right": "id"}], "take": ["units", "id"]})
    assert names(case, nid) == ["id", "carrier", "units", "ship_date", "note", "units (shipments)"]
    assert len(table(case, nid)) == 6 and case.recipe["nodes"][nid]["name"] == "shipments_shipments"


def test_a_join_that_multiplies_rows_keeps_identities_unique(case, shipments, carriers):
    nid = join(case, carriers, shipments, on=[{"left": "mode", "right": "note"}], how="full")
    found = rids(case, nid)
    assert len(found) == len(set(found)) == 12  # nothing matches: 6 left rows, then 6 right rows


@pytest.mark.parametrize(
    "inputs, params, words",
    [
        (["n1"], {"on": [{"left": "carrier", "right": "Carrier Name"}]}, "exactly two tables"),
        (["n1", "n9"], {"on": [{"left": "carrier", "right": "Carrier Name"}]}, "tables that exist"),
        (["n1", "n2"], {"on": []}, "at least one pair"),
        (["n1", "n2"], {"on": [{"left": "carrier"}]}, "at least one pair"),
        (["n1", "n2"], {"on": [{"left": "carrier", "right": "Carrier Name"}], "how": "sideways"}, "not a way to join"),
        (["n1", "n2"], {"on": [{"left": "carrier", "right": "Carrier Name"}], "take": "mode"}, "must be a list"),
        (["n1", "n2"], {"on": [{"left": "nope", "right": "Carrier Name"}]}, 'The column "nope" no longer exists in shipments.'),
        (["n1", "n2"], {"on": [{"left": "carrier", "right": "nope"}]}, 'The column "nope" no longer exists in carriers.'),
        (["n1", "n2"], {"on": [{"left": "carrier", "right": "Carrier Name"}], "take": ["gone"]}, 'The column "gone" no longer exists in carriers.'),
    ],
)
def test_join_settings_are_checked(case, shipments, carriers, inputs, params, words):
    assert words in refused(case, "join", inputs, params).message


# ---------------------------------------------------------------- append


def test_append_by_name_stacks_tables_and_says_where_rows_came_from(case, shipments, carriers):
    extra = add_table(case, "more", ["ID", "units", "source_table", "new"], [["S7", "x", "kept", "n"]])
    nid = nodes.add_node(case, "append", [shipments, extra, carriers], {})
    assert case.recipe["nodes"][nid]["name"] == "shipments_all" and case.recipe["nodes"][nid]["params"] == {"by": "name", "mapping": None, "columns": "all", "label": True}
    assert names(case, nid) == ["id", "carrier", "units", "ship_date", "note", "source_table", "new", "Carrier Name", "mode", "source_table_2"]
    rows = table(case, nid, "id", "units", "note", "source_table", "mode", "source_table_2")
    assert rows[0] == ("S1", "5", "note a", None, None, "shipments")  # units is text now: the tables disagreed
    assert rows[6] == ("S7", "x", None, "kept", None, "more") and rows[7] == (None, None, "k", None, "LTL", "carriers")
    assert rids(case, nid)[:2] == ["0:2", "0:3"] and rids(case, nid)[6:8] == ["1:2", "2:2"]  # input number : row
    assert say(case, nid) == "Union shipments, more, carriers"


def test_append_by_position_and_shared_types(case):
    a = add_table(case, "jan", ["k", "n", "d"], [["a", "1", "2026-01-05"]], types={"n": "int", "d": "date"})
    b = add_table(case, "feb", ["key", "amount", "day", "extra"], [["b", "2.5", "2026-02-05 10:00:00", "x"]], types={"amount": "decimal", "day": "datetime"})
    nid = nodes.add_node(case, "append", [a, b], {"by": "position"})
    assert names(case, nid) == ["k", "n", "d", "extra", "source_table"]
    assert [c["family"] for c in status(case, nid)["columns"]] == ["text", "decimal", "datetime", "text", "text"]
    assert table(case, nid, "k", "n", "extra", "source_table") == [("a", 1.0, None, "jan"), ("b", 2.5, "x", "feb")]
    assert say(case, nid) == "Union jan, feb, by position"
    assert "at least two tables" in refused(case, "append", [a], {}).message
    assert '"name" or by "position"' in refused(case, "append", [a, b], {"by": "magic"}).message


# ---------------------------------------------------------------- group


def test_group_summarizes_by_dimensions(case, shipments):
    params = {
        "by": [{"col": "carrier"}, {"col": "ship_date", "grain": "week"}],
        "aggs": [{"agg": "sum", "col": "units"}, {"agg": "count"}, {"name": "biggest", "agg": "max", "col": "units", "where": {"col": "units", "op": ">", "value": 1}}],
    }
    nid = nodes.add_node(case, "group", [shipments], params)
    assert case.recipe["nodes"][nid]["name"] == "shipments_by_carrier"
    assert [agg["name"] for agg in case.recipe["nodes"][nid]["params"]["aggs"]] == ["sum_units", "count", "biggest"]  # SPEC 31
    assert names(case, nid) == ["carrier", "ship_date_week", "sum_units", "count", "biggest"]
    assert table(case, nid) == [
        ("Ghost", date(2026, 3, 30), 0, 1, None),
        ("Kestrel", date(2026, 3, 9), 5, 1, 5),
        ("Summit", date(2026, 3, 16), 1, 1, None),
        ("kestrel ", date(2026, 3, 9), 7, 1, 7),
        (None, date(2026, 3, 16), 2, 1, 2),  # the blank carriers (NULL and "") are one group per week
        (None, None, 3, 1, 3),
    ]
    found = rids(case, nid)
    assert len(set(found)) == 6 and all(len(rid) == 32 for rid in found)  # a hash of the key values
    assert say(case, nid) == "Group by carrier, week of ship_date: Sum units, Count, Max units where units > 1"


def test_group_identity_follows_the_key_not_the_position(case, shipments):
    nid = nodes.add_node(case, "group", [shipments], {"by": ["carrier"], "aggs": [{"agg": "count"}]})
    before = dict(zip(column(case, nid, "carrier"), rids(case, nid)))
    add_step(case, shipments, "filter", where={"col": "carrier", "op": "!=", "value": "Ghost"})
    after = dict(zip(column(case, nid, "carrier"), rids(case, nid)))
    assert "Ghost" not in after and all(before[key] == rid for key, rid in after.items())


def test_group_without_dimensions_gives_one_row_and_ranges_sort_in_order(case, shipments):
    total = nodes.add_node(case, "group", [shipments], {"aggs": [{"agg": "sum", "col": "units"}, {"agg": "count_distinct", "col": "carrier"}]})
    assert table(case, total) == [(18, 4)] and case.recipe["nodes"][total]["name"] == "shipments_total"  # blanks are not values
    assert say(case, total) == "Aggregate shipments: Sum units, Count distinct carrier"
    ranges = nodes.add_node(case, "group", [shipments], {"by": [{"col": "units", "bins": [2, 10, 5]}], "aggs": [{"agg": "count"}]})
    assert table(case, ranges) == [("< 2", 1), ("2 to 5", 2), ("5 to 10", 2), (None, 1)]
    assert case.recipe["nodes"][ranges]["name"] == "shipments_by_units_range" and names(case, ranges) == ["units_range", "count"]


@pytest.mark.parametrize(
    "params, words",
    [
        ({"by": ["carrier"], "aggs": []}, "at least one thing to calculate"),
        ({"by": ["carrier"]}, "at least one thing to calculate"),
        ({"by": ["carrier", "Carrier"], "aggs": [{"agg": "count"}]}, "in the list of groups twice"),
        ({"by": ["carrier"], "aggs": [{"agg": "count", "name": "CARRIER"}]}, 'would be called "CARRIER"'),
        ({"by": ["carrier"], "aggs": [{"agg": "sum"}]}, "Pick a column to calculate with"),
        ({"by": ["carrier"], "aggs": [{"agg": "wild", "col": "units"}]}, "Pick what to calculate"),
        ({"by": [{"col": "carrier", "grain": "week"}], "aggs": [{"agg": "count"}]}, '"carrier" is not a date'),
        ({"by": ["nope"], "aggs": [{"agg": "count"}]}, 'The column "nope" no longer exists in shipments.'),
        ({"by": ["carrier"], "aggs": [{"agg": "sum", "col": "note"}]}, '"note" is not a number'),
        ({"by": ["carrier"], "aggs": [{"agg": "count", "name": "__n"}]}, 'cannot start with "__"'),
    ],
)
def test_group_settings_are_checked(case, shipments, params, words):
    assert words in refused(case, "group", [shipments], params).message


# ---------------------------------------------------------------- pivot and unpivot


def test_pivot_turns_values_into_columns(case, shipments):
    params = {"rows": [{"col": "ship_date", "grain": "month"}], "columns": {"col": "carrier"}, "value": {"agg": "sum", "col": "units"}}
    nid = nodes.add_node(case, "pivot", [shipments], params)
    assert case.recipe["nodes"][nid]["name"] == "shipments_pivot"
    assert names(case, nid) == ["ship_date_month", "Ghost", "Kestrel", "Summit", "kestrel_2", "(blank)"]  # names differ beyond case
    assert table(case, nid) == [(date(2026, 3, 1), 0, 5, 1, 7, 2), (date(2026, 4, 1), 0, 0, 0, 0, 0), (None, 0, 0, 0, 0, 3)]
    assert say(case, nid) == "Pivot Sum units: rows month of ship_date, columns carrier"
    by_week = {"rows": [], "columns": {"col": "ship_date", "grain": "week"}, "value": {"agg": "count"}}
    flat = nodes.add_node(case, "pivot", [shipments], by_week)
    assert names(case, flat) == ["Mar 9, 2026", "Mar 16, 2026", "Mar 30, 2026", "(blank)"] and table(case, flat) == [(2, 2, 1, 1)]
    assert say(case, flat) == "Pivot Count: columns week of ship_date"


def test_pivot_refuses_too_many_columns(case):
    wide = add_table(case, "wide", ["k", "v"], [[f"k{i}", "1"] for i in range(61)])
    error = refused(case, "pivot", [wide], {"rows": [], "columns": "k", "value": {"agg": "count"}})
    assert error.message == '"k" has more than 60 different values (AUGER_PIVOT_VALUES), too many columns.'
    assert error.hint == "Filter first, or pick another column."
    add_step(case, wide, "delete_rows", rids=["2"])
    assert len(names(case, nodes.add_node(case, "pivot", [wide], {"rows": [], "columns": "k", "value": {"agg": "count"}}))) == 60
    assert "Pick the column whose values" in refused(case, "pivot", [wide], {"rows": ["k"], "value": {"agg": "count"}}).message
    empty = add_table(case, "empty", ["k", "v"], [])
    assert "nothing to pivot" in refused(case, "pivot", [empty], {"columns": "k", "value": {"agg": "count"}}).message


def test_unpivot_stacks_columns_into_rows(case):
    wide = add_table(case, "sales", ["sku", "jan", "feb", "mar"], [["A", "1", "2", "x"], ["B", "4", None, "6"]], types={"jan": "int", "feb": "int"})
    nid = nodes.add_node(case, "unpivot", [wide], {"columns": ["jan", "FEB", "jan"], "names_to": "month", "values_to": "amount"})
    assert case.recipe["nodes"][nid]["name"] == "sales_long"
    assert names(case, nid) == ["sku", "mar", "month", "amount"]
    assert table(case, nid, "sku", "month", "amount") == [("A", "jan", 1), ("A", "feb", 2), ("B", "jan", 4), ("B", "feb", None)]
    assert rids(case, nid) == ["2:jan", "2:feb", "3:jan", "3:feb"]  # row : column
    assert say(case, nid) == "Unpivot jan, FEB to month, amount"
    mixed = nodes.add_node(case, "unpivot", [wide], {"columns": ["jan", "mar"]})  # kinds disagree: the values become text
    assert names(case, mixed) == ["sku", "feb", "name", "value"] and column(case, mixed, "value") == ["1", "x", "4", "6"]
    assert 'already has a column called "SKU"' in refused(case, "unpivot", [wide], {"columns": ["jan"], "names_to": "SKU"}).message
    assert "different names" in refused(case, "unpivot", [wide], {"columns": ["jan"], "names_to": "v", "values_to": "V"}).message
    assert "Pick the columns to stack" in refused(case, "unpivot", [wide], {"columns": []}).message
    assert "no longer exists in sales" in refused(case, "unpivot", [wide], {"columns": ["apr"]}).message


# ---------------------------------------------------------------- sql


def test_sql_table_reads_other_tables_by_name(case, shipments, carriers):
    query = 'select c.mode, count(*) as n, sum(s.units) as units from Shipments s join "carriers" c on s.carrier = c."Carrier Name" group by all order by n desc, mode;'
    nid = nodes.add_node(case, "sql", [], {"sql": query})
    node = case.recipe["nodes"][nid]
    assert node["name"] == "sql_1" and node["inputs"] == [shipments, carriers] and node["params"] == {"sql": query[:-1]}
    # a query compares the way SQL does: the empty carrier finds the empty carrier name
    assert table(case, nid) == [("Air", 1, 1), ("Empty", 1, 3), ("LTL", 1, 5), ("Parcel", 1, 1)]
    assert rids(case, nid) == ["1", "2", "3", "4"]  # the row number in the query's own order
    assert say(case, nid) == "SQL over shipments, carriers"
    second = nodes.add_node(case, "sql", ["n1"], {"sql": "with q as (select 1 as a, 2 as a, 3 as __rid) select * from q -- note"})
    assert case.recipe["nodes"][second]["name"] == "sql_2" and case.recipe["nodes"][second]["inputs"] == []
    assert names(case, second) == ["a", "a_1", "rid"] and table(case, second) == [(1, 2, 3)] and say(case, second) == "SQL"


@pytest.mark.parametrize(
    "query, words",
    [
        ("select * from nowhere", 'The SQL does not work: there is no table called "nowhere".'),
        ("select nope from shipments", 'The SQL does not work: there is no column called "nope".'),
        ("select * from shipments where", "The SQL does not work: it stops too early"),
        ("select * from main.shipments", "The SQL names a table as main.shipments."),
        ('select * from "x"."raw_f1_0" r', "The SQL names a table as x.raw_f1_0."),
        ("select * from shipments s join x.meta m on true", "The SQL names a table as x.meta."),
        ("drop table shipments", "must be one SELECT statement"),
        ("select 1; select 2", "must be one SELECT statement"),
        ("", "The SQL is empty"),
        (None, "The SQL is empty"),
    ],
)
def test_a_query_that_does_not_run_is_refused(case, shipments, query, words):
    assert words in refused(case, "sql", [], {"sql": query}).message


def test_a_query_sees_the_tables_it_names_and_its_own_with_names(case, shipments):
    dotted = add_table(case, "2026.Q1 plan", ["id", "target"], [["S1", "9"]])
    nid = nodes.add_node(case, "sql", [], {"sql": 'select s.id, p.target from shipments s join "2026.Q1 plan" p using (id)'})
    assert case.recipe["nodes"][nid]["inputs"] == [shipments, dotted] and table(case, nid) == [("S1", "9")]
    twice = nodes.add_node(case, "sql", [], {"sql": "select count(*) as pairs from shipments a, SHIPMENTS b where a.carrier = b.carrier"})
    assert case.recipe["nodes"][twice]["inputs"] == [shipments] and table(case, twice) == [(5,)]  # every row with a carrier finds itself
    own = nodes.add_node(case, "sql", [], {"sql": "with shipments as (select 1 as one) select * from shipments"})
    assert case.recipe["nodes"][own]["inputs"] == [] and table(case, own) == [(1,)]  # its own WITH name wins
    hidden = nodes.add_node(case, "sql", [], {"sql": "select * from shipments"})
    assert names(case, hidden) == ["id", "carrier", "units", "ship_date", "note"]  # never the hidden columns of its input


def test_queries_follow_renames_and_cannot_read_themselves(case, shipments, carriers):
    nid = nodes.add_node(case, "sql", [], {"sql": "select id from shipments"})
    nodes.update_node(case, shipments, {"name": "deliveries"})
    assert case.recipe["nodes"][nid]["inputs"] == []  # the name it reads is gone
    broken = status(case, nid)
    assert broken["status"] == "error" and 'no table called "shipments"' in broken["error"]["message"]
    nodes.update_node(case, carriers, {"name": "Shipments"})  # another table takes the name: the query reads that one now
    assert case.recipe["nodes"][nid]["inputs"] == [carriers] and status(case, nid)["status"] == "error"  # it has no id column
    nodes.update_node(case, nid, {"params": {"sql": "select mode from shipments"}})
    assert column(case, nid, "mode")[0] == "LTL"
    with pytest.raises(UserError) as caught:
        nodes.update_node(case, nid, {"params": {"sql": "select * from sql_1"}})
    assert '"sql_1" would be built from itself' in caught.value.message
    with pytest.raises(UserError):
        nodes.update_node(case, carriers, {"inputs": [nid]})  # a source has no inputs


# ---------------------------------------------------------------- operations on the recipe


def test_names_default_sensibly_and_are_made_unique(case, shipments, carriers):
    again = add_table(case, "Shipments", ["a"], [["1"]])
    assert case.recipe["nodes"][again]["name"] == "Shipments_2"
    first = join(case, shipments, carriers)
    second = join(case, shipments, carriers)
    assert case.recipe["nodes"][second]["name"] == "shipments_carriers_2" and first != second
    named = nodes.add_node(case, "group", [shipments], {"aggs": [{"agg": "count"}]}, name="  by  nothing ")
    assert case.recipe["nodes"][named]["name"] == "by nothing"
    long = add_table(case, "x" * 60, ["a"], [["1"]])
    longer = nodes.add_node(case, "unpivot", [long], {"columns": ["a"]})
    assert case.recipe["nodes"][longer]["name"] == "x" * 56  # cut so that the name stays unique and within 60
    copied = nodes.duplicate_node(case, longer)
    assert case.recipe["nodes"][copied]["name"] == "x" * 56 + "_cop"
    for bad in ("x" * 61, "__hidden"):
        with pytest.raises(UserError):
            nodes.add_node(case, "append", [shipments, carriers], {}, name=bad)
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "matrix", [], {})
    assert '"matrix" is not a kind of table' in caught.value.message
    with pytest.raises(UserError):
        nodes.add_node(case, "group", [shipments], "aggs")


def test_update_node_changes_name_settings_layout_and_note(case, shipments, carriers):
    nid = join(case, shipments, carriers)
    nodes.update_node(case, nid, {"name": "matched", "pos": {"x": 1, "y": 2.5}})
    assert case.recipe["nodes"][nid]["name"] == "matched" and case.recipe["nodes"][nid]["pos"] == {"x": 1, "y": 2.5}
    assert case.log()[-1]["label"] == "Renamed table shipments_carriers to matched"
    nodes.update_node(case, nid, {"inputs": [carriers, shipments], "params": {"how": "inner", "on": [{"left": "Carrier Name", "right": "carrier"}]}})
    assert names(case, nid)[:3] == ["Carrier Name", "mode", "note"] and case.log()[-1]["label"] == "Changed table matched"
    entries = len(case.log())
    nodes.update_node(case, nid, {"pos": None, "note": "check the Summit rows"})
    assert case.recipe["nodes"][nid]["pos"] is None and case.recipe["nodes"][nid]["note"] == "check the Summit rows"
    assert len(case.log()) == entries and case.history_info()["undo_label"] == "Changed table matched"  # not an undo step
    before = case.recipe
    for bad, words in [
        ({"name": "carriers"}, 'already a table called "carriers"'),
        ({"name": "  "}, "Give the table a name"),
        ({"pos": {"x": 1}}, "needs an x and a y"),
        ({"note": 5}, "A note is text"),
        ({"kind": "append"}, "can change its name"),
        ({"params": {"on": [{"left": "nope", "right": "carrier"}]}}, "no longer exists"),
        ({"inputs": [nid, shipments]}, "would be built from itself"),
    ]:
        with pytest.raises(UserError) as caught:
            nodes.update_node(case, nid, bad)
        assert words in caught.value.message and case.recipe is before
    with pytest.raises(NotFound):
        nodes.update_node(case, "n99", {"name": "x"})


def test_delete_needs_cascade_when_other_tables_depend_on_it(case, shipments, carriers):
    joined = join(case, shipments, carriers)
    summary = nodes.add_node(case, "group", [joined], {"by": ["mode"], "aggs": [{"agg": "count"}]})
    query = nodes.add_node(case, "sql", [], {"sql": "select * from shipments_carriers_by_mode"})
    assert nodes.dependents(case.recipe, shipments) == [joined, summary, query] and nodes.dependents(case.recipe, query) == []
    before = case.recipe
    with pytest.raises(UserError) as caught:
        nodes.delete_node(case, shipments)
    error = caught.value
    assert (error.status, error.code, error.extra) == (409, "has_dependents", {"dependents": [joined, summary, query]})
    assert error.message == '"shipments" is used to build shipments_carriers, shipments_carriers_by_mode, sql_1.'
    assert case.recipe is before
    assert nodes.delete_node(case, query) == [query] and case.log()[-1]["label"] == "Deleted table sql_1"
    assert nodes.delete_node(case, shipments, cascade=True) == [shipments, joined, summary]
    assert list(case.recipe["nodes"]) == [carriers] and case.log()[-1]["label"] == "Deleted table shipments and 2 tables built from it"
    assert case.undo() == "Deleted table shipments and 2 tables built from it" and len(case.recipe["nodes"]) == 4
    with pytest.raises(NotFound):
        nodes.delete_node(case, "n99")


def test_duplicate_copies_a_table_with_its_steps(case, shipments):
    add_step(case, shipments, "filter", where={"col": "units", "op": ">", "value": 2})
    nodes.update_node(case, shipments, {"pos": {"x": 100, "y": 50}, "note": "original"})
    copy = nodes.duplicate_node(case, shipments)
    original, clone = case.recipe["nodes"][shipments], case.recipe["nodes"][copy]
    assert clone["name"] == "shipments_copy" and clone["pos"] == {"x": 140, "y": 90} and clone["note"] == "original"
    assert [(s["op"], s["params"]) for s in clone["steps"]] == [(s["op"], s["params"]) for s in original["steps"]]
    assert not {s["id"] for s in clone["steps"]} & {s["id"] for s in original["steps"]}  # steps get ids of their own
    assert table(case, copy) == table(case, shipments) and status(case, copy)["hash"] == status(case, shipments)["hash"]
    steps.delete_step(case, copy, clone["steps"][-1]["id"])
    assert len(table(case, copy)) == 6 and len(table(case, shipments)) == 3
    second = nodes.duplicate_node(case, shipments)
    assert case.recipe["nodes"][second]["name"] == "shipments_copy_2"


def test_a_query_waiting_for_a_name_finds_the_copy_that_takes_it(case, shipments):
    spare = add_table(case, "shipments_copy", ["id"], [["X1"]])
    query = nodes.add_node(case, "sql", [], {"sql": "select id from shipments_copy"})
    nodes.update_node(case, spare, {"name": "spare"})
    assert case.recipe["nodes"][query]["inputs"] == [] and status(case, query)["status"] == "error"
    copy = nodes.duplicate_node(case, shipments)
    assert case.recipe["nodes"][copy]["name"] == "shipments_copy" and case.recipe["nodes"][query]["inputs"] == [copy]
    assert column(case, query, "id") == ["S1", "S2", "S3", "S4", "S5", "S6"]
