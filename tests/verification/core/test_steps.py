"""steps: every op - what it does to the data, what it says, what it refuses - and the operations
that add, change, remove and reorder steps in the recipe (SPEC 3.5)."""

from datetime import date, datetime

import pytest

from app import steps
from app.errors import NotFound, UserError
from tests.helpers import add_step, add_table, column, rids, status, table

HEADER = ["id", "carrier", "units", "weight", "uom", "ship_date", "late", "note"]
ROWS = [
    ["a", "Kestrel Logistics", "5", "10", "lb", "2026-03-09", "yes", "  two   spaces "],
    ["b", "KESTREL LOGISTICS", "12", "2.5", "kg", "2026-03-10", "no", None],
    ["c", "Summit Parcel", "0", "4", "kg", "2026-03-15", "no", 'it\'s "quoted"'],
    ["d", None, None, None, None, None, None, ""],
    ["e", "Summit Parcel", "-3", "100", "lb", "2026-04-01", "yes", "back\\slash"],
]
TYPES = {"units": "int", "weight": "decimal", "ship_date": "date", "late": "bool"}


@pytest.fixture
def nid(case) -> str:
    """The table above, typed. Row identities are the file's row numbers: "2".."6"."""
    return add_table(case, "shipments", HEADER, ROWS, types=TYPES)


def step_of(case, nid, sid) -> dict:
    return steps.get_step(case.recipe["nodes"][nid], sid)


def said(case, nid) -> str:
    """The sentence of the node's last step."""
    return steps.describe(case.recipe["nodes"][nid]["steps"][-1])


def refused(case, nid, op, **params) -> str:
    """The message with which adding this step is refused; the recipe must not change."""
    before = case.recipe
    with pytest.raises(UserError) as caught:
        add_step(case, nid, op, **params)
    assert case.recipe is before
    return caught.value.message


# ---------------------------------------------------------------- set_types


def test_set_types_converts_and_blanks_what_does_not_convert(case):
    cells = ["1,234", "$12", "(5)", " 7 ", "abc", "", None, "45%", "1e3", "12.7"]
    header = ["plain_int", "clean_int", "plain_dec", "clean_dec", "pct", "as_text"]
    nid = add_table(case, "t", header, [[cell] * 6 for cell in cells])
    add_step(
        case, nid, "set_types",
        columns={
            "plain_int": "int",
            "clean_int": {"to": "int", "clean": True},
            "plain_dec": {"to": "decimal"},
            "clean_dec": {"to": "decimal", "clean": True},
            "pct": {"to": "decimal", "clean": True, "percent": True},
            "as_text": "text",
        },
    )  # fmt: skip
    # typeparse decides by the way a value is written: "1e3" is no number, "12.7" no whole number
    assert column(case, nid, "plain_int") == [None, None, None, 7, None, None, None, None, None, None]
    assert column(case, nid, "clean_int") == [1234, 12, -5, 7, None, None, None, None, None, None]
    assert column(case, nid, "plain_dec") == [None, None, None, 7.0, None, None, None, None, None, 12.7]
    assert column(case, nid, "clean_dec") == [1234.0, 12.0, -5.0, 7.0, None, None, None, None, None, 12.7]
    assert column(case, nid, "pct") == [1234.0, 12.0, -5.0, 7.0, None, None, None, 0.45, None, 12.7]
    assert column(case, nid, "as_text") == cells
    families = {c["name"]: c["family"] for c in status(case, nid)["columns"]}
    assert families == {"plain_int": "int", "clean_int": "int", "plain_dec": "decimal", "clean_dec": "decimal", "pct": "decimal", "as_text": "text"}


def test_set_types_never_leaves_infinity_or_not_a_number(case):
    nid = add_table(case, "t", ["v"], [["nan"], ["inf"], ["-Infinity"], ["1e999"], ["2.5"]], types={"v": "decimal"})
    assert column(case, nid, "v") == [None, None, None, None, 2.5]


def test_set_types_reads_dates_in_the_given_formats_and_checks_the_year(case):
    cells = ["3/15/2026", "3/15/26", "2026-03-15", "15-Mar-2026", "2026-03-15 14:30:00", "31/12/2026", "soon", None, "3/15/1026"]
    nid = add_table(case, "t", ["d", "ts", "iso_only", "usual"], [[cell] * 4 for cell in cells])
    formats = ["%m/%d/%Y", "%m/%d/%y", "%d-%b-%Y"]
    kinds = {"d": {"to": "date", "formats": formats}, "ts": {"to": "datetime", "formats": [*formats, "%Y-%m-%d %H:%M:%S"]}, "iso_only": {"to": "date", "formats": ["%Y-%m-%d"]}, "usual": "date"}
    add_step(case, nid, "set_types", columns=kinds)
    day, none = date(2026, 3, 15), None
    # only the formats named are tried; "3/15/26" must not become the year 26; year 1026 is a typing mistake
    assert column(case, nid, "d") == [day, day, none, day, none, none, none, none, none]
    assert column(case, nid, "ts") == [datetime(2026, 3, 15)] * 2 + [none, datetime(2026, 3, 15), datetime(2026, 3, 15, 14, 30)] + [none] * 4
    assert column(case, nid, "iso_only") == [none, none, day, none, none, none, none, none, none]
    assert column(case, nid, "usual") == [day, day, day, day, day, none, none, none, none]  # no formats named: the usual ones


def test_set_types_yes_no_and_named_blanks(case):
    cells = ["Yes", "no", "TRUE", "f", "1", "0", "maybe", " y ", "N/A", "-", None]
    nid = add_table(case, "t", ["flag", "label", "n"], [[cell, cell, "-999" if cell == "-" else "5"] for cell in cells])
    add_step(case, nid, "set_types", columns={"flag": "bool", "label": {"to": "text", "blanks": ["n/a", " - "]}, "n": {"to": "int", "blanks": ["-999"]}})
    assert column(case, nid, "flag") == [True, False, True, False, True, False, None, True, None, None, None]
    assert column(case, nid, "label") == ["Yes", "no", "TRUE", "f", "1", "0", "maybe", " y ", None, None, None]
    assert column(case, nid, "n") == [5, 5, 5, 5, 5, 5, 5, 5, 5, None, 5]


def test_set_types_between_typed_columns(case, nid):
    add_step(case, nid, "set_types", columns={"units": "decimal", "weight": "int", "ship_date": "datetime", "late": "int", "id": "int"})
    assert table(case, nid, "units", "weight", "ship_date", "late", "id")[0] == (5.0, 10, datetime(2026, 3, 9), 1, None)
    add_step(case, nid, "set_types", columns={"units": "text", "ship_date": "date", "late": "bool"})
    assert table(case, nid, "units", "ship_date", "late")[0] == ("5.0", date(2026, 3, 9), True)


def test_set_types_skips_columns_that_are_gone_and_says_what_it_did(case, nid):
    add_step(case, nid, "set_types", columns={"gone": "int", "units": "text"})
    assert status(case, nid)["status"] == "ok" and column(case, nid, "units")[0] == "5"
    assert said(case, nid) == "Cast type: gone to integer, units to text"
    many = {name: "text" for name in ("a", "b", "c")} | {"d": "date", "e": {"to": "int"}}
    assert steps.describe({"op": "set_types", "params": {"columns": many}}) == "Cast type: 5 columns (3 text, 1 date, 1 integer)"
    assert "must be one of" in refused(case, nid, "set_types", columns={"units": "currency"})
    assert "Pick the columns" in refused(case, nid, "set_types", columns=["units"])


# ---------------------------------------------------------------- columns


def test_rename(case, nid):
    add_step(case, nid, "rename", map={"carrier": 'Carrier "Name"', "uom": "it's a unit"})
    assert [c["name"] for c in status(case, nid)["columns"]][1:5] == ['Carrier "Name"', "units", "weight", "it's a unit"]
    assert said(case, nid) == 'Rename 2 columns (carrier to Carrier "Name", uom to it\'s a unit)'
    add_step(case, nid, "rename", map={"units": "weight", "weight": "units"})  # a swap is fine
    assert table(case, nid, "weight", "units")[0] == (5, 10.0)
    add_step(case, nid, "rename", map={"ID": "Id"})  # found ignoring case; a change of case only is fine
    assert status(case, nid)["columns"][0]["name"] == "Id" and said(case, nid) == "Rename ID to Id"
    assert 'two columns called "note"' in refused(case, nid, "rename", map={"late": "NOTE"})
    assert 'The column "nope" no longer exists in shipments.' == refused(case, nid, "rename", map={"nope": "x"})
    assert 'cannot start with "__"' in refused(case, nid, "rename", map={"late": "__rid"})
    assert "Give the column a name" in refused(case, nid, "rename", map={"late": "  "})
    assert "Pick a column" in refused(case, nid, "rename", map={})


def test_drop_keep_and_reorder_columns(case, nid):
    add_step(case, nid, "drop_columns", cols=["note", "UOM"])
    assert [c["name"] for c in status(case, nid)["columns"]] == ["id", "carrier", "units", "weight", "ship_date", "late"]
    assert said(case, nid) == "Drop 2 columns (note, UOM)"
    add_step(case, nid, "keep_columns", cols=["late", "id", "units"])  # kept columns stay in table order
    assert [c["name"] for c in status(case, nid)["columns"]] == ["id", "units", "late"]
    assert said(case, nid) == "Select 3 columns (late, id, units)"
    add_step(case, nid, "reorder_columns", order=["late"])
    assert table(case, nid)[0] == (True, "a", 5) and said(case, nid) == "Reorder columns: late first"
    assert rids(case, nid) == ["2", "3", "4", "5", "6"]
    assert "at least one column" in refused(case, nid, "drop_columns", cols=["id", "units", "late"])
    assert "no longer exists" in refused(case, nid, "keep_columns", cols=["carrier"])
    assert "Pick at least one column" in refused(case, nid, "reorder_columns", order=[])
    assert steps.describe({"op": "drop_columns", "params": {"cols": ["note"]}}) == "Drop column note"


def test_split(case, nid):
    add_step(case, nid, "split", col="carrier", by=" ", into=["first", "rest"])
    assert [c["name"] for c in status(case, nid)["columns"]][:4] == ["id", "carrier", "first", "rest"]
    assert table(case, nid, "first", "rest") == [("Kestrel", "Logistics"), ("KESTREL", "LOGISTICS"), ("Summit", "Parcel"), (None, None), ("Summit", "Parcel")]
    assert said(case, nid) == 'Split carrier by " " into first, rest'
    add_step(case, nid, "split", col="ship_date", by="-", into=["y", "m", "d", "extra"])  # other kinds split as text
    assert table(case, nid, "y", "m", "d", "extra")[0] == ("2026", "03", "09", None)
    add_step(case, nid, "split", col="note", by=" ", into=["note", "tail"])  # the last column takes what is left
    assert table(case, nid, "note", "tail")[2] == ("it's", '"quoted"')
    assert said(case, nid) == 'Split note by " " into note, tail'
    assert steps.describe({"op": "split", "params": {"col": "x", "by": ", ", "into": ["a"]}}) == 'Split x by ", " into a'
    assert "Type the text to split at" in refused(case, nid, "split", col="carrier", by="", into=["a"])
    assert 'two columns called "first"' in refused(case, nid, "split", col="carrier", by=" ", into=["one", "FIRST", "first"])


def test_merge_columns(case, nid):
    add_step(case, nid, "merge_columns", cols=["carrier", "uom", "units"], sep=" / ", name="label")
    names = [c["name"] for c in status(case, nid)["columns"]]
    assert names.index("label") == names.index("units") + 1  # right after the last merged column
    assert column(case, nid, "label") == ["Kestrel Logistics / lb / 5", "KESTREL LOGISTICS / kg / 12", "Summit Parcel / kg / 0", None, "Summit Parcel / lb / -3"]
    assert said(case, nid) == 'Concatenate carrier, uom, units as label, separator " / "'
    add_step(case, nid, "merge_columns", cols=["id", "note"], sep="", name="id")  # may replace one of its parts
    assert column(case, nid, "id")[:4] == ["a  two   spaces ", "b", 'cit\'s "quoted"', "d"]
    assert "Give the column a name" in refused(case, nid, "merge_columns", cols=["id"], name="")


def test_formula(case, nid):
    add_step(case, nid, "formula", name="heavy", expr="weight > 5", after="weight")
    names = [c["name"] for c in status(case, nid)["columns"]]
    assert names.index("heavy") == names.index("weight") + 1
    assert column(case, nid, "heavy") == [True, False, False, None, True]
    assert said(case, nid) == "Computed column: heavy = weight > 5"
    add_step(case, nid, "formula", name="UNITS", expr="units * 2 -- doubled")  # an existing name is overwritten in place
    assert names.index("units") == [c["name"] for c in status(case, nid)["columns"]].index("UNITS")
    assert column(case, nid, "UNITS") == [10, 24, 0, None, -6]
    add_step(case, nid, "formula", name="share", expr="UNITS / sum(UNITS) OVER ()")
    assert column(case, nid, "share")[0] == pytest.approx(10 / 28)
    add_step(case, nid, "formula", name="per unit", expr="weight / UNITS")
    assert column(case, nid, "per unit")[2] is None  # dividing by zero gives blank
    add_step(case, nid, "formula", name='say "x"', expr="'it''s; fine' || chr(10)")
    assert column(case, nid, 'say "x"')[0] == "it's; fine\n"


@pytest.mark.parametrize(
    "expr, words",
    [
        ("units *", 'The formula "units *" does not work: it stops too early'),
        ("unit + 1", 'The formula "unit + 1" does not work: there is no column called "unit".'),
        ("upper(units)", '"upper" cannot be used with a whole number'),
        ("units + carrier", "a whole number and text"),
        ("nofunc(units)", 'no function called "nofunc"'),
        ("1; DROP TABLE x.meta", "must be a single expression"),
        ("units) AS a, (1", "typing mistake"),
        ("(SELECT max(v) FROM nowhere)", 'reads the table "nowhere". A formula can only use the columns of its own table.'),
        ("", "The formula is empty"),
    ],
)
def test_a_formula_that_does_not_work_is_refused_in_plain_words(case, nid, expr, words):
    message = refused(case, nid, "formula", name="x", expr=expr)
    assert words in message and "LINE" not in message and "Error" not in message


def test_formula_placement_and_names_are_checked(case, nid):
    assert "no longer exists" in refused(case, nid, "formula", name="x", expr="1", after="nope")
    assert 'cannot start with "__"' in refused(case, nid, "formula", name="__ord", expr="1")
    assert "Give the column a name" in refused(case, nid, "formula", name=None, expr="1")


# ---------------------------------------------------------------- rows


def test_edit_cells_sets_typed_values_by_row_identity(case, nid):
    edits = [
        {"rid": "2", "col": "carrier", "value": 'O\'Neil "Fast" \\ Co'},
        {"rid": "3", "col": "units", "value": 99},
        {"rid": "3", "col": "weight", "value": 0.5},
        {"rid": "4", "col": "ship_date", "value": "2026-12-24"},
        {"rid": "4", "col": "late", "value": True},
        {"rid": "6", "col": "carrier", "value": None},
        {"rid": "5", "col": "note", "value": ""},
        {"rid": "999", "col": "units", "value": 1},  # no such row: does not apply, no error
        {"rid": "2", "col": "units", "value": "not a number"},  # does not fit the column: the cell keeps its value
    ]
    add_step(case, nid, "edit_cells", edits=edits)
    assert table(case, nid, "carrier", "units", "weight", "ship_date", "late", "note") == [
        ('O\'Neil "Fast" \\ Co', 5, 10.0, date(2026, 3, 9), True, "  two   spaces "),
        ("KESTREL LOGISTICS", 99, 0.5, date(2026, 3, 10), False, None),
        ("Summit Parcel", 0, 4.0, date(2026, 12, 24), True, 'it\'s "quoted"'),
        (None, None, None, None, None, ""),
        (None, -3, 100.0, date(2026, 4, 1), True, "back\\slash"),
    ]
    assert said(case, nid) == "Edit 9 cells" and steps.describe({"op": "edit_cells", "params": {"edits": edits[:1]}}) == "Edit 1 cell"
    assert "no longer exists" in refused(case, nid, "edit_cells", edits=[{"rid": "2", "col": "gone", "value": 1}])
    assert "cannot be read" in refused(case, nid, "edit_cells", edits=[{"col": "units", "value": 1}])
    assert "cannot be read" in refused(case, nid, "edit_cells", edits="units")


def test_delete_rows(case, nid):
    add_step(case, nid, "delete_rows", rids=["3", "5", "999", "3"])
    assert column(case, nid, "id") == ["a", "c", "e"] and rids(case, nid) == ["2", "4", "6"]
    assert said(case, nid) == "Delete 3 rows"
    assert steps.describe({"op": "delete_rows", "params": {"rids": ["7"]}}) == "Delete 1 row"
    assert "Pick the rows" in refused(case, nid, "delete_rows", rids="3")


def test_filter_keeps_or_removes_rows(case, nid):
    where = {"col": "carrier", "op": "contains", "value": "kestrel"}
    add_step(case, nid, "filter", where=where, mode="remove")
    assert column(case, nid, "id") == ["c", "d", "e"]  # the row with a blank carrier does not contain it: it stays
    assert said(case, nid) == 'Filter: Remove carrier Contains "kestrel"'
    add_step(case, nid, "filter", where={"all": [{"col": "units", "op": "<=", "value": 0}, {"sql": "weight > 50"}]})
    assert column(case, nid, "id") == ["e"] and rids(case, nid) == ["6"]
    assert said(case, nid) == "Filter: units ≤ 0 AND weight > 50"
    assert steps.describe({"op": "filter", "params": {"where": {"col": "status", "op": "=", "value": "Delivered"}}}) == 'Filter: status = "Delivered"'
    assert "Add at least one condition" in refused(case, nid, "filter", where=None)
    assert 'The column "status" no longer exists in shipments.' == refused(case, nid, "filter", where={"col": "status", "op": "is_blank"})
    assert '"sometimes" is not a choice for mode' in refused(case, nid, "filter", where=where, mode="sometimes")


def test_dedupe(case):
    rows = [["SH1", "a", "1"], ["SH2", "b", "2"], ["SH1", "c", "3"], ["sh1", "d", "4"], [None, "e", "5"], [None, "f", "6"], ["SH2", "b", "2"]]
    nid = add_table(case, "t", ["shipment_id", "v", "n"], rows)
    sid = add_step(case, nid, "dedupe", keys=["shipment_id"], keep="last")
    assert table(case, nid, "shipment_id", "v") == [("SH1", "c"), ("sh1", "d"), (None, "f"), ("SH2", "b")]
    assert rids(case, nid) == ["4", "5", "7", "8"]
    assert said(case, nid) == "Deduplicate on shipment_id, keep last"
    assert steps.describe(step_of(case, nid, sid), {"rows_before": 7, "rows_after": 4}) == "Deduplicate on shipment_id, keep last: 3 rows dropped"
    steps.update_step(case, nid, sid, {"keys": None})
    assert column(case, nid, "v") == ["a", "b", "c", "d", "e", "f"]  # only the identical row went, the first stays
    assert said(case, nid) == "Deduplicate on all columns, keep first"
    assert steps.describe(step_of(case, nid, sid), {"rows_before": 7, "rows_after": 6}) == "Deduplicate on all columns, keep first: 1 row dropped"
    steps.update_step(case, nid, sid, {"keys": ["shipment_id", "v"], "keep": "first"})
    assert rids(case, nid) == ["2", "3", "4", "5", "6", "7"]
    assert '"middle" is not a choice' in refused(case, nid, "dedupe", keys=["v"], keep="middle")


def test_sort_rewrites_the_display_order(case, nid):
    add_step(case, nid, "sort", by=[{"col": "uom", "dir": "asc"}, {"col": "units", "dir": "desc"}])
    assert column(case, nid, "id") == ["b", "c", "a", "e", "d"]  # blanks last
    assert rids(case, nid) == ["3", "4", "2", "6", "5"]  # identities travel with the rows
    assert said(case, nid) == "Sort by uom, units desc"
    add_step(case, nid, "sort", by=[{"col": "carrier", "dir": "desc"}])
    assert column(case, nid, "id") == ["c", "e", "b", "a", "d"]  # text ignores case; ties keep their order
    add_step(case, nid, "fill", col="carrier", mode="down")  # later steps follow the new order
    assert column(case, nid, "carrier")[-1] == "Kestrel Logistics"
    assert "Pick a column to sort by" in refused(case, nid, "sort", by=[])
    assert '"sideways" is not a choice for dir' in refused(case, nid, "sort", by=[{"col": "units", "dir": "sideways"}])


# ---------------------------------------------------------------- values


def test_replace_exact_contains_and_pattern(case, nid):
    add_step(case, nid, "replace", cols=["carrier"], find="kestrel logistics", **{"with": "Kestrel"})
    assert column(case, nid, "carrier") == ["Kestrel", "Kestrel", "Summit Parcel", None, "Summit Parcel"]
    assert said(case, nid) == 'Replace "kestrel logistics" with "Kestrel" in carrier'
    add_step(case, nid, "replace", cols=["carrier"], find="summit parcel", case_sensitive=True, **{"with": "x"})
    assert column(case, nid, "carrier")[2] == "Summit Parcel"  # exact case asked for, nothing matched
    add_step(case, nid, "replace", cols=["carrier", "uom"], find="K", mode="contains", **{"with": "q"})
    assert table(case, nid, "carrier", "uom")[:2] == [("qestrel", "lb"), ("qestrel", "qg")]
    assert said(case, nid) == 'Replace substring "K" with "q" in carrier, uom'
    add_step(case, nid, "replace", cols=["uom"], find="q", mode="contains", case_sensitive=True, **{"with": None})
    assert column(case, nid, "uom") == ["lb", "g", "g", None, "lb"]
    add_step(case, nid, "replace", cols=["carrier"], find=r"^(\w+) (\w+)$", mode="regex", **{"with": r"\2, \1"})
    assert column(case, nid, "carrier")[2] == "Parcel, Summit"
    assert said(case, nid) == r'Replace regex "^(\w+) (\w+)$" with "\2, \1" in carrier'
    add_step(case, nid, "replace", find="Parcel, Summit", **{"with": None})  # every text column; nothing = blank
    assert column(case, nid, "carrier") == ["qestrel", "qestrel", None, None, None]
    assert said(case, nid) == 'Replace "Parcel, Summit" with "" in all text columns'


def test_replace_treats_special_characters_as_text_unless_it_is_a_pattern(case):
    nid = add_table(case, "t", ["v"], [["a.b"], ["axb"], ["A.B (x)"], ["c\\d"], ["50%"], ["it's"]])
    add_step(case, nid, "replace", cols=["v"], find="a.b", mode="contains", **{"with": "\\1$&"})
    assert column(case, nid, "v") == ["\\1$&", "axb", "\\1$& (x)", "c\\d", "50%", "it's"]
    add_step(case, nid, "replace", cols=["v"], find="(x)", mode="contains", case_sensitive=True, **{"with": "[y]"})
    add_step(case, nid, "replace", cols=["v"], find="c\\d", **{"with": "it's \"q\""})
    add_step(case, nid, "replace", cols=["v"], find="%", mode="contains", **{"with": " percent"})
    assert column(case, nid, "v") == ["\\1$&", "axb", "\\1$& [y]", 'it\'s "q"', "50 percent", "it's"]


def test_replace_refuses_what_it_cannot_do(case, nid):
    assert '"units" is not a text column' in refused(case, nid, "replace", cols=["units"], find="1", **{"with": "2"})
    assert "Type the text to look for" in refused(case, nid, "replace", cols=["carrier"], find="", **{"with": "x"})
    assert 'The pattern "(" is not valid' in refused(case, nid, "replace", cols=["carrier"], find="(", mode="regex", **{"with": ""})
    assert "The replacement must be text" in refused(case, nid, "replace", cols=["carrier"], find="a", **{"with": 5})


def test_map_values_recodes_labels(case, nid):
    mapping = {"KESTREL LOGISTICS": "Kestrel Logistics", "Kestrel Logisitcs": "Kestrel Logistics", "": "Unknown", "Summit Parcel": None}
    add_step(case, nid, "map_values", col="carrier", map=mapping)
    assert column(case, nid, "carrier") == ["Kestrel Logistics", "Kestrel Logistics", None, "Unknown", None]
    assert said(case, nid) == 'Map values of carrier: "KESTREL LOGISTICS", "Kestrel Logisitcs" -> "Kestrel Logistics"; blank -> "Unknown"; "Summit Parcel" -> blank'
    add_step(case, nid, "map_values", col="units", map={"0": None, "-3": "3", "": "1,000"})  # typed columns too
    assert column(case, nid, "units") == [5, 12, None, 1000, 3]
    add_step(case, nid, "map_values", col="late", map={"true": "no"})
    add_step(case, nid, "map_values", col="ship_date", map={"2026-03-09": "3/10/2026"})
    assert table(case, nid, "late", "ship_date")[0] == (False, date(2026, 3, 10))
    assert 'Column "units" holds whole numbers; "many" is not one.' in refused(case, nid, "map_values", col="units", map={"5": "many"})
    assert "Add at least one value" in refused(case, nid, "map_values", col="units", map={})
    five = {str(i): str(i + 1) for i in range(5)}
    assert steps.describe({"op": "map_values", "params": {"col": "n", "map": five}}).endswith('"2" -> "3" and 2 more')


def test_text_functions(case):
    cells = ["  Kestrel   LOGISTICS ", " summit\tparcel ", "ok", "", None]
    nid = add_table(case, "t", ["trim", "clean", "upper", "lower", "title", "n"], [[cell] * 5 + ["1"] for cell in cells], types={"n": "int"})
    for fn in ("trim", "clean", "upper", "lower", "title"):
        add_step(case, nid, "text", cols=[fn], fn=fn)
    assert column(case, nid, "trim") == ["Kestrel   LOGISTICS", "summit\tparcel", "ok", "", None]
    assert column(case, nid, "clean") == ["Kestrel LOGISTICS", "summit parcel", "ok", "", None]
    assert column(case, nid, "upper")[0] == "  KESTREL   LOGISTICS " and column(case, nid, "lower")[0] == "  kestrel   logistics "
    assert column(case, nid, "title")[2:] == ["Ok", "", None]
    add_step(case, nid, "text", cols=["clean"], fn="title")
    assert column(case, nid, "clean")[:2] == ["Kestrel Logistics", "Summit Parcel"]
    assert said(case, nid) == "Title case clean"
    add_step(case, nid, "text", fn="upper")  # no columns named: every text column
    assert table(case, nid)[2] == ("OK", "OK", "OK", "OK", "OK", 1) and said(case, nid) == "Upper case all text columns"
    assert steps.describe({"op": "text", "params": {"cols": ["a", "b"], "fn": "trim"}}) == "Trim a, b"
    assert steps.describe({"op": "text", "params": {"cols": ["a"], "fn": "clean"}}) == "Collapse whitespace in a"
    assert '"n" is not a text column' in refused(case, nid, "text", cols=["n"], fn="trim")
    assert '"shout" is not a choice for fn' in refused(case, nid, "text", cols=["trim"], fn="shout")


def test_fill_blanks_with_a_value_or_from_neighbouring_rows(case):
    rows = [["East", "5", "x"], [None, None, None], ["  ", None, "y"], ["West", "7", None], ["", None, None]]
    nid = add_table(case, "t", ["region", "n", "note"], rows, types={"n": "int"})
    add_step(case, nid, "fill", col="region", mode="down")
    assert column(case, nid, "region") == ["East", "East", "East", "West", "West"]  # white space counts as blank
    assert said(case, nid) == "Fill nulls in region: forward fill"
    add_step(case, nid, "fill", col="n", mode="up")
    assert column(case, nid, "n") == [5, 7, 7, 7, None] and said(case, nid) == "Fill nulls in n: backward fill"
    add_step(case, nid, "fill", col="n", value="1,000")
    add_step(case, nid, "fill", col="note", mode="value", value='n/a "none"')
    assert table(case, nid, "n", "note") == [(5, "x"), (7, 'n/a "none"'), (7, "y"), (7, 'n/a "none"'), (1000, 'n/a "none"')]
    assert said(case, nid) == 'Fill nulls in note with "n/a "none""'
    assert 'Column "n" holds whole numbers; "lots" is not one.' in refused(case, nid, "fill", col="n", value="lots")
    assert "Type the value" in refused(case, nid, "fill", col="note", mode="value", value="")
    assert "Pick a column" in refused(case, nid, "fill", mode="down")


def test_update_changes_columns_where_a_condition_holds(case, nid):
    params = {"set": [{"col": "weight", "expr": "weight * 0.5"}, {"col": "uom", "expr": "'kg'"}], "where": {"col": "uom", "op": "=", "value": "lb"}}
    add_step(case, nid, "update", **params)
    assert table(case, nid, "weight", "uom") == [(5.0, "kg"), (2.5, "kg"), (4.0, "kg"), (None, None), (50.0, "kg")]
    assert said(case, nid) == 'Update weight = weight * 0.5, uom = \'kg\' where uom = "lb"'
    add_step(case, nid, "update", set=[{"col": "units", "expr": "weight"}, {"col": "weight", "expr": "units"}])
    assert table(case, nid, "units", "weight")[0] == (5.0, 5)  # both read the row as it was: a swap
    assert said(case, nid) == "Update units = weight, weight = units"
    add_step(case, nid, "update", set=[{"col": "note", "expr": "NULL"}], where={"col": "late", "op": "=", "value": True})
    assert column(case, nid, "note") == [None, None, 'it\'s "quoted"', "", None]
    assert 'The new value "units +" does not work' in refused(case, nid, "update", set=[{"col": "uom", "expr": "units +"}])
    mixed = refused(case, nid, "update", set=[{"col": "uom", "expr": "units"}], where={"col": "late", "op": "=", "value": True})
    assert mixed.startswith('The update "uom = units" does not work: it mixes')
    assert "Pick a column to update" in refused(case, nid, "update", set=[])


def test_the_sentences_from_the_brief():
    say = lambda op, **params: steps.describe({"op": op, "params": params})  # noqa: E731
    assert say("filter", where={"col": "status", "op": "=", "value": "Delivered"}) == 'Filter: status = "Delivered"'
    assert steps.describe({"op": "dedupe", "params": {"keys": ["shipment_id"], "keep": "last"}}, {"rows_before": 100, "rows_after": 64}) == "Deduplicate on shipment_id, keep last: 36 rows dropped"
    assert say("map_values", col="carrier", map={"KESTREL LOGISTICS": "Kestrel Logistics", "Kestrel Logisitcs": "Kestrel Logistics"}) == 'Map values of carrier: "KESTREL LOGISTICS", "Kestrel Logisitcs" -> "Kestrel Logistics"'
    unit = {"set": [{"col": "weight", "expr": "weight * 0.453592"}, {"col": "weight_uom", "expr": "'kg'"}], "where": {"col": "weight_uom", "op": "=", "value": "lb"}}
    assert say("update", **unit) == 'Update weight = weight * 0.453592, weight_uom = \'kg\' where weight_uom = "lb"'
    assert say("edit_cells", edits=[{"rid": str(n), "col": "units", "value": n} for n in range(3)]) == "Edit 3 cells"


# ---------------------------------------------------------------- every op, together

EVERY_OP = {
    "set_types": {"columns": {"units": "text"}},
    "rename": {"map": {"note": "remark"}},
    "drop_columns": {"cols": ["note"]},
    "keep_columns": {"cols": ["id", "units"]},
    "reorder_columns": {"order": ["note"]},
    "edit_cells": {"edits": [{"rid": "2", "col": "units", "value": 1}]},
    "delete_rows": {"rids": ["2"]},
    "add_rows": {"rows": [["S99"]]},
    "filter": {"where": {"col": "units", "op": ">", "value": 0}},
    "replace": {"cols": ["carrier"], "find": "a", "with": "b"},
    "map_values": {"col": "uom", "map": {"lb": "kg"}},
    "text": {"cols": ["carrier"], "fn": "upper"},
    "fill": {"col": "carrier", "mode": "down"},
    "split": {"col": "carrier", "by": " ", "into": ["first", "second"]},
    "json_fields": {"col": "note", "fields": {"a.b": "", "c[1]": "first"}},
    "merge_columns": {"cols": ["id", "uom"], "sep": "-", "name": "key"},
    "formula": {"name": "double", "expr": "units * 2"},
    "update": {"set": [{"col": "units", "expr": "0"}], "where": None},
    "dedupe": {"keys": ["uom"], "keep": "first"},
    "sort": {"by": [{"col": "units", "dir": "desc"}]},
    "running": {"col": "units", "fn": "avg", "by": ["uom"], "order": [{"col": "ship_date"}]},
    "number_rows": {"by": ["uom"], "order": [{"col": "ship_date"}]},
    "moving": {"col": "weight", "n": 2},
    "shift": {"col": "carrier", "fn": "next", "n": 2},
    "change": {"col": "units", "fn": "percent"},
    "rank": {"col": "carrier", "ties": "dense"},
    "top_rows": {"col": "weight", "n": 2, "by": ["uom"]},
    "share": {"col": "units", "by": ["uom"]},
    "scale": {"col": "weight", "how": "spread"},
    "flag_unusual": {"col": "weight", "how": "fence"},
    "sample": {"how": "percent", "n": 50, "seed": 7},
    "keep_frequent": {"col": "uom", "n": 1},
    "bands": {"col": "weight", "how": "count", "n": 3},
    "date_part": {"col": "ship_date", "part": "weekday"},
    "date_diff": {"col": "ship_date", "against": "date", "date": "2026-04-01", "unit": "months"},
    "if_else": {"name": "size", "where1": {"col": "units", "op": ">", "value": 4}, "then1": "big", "otherwise": "small"},
    "round": {"col": "weight", "fn": "floor", "places": 0},
    "clip": {"col": "units", "low": 0},
    "extract": {"col": "carrier", "part": "after", "find": " "},
    "text_flag": {"col": "carrier", "how": "starts", "find": "kes"},
    "text_length": {"col": "note"},
    "pad": {"col": "id", "width": 4},
    "across": {"cols": ["units", "weight"], "fn": "max"},
    "date_add": {"col": "ship_date", "n": 7},
    "date_text": {"col": "ship_date", "format": "month"},
    "math": {"col": "units", "fn": "times", "n": 2},
    "random": {"how": "whole", "low": 1, "high": 6},
    "tidy_names": {"style": "upper"},
    "encode": {"cols": ["carrier"], "fn": "hex"},
    "similar": {"col": "carrier", "against": "text", "text": "kestrel"},
    "number_text": {"cols": ["weight"], "places": 1},
    "make_id": {"cols": ["id", "uom"]},
    "units": {"col": "weight", "units_from": "column", "unit_col": "uom", "to": "kg"},
    "python": {"code": "def node(df):\n    return df\n"},
    "sql": {"sql": "SELECT *\nFROM input\nORDER BY __ord"},  # the step of agent sqlmode: keeps every row and its identity
}


def test_the_table_above_lists_every_op():
    # time_zone needs a date & time column, which this table has not: tests/verification/parity/test_calc_dates.py
    assert set(EVERY_OP) | {"time_zone"} == set(steps.OPS) and len(steps.OPS) == 56  # 56: the step sql (agent sqlmode)


@pytest.mark.parametrize("op", sorted(EVERY_OP))
def test_every_op_keeps_identity_and_order_and_has_a_sentence(case, nid, op):
    before, columns_before = set(rids(case, nid)), status(case, nid)["columns"]
    steps.validate(op, EVERY_OP[op], steps.StepCtx("x.anything", columns_before, "shipments"))
    add_step(case, nid, op, **EVERY_OP[op])
    result = status(case, nid)
    assert result["status"] == "ok" and result["columns"]
    assert not any(c["name"].startswith("__") for c in result["columns"])
    names, _ = case.query(f"SELECT * FROM {'x.m_' + result['hash'][:16]} LIMIT 0")
    assert names[-2:] == ["__rid", "__ord"]
    after = rids(case, nid)
    assert (set(after) <= before or op == "add_rows") and len(set(after)) == len(after) == result["rows"]  # add_rows brings rows of its own
    if op not in steps.ROW_CHANGING:
        assert set(after) == before
    sentence = said(case, nid)
    assert sentence[0].isupper() and not sentence.endswith(".") and "{" not in sentence


JUNK = {"cols": 5, "col": 7, "columns": 3, "map": 1, "edits": 2, "rids": 4, "set": 6, "by": 8, "order": 9, "where": 0, "name": [], "expr": {}, "keys": 1, "fn": 2}


@pytest.mark.parametrize("op", sorted(EVERY_OP))
@pytest.mark.parametrize("params", [{}, JUNK])
def test_malformed_settings_are_refused_and_never_crash(case, nid, op, params):
    assert isinstance(steps.describe({"op": op, "params": params}), str)
    if params or op not in ("dedupe", "text", "number_rows", "random", "make_id"):  # those work on defaults: whole rows, every text column, table order, 0 to 1, every column
        with pytest.raises(UserError):
            add_step(case, nid, op, **params)


def test_unknown_ops_and_unreadable_steps(case, nid):
    assert '"explode" is not a step Auger knows.' == refused(case, nid, "explode")
    with pytest.raises(UserError):
        steps.add_step(case, nid, "filter", "units > 0")
    assert steps.describe({"op": "explode", "params": {}}) == "Unreadable step"
    assert steps.describe({}) == "Unreadable step"
    with pytest.raises(NotFound):
        add_step(case, "n99", "sort", by=[{"col": "units"}])


# ---------------------------------------------------------------- operations on the recipe


def test_add_step_stores_the_step_shape_of_the_spec(case, nid):
    sid = add_step(case, nid, "sort", by=[{"col": "units"}])
    assert step_of(case, nid, sid) == {"id": sid, "op": "sort", "params": {"by": [{"col": "units"}]}, "auto": False, "enabled": True}
    assert case.recipe["nodes"][nid]["steps"][0]["auto"] is True  # the helper's type step is marked as automatic
    assert case.log()[-1]["label"] == "shipments: Sort by units" and case.history_info()["undo_label"] == "shipments: Sort by units"


def test_add_step_at_a_position(case, nid):
    last = add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 0})
    first = steps.add_step(case, nid, "filter", {"where": {"col": "units", "op": "contains", "value": "1"}}, at=0)
    assert [s["id"] for s in case.recipe["nodes"][nid]["steps"]] == [first, "s1", last]
    assert column(case, nid, "id") == ["b"]  # at position 0 units is still text, so "contains" reads it as typed
    for bad in (-1, 4, "0", 1.0, True):
        with pytest.raises(UserError):
            steps.add_step(case, nid, "sort", {"by": [{"col": "units"}]}, at=bad)


def test_a_step_is_checked_where_it_is_inserted(case, nid):
    with pytest.raises(UserError) as caught:
        steps.add_step(case, nid, "formula", {"name": "x", "expr": "units * 2"}, at=0)  # before the types: units is text
    assert "cannot be used with text" in caught.value.message
    steps.add_step(case, nid, "rename", {"map": {"units": "qty"}}, at=0)  # fine there, but it breaks the type step after it?
    assert status(case, nid)["status"] == "ok"  # no: set_types skips the column that is gone
    add_step(case, nid, "formula", name="double", expr="qty || '!'")
    assert column(case, nid, "double")[0] == "5!"


def test_cell_edits_at_the_end_merge_into_one_step(case, nid):
    first = add_step(case, nid, "edit_cells", edits=[{"rid": "2", "col": "units", "value": 1}, {"rid": "3", "col": "units", "value": 2}])
    again = add_step(case, nid, "edit_cells", edits=[{"rid": "2", "col": "UNITS", "value": 10}, {"rid": "2", "col": "uom", "value": "g"}])
    assert again == first and len(case.recipe["nodes"][nid]["steps"]) == 2
    assert step_of(case, nid, first)["params"]["edits"] == [
        {"rid": "2", "col": "UNITS", "value": 10},  # the latest value for a cell wins
        {"rid": "3", "col": "units", "value": 2},
        {"rid": "2", "col": "uom", "value": "g"},
    ]
    assert table(case, nid, "units", "uom")[:2] == [(10, "g"), (2, "kg")]
    assert case.log()[-1]["label"] == "shipments: Edit 2 cells"
    assert case.undo() == "shipments: Edit 2 cells" and column(case, nid, "units")[:2] == [1, 2]  # undo takes back one batch


def test_row_deletions_merge_and_other_steps_break_the_run(case, nid):
    first = add_step(case, nid, "delete_rows", rids=["2"])
    assert add_step(case, nid, "delete_rows", rids=["3", "2"]) == first
    assert step_of(case, nid, first)["params"] == {"rids": ["2", "3"]}
    edit = add_step(case, nid, "edit_cells", edits=[{"rid": "4", "col": "units", "value": 7}])
    assert add_step(case, nid, "delete_rows", rids=["4"]) not in (first, edit)  # an edit lies between
    steps.update_step(case, nid, edit, enabled=False)
    later = add_step(case, nid, "edit_cells", edits=[{"rid": "5", "col": "units", "value": 8}])
    assert later != edit and add_step(case, nid, "edit_cells", edits=[{"rid": "6", "col": "units", "value": 9}]) == later
    placed = steps.add_step(case, nid, "edit_cells", {"edits": [{"rid": "6", "col": "units", "value": 0}]}, at=1)
    assert placed != later  # only a step added at the end joins the one before it
    steps.update_step(case, nid, later, enabled=False)
    assert add_step(case, nid, "edit_cells", edits=[{"rid": "6", "col": "units", "value": 1}]) != later  # a switched-off step is left alone


def test_update_step_replaces_settings_and_toggles(case, nid):
    sid = add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 0})
    steps.update_step(case, nid, sid, {"where": {"col": "units", "op": "<", "value": 1}, "mode": "remove"})
    assert column(case, nid, "id") == ["a", "b", "d"]
    assert case.log()[-1]["label"] == "shipments: Changed a step - Filter: Remove units < 1"
    steps.update_step(case, nid, sid, enabled=False)
    assert len(column(case, nid, "id")) == 5 and step_of(case, nid, sid)["enabled"] is False
    assert case.log()[-1]["label"] == "shipments: Turned off the step - Filter: Remove units < 1"
    steps.update_step(case, nid, sid, enabled=True)
    assert case.log()[-1]["label"].startswith("shipments: Turned on the step - ")
    steps.update_step(case, nid, "s1", {"columns": {"units": "int"}})
    assert step_of(case, nid, "s1")["auto"] is False  # a step the user changed is no longer automatic
    rev = case.rev
    steps.update_step(case, nid, sid)  # nothing asked, nothing saved
    assert case.rev == rev


def test_update_step_refuses_settings_that_do_not_work(case, nid):
    sid = add_step(case, nid, "formula", name="double", expr="units * 2")
    before = case.recipe
    with pytest.raises(UserError) as caught:
        steps.update_step(case, nid, sid, {"name": "double", "expr": "unitz * 2"})
    assert 'no column called "unitz"' in caught.value.message and caught.value.hint == 'Did you mean "units"?'
    for bad in ({"params": "x"}, {"enabled": "yes"}, {"enabled": 1}):
        with pytest.raises(UserError):
            steps.update_step(case, nid, sid, **bad)
    with pytest.raises(NotFound):
        steps.update_step(case, nid, "s99", enabled=False)
    assert case.recipe is before


def test_delete_and_reorder_steps(case, nid):
    a = add_step(case, nid, "rename", map={"units": "qty"})
    b = add_step(case, nid, "formula", name="double", expr="qty * 2")
    steps.reorder_steps(case, nid, [b, "s1", a])
    assert [s["id"] for s in case.recipe["nodes"][nid]["steps"]] == [b, "s1", a]
    assert case.log()[-1]["label"] == "shipments: Reordered the steps"
    broken = status(case, nid)  # the formula now runs before the column it needs exists: shown, not refused
    assert broken["status"] == "error" and broken["error"]["step_id"] == b and broken["skipped_steps"] == ["s1", a]
    steps.reorder_steps(case, nid, ["s1", a, b])
    assert status(case, nid)["status"] == "ok"
    for bad in ([a, b], [a, b, "s1", "s1"], [a, b, "s9"], "s1", None, [1, 2, 3]):
        with pytest.raises(UserError):
            steps.reorder_steps(case, nid, bad)
    steps.delete_step(case, nid, a)
    assert case.log()[-1]["label"] == "shipments: Removed the step - Rename units to qty"
    assert status(case, nid)["error"]["step_id"] == b  # deleting is always allowed; what breaks is shown
    with pytest.raises(NotFound):
        steps.delete_step(case, nid, a)


def test_apply_edits_reads_what_was_typed(case, nid):
    typed = [
        {"rid": "2", "col": "units", "value": "1,200"},
        {"rid": "2", "col": "weight", "value": "45%"},
        {"rid": "2", "col": "ship_date", "value": "3/20/2026"},
        {"rid": "2", "col": "late", "value": "No"},
        {"rid": "2", "col": "CARRIER", "value": " as typed "},
        {"rid": 3, "col": "units", "value": None},
        {"rid": "3", "col": "weight", "value": ""},
        {"rid": "999", "col": "units", "value": "5"},
        {"rid": "4", "col": "units", "value": 7},  # an editor may send a number
    ]
    result = steps.apply_edits(case, nid, typed)
    assert result == {"step_id": "s2", "applied": 8}
    assert step_of(case, nid, "s2")["params"]["edits"][:5] == [
        {"rid": "2", "col": "units", "value": 1200},
        {"rid": "2", "col": "weight", "value": 0.45},
        {"rid": "2", "col": "ship_date", "value": "2026-03-20"},
        {"rid": "2", "col": "late", "value": False},
        {"rid": "2", "col": "carrier", "value": " as typed "},
    ]
    assert table(case, nid, "carrier", "units", "weight", "ship_date", "late")[:3] == [
        (" as typed ", 1200, 0.45, date(2026, 3, 20), False),
        ("KESTREL LOGISTICS", None, None, date(2026, 3, 10), False),
        ("Summit Parcel", 7, 4.0, date(2026, 3, 15), False),
    ]
    assert steps.apply_edits(case, nid, [{"rid": "2", "col": "units", "value": "5"}]) == {"step_id": "s2", "applied": 1}


@pytest.mark.parametrize(
    "edit, words",
    [
        ({"rid": "2", "col": "units", "value": "abc"}, 'Column "units" holds whole numbers; "abc" is not one. Cast it to Text to type that.'),
        ({"rid": "2", "col": "units", "value": "1.5"}, 'Column "units" holds whole numbers; "1.5" is not one.'),
        ({"rid": "2", "col": "weight", "value": "heavy"}, 'Column "weight" holds numbers; "heavy" is not one.'),
        ({"rid": "2", "col": "ship_date", "value": "soon"}, 'Column "ship_date" holds dates; "soon" is not one.'),
        ({"rid": "2", "col": "late", "value": "maybe"}, 'Column "late" holds yes/no values; "maybe" is not one.'),
        ({"rid": "2", "col": "gone", "value": "x"}, 'The column "gone" no longer exists in shipments.'),
        ({"col": "units", "value": "1"}, "cannot be read"),
        ({"rid": "2", "col": "units", "value": [1]}, "cannot be read"),
    ],
)
def test_apply_edits_refuses_the_whole_batch_when_one_value_does_not_fit(case, nid, edit, words):
    before = case.recipe
    with pytest.raises(UserError) as caught:
        steps.apply_edits(case, nid, [{"rid": "3", "col": "units", "value": "1"}, edit])
    assert words in caught.value.message and case.recipe is before


def test_hand_edits_need_a_working_table(case, nid):
    for nothing in ([], None, "x", [1]):
        with pytest.raises(UserError):
            steps.apply_edits(case, nid, nothing)
    for nothing in ([], None, "2"):
        with pytest.raises(UserError):
            steps.remove_rows(case, nid, nothing)
    assert steps.remove_rows(case, nid, ["2", 3]) == "s2" and column(case, nid, "id") == ["c", "d", "e"]
    assert case.log()[-1]["label"] == "shipments: Delete 2 rows"
    a = add_step(case, nid, "rename", map={"units": "qty"})
    b = add_step(case, nid, "formula", name="double", expr="qty * 2")
    steps.delete_step(case, nid, a)
    assert status(case, nid)["error"]["step_id"] == b
    for attempt in (lambda: steps.apply_edits(case, nid, [{"rid": "4", "col": "uom", "value": "g"}]), lambda: steps.remove_rows(case, nid, ["4"])):
        with pytest.raises(UserError) as caught:
            attempt()  # an edit added now would land after the broken step and never show
        assert "cannot be edited by hand" in caught.value.message


def test_rows_the_user_deletes_take_the_automatic_flag_off_the_step_they_join(case):
    """A drop removes a totals row with an automatic delete_rows step; a deletion by hand joins it,
    and whatever makes the automatic steps again must not take the user's deletion with it."""
    nid = add_table(case, "t", ["a"], [["1"], ["2"], ["3"], ["4"]])
    sid = steps.add_step(case, nid, "delete_rows", {"rids": ["2"]}, auto=True)
    assert steps.add_step(case, nid, "delete_rows", {"rids": ["5"]}, auto=True) == sid
    assert step_of(case, nid, sid)["auto"] is True  # two automatic deletions are still automatic
    assert steps.remove_rows(case, nid, ["3"]) == sid
    assert step_of(case, nid, sid) == {"id": sid, "op": "delete_rows", "params": {"rids": ["2", "5", "3"]}, "auto": False, "enabled": True}
    assert column(case, nid, "a") == ["3"]
    assert steps.add_step(case, nid, "delete_rows", {"rids": ["4"]}, auto=True) == sid
    assert step_of(case, nid, sid)["auto"] is False  # and it stays the user's step
    case.undo()
    case.undo()
    assert step_of(case, nid, sid)["auto"] is True and column(case, nid, "a") == ["2", "3"]  # undo gives the flag back


def test_a_cell_edit_by_hand_takes_the_automatic_flag_off_the_step_it_joins(case):
    nid = add_table(case, "t", ["a"], [["1"], ["2"]])
    sid = steps.add_step(case, nid, "edit_cells", {"edits": [{"rid": "2", "col": "a", "value": "9"}]}, auto=True)
    assert steps.apply_edits(case, nid, [{"rid": "3", "col": "a", "value": "8"}])["step_id"] == sid
    assert step_of(case, nid, sid)["auto"] is False and column(case, nid, "a") == ["9", "8"]
