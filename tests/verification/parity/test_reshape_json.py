"""Values inside a cell: the step json_fields (ops-gap X1: Extract struct fields, Flatten struct,
Array elements to columns), the keys a JSON column holds, and one row per item of a JSON list with
its position (X2). Expected cells are read here with Python's own json module."""

from __future__ import annotations

import json

import pytest

from app import catalog, engine, nodes, ops_reshape, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, names, rids, table
from tests.verification.parity.test_reshape_kit import ROWS, orders  # noqa: F401 - orders is a fixture


def parsed(text):
    try:
        return json.loads(text) if text is not None else None
    except ValueError:
        return None


def inside(text, *path):
    """The value at a path of keys and positions (from 0), as the text a cell shows; None when it is not there."""
    value = parsed(text)
    for part in path:
        if isinstance(part, int):
            if not isinstance(value, list) or part >= len(value):
                return None
        elif not isinstance(value, dict) or part not in value:
            return None
        value = value[part]
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"))


def test_values_of_a_json_cell_become_columns(case, orders):
    fields = {"sku": "", "dims.w": "width", "dims.h": "", "parts[1]": "first part", "parts[3]": "", '"note.text"': "note", "dims": "", "parts": ""}
    sid = add_step(case, orders, "json_fields", col="doc", fields=fields)
    assert names(case, orders)[-9:] == ["doc", "sku", "width", "dims_h", "first part", "parts_3", "note", "dims", "parts"]
    got = table(case, orders, "sku", "width", "dims_h", "first part", "parts_3", "note", "dims", "parts")
    want = [
        (inside(row["doc"], "sku"), inside(row["doc"], "dims", "w"), inside(row["doc"], "dims", "h"), inside(row["doc"], "parts", 0),
         inside(row["doc"], "parts", 2), inside(row["doc"], "note.text"), inside(row["doc"], "dims"), inside(row["doc"], "parts"))
        for row in ROWS
    ]  # fmt: skip
    assert got == want
    assert want[0] == ("K1", "2", "3", "x", None, None, '{"w":2,"h":3}', '["x","y"]')  # a group or a list comes out as its JSON
    assert want[3] == (None,) * 8 and want[2][5] == "dot"  # text that is not JSON gives blanks; a key with a dot in it is quoted
    assert want[8][4] == "r" and want[7][0] is None  # the third item; a null is a blank
    assert [row[0] for row in table(case, orders, "doc")] == [row["doc"] for row in ROWS]  # the cell itself is left as it is
    assert steps.describe(steps.get_step(case.recipe["nodes"][orders], sid)) == "Extract JSON sku, dims.w, dims.h, parts[1] and 4 more from doc"
    assert all(column["family"] == "text" for column in engine.node_status(case, orders)["columns"][-8:])


def test_a_list_cell_gives_its_items_by_position(case, orders):
    add_step(case, orders, "json_fields", col="doc", fields={"[1]": "one", "[3]": "three", "[4]": ""}, prefix="doc ")
    got = table(case, orders, "one", "three", "doc 4")
    assert got == [(inside(row["doc"], 0), inside(row["doc"], 2), inside(row["doc"], 3)) for row in ROWS]
    assert got[5] == ("1", "3", None) and sum(row != (None, None, None) for row in got) == 1


def test_made_up_names_take_the_prefix_and_the_separator(case, orders):
    add_step(case, orders, "json_fields", col="doc", fields={"dims.w": None, "dims.h": "  ", "sku": "", "parts[2]": ""}, prefix="d.", sep=" / ")
    assert names(case, orders)[-4:] == ["d.dims / w", "d.dims / h", "d.sku", "d.parts / 2"]
    again = add_table(case, "t", ["sku", "doc"], [["old", '{"sku":"new","SKU":"x"}']])
    add_step(case, again, "json_fields", col="doc", fields={"sku": "", "SKU": ""})
    assert names(case, again) == ["sku", "doc", "sku_2", "SKU_3"] and table(case, again) == [("old", '{"sku":"new","SKU":"x"}', "new", "x")]
    typed = add_table(case, "u", ["sku", "doc"], [["old", '{"sku":"new"}']])
    add_step(case, typed, "json_fields", col="doc", fields={"sku": "sku"})  # a name that is typed replaces the column of that name
    assert names(case, typed) == ["sku", "doc"] and table(case, typed) == [("new", '{"sku":"new"}')]


def test_a_path_written_as_jsonpath_is_taken_as_it_is(case, orders):
    add_step(case, orders, "json_fields", col="doc", fields={"$.dims.w": "w", "$.parts[0]": "p", '$."note.text"': ""})
    assert names(case, orders)[-3:] == ["w", "p", "note.text"]
    assert table(case, orders, "w", "p", "note.text") == [(inside(row["doc"], "dims", "w"), inside(row["doc"], "parts", 0), inside(row["doc"], "note.text")) for row in ROWS]


def test_a_struct_and_a_list_column_made_by_a_formula(case, orders):
    """Extract struct fields / Array elements to columns on real struct and list columns (family "other")."""
    add_step(case, orders, "formula", name="box", expr="{'sku': id, 'size': {'w': weight, 'u': units}, 'days': [day, day + 1]}")
    add_step(case, orders, "formula", name="pair", expr="[units, units * 2]")
    add_step(case, orders, "json_fields", col="box", fields={"sku": "", "size.u": "", "size.w": "", "days[2]": "next day"}, prefix="box_")
    add_step(case, orders, "json_fields", col="pair", fields={"[2]": "double", "[3]": "none"})
    got = table(case, orders, "box_sku", "box_size_u", "box_size_w", "next day", "double", "none")
    for row, mine in zip(ROWS, got):
        assert mine[0] == row["id"] and mine[1] == (None if row["units"] is None else str(row["units"]))
        assert float(mine[2]) == row["weight"]
        assert mine[3] == (None if row["day"] is None else row["day"].replace(day=row["day"].day + 1).isoformat())
        assert mine[4] == (None if row["units"] is None else str(row["units"] * 2)) and mine[5] is None


@pytest.mark.parametrize(
    "params, message",
    [
        ({"col": "doc"}, "Pick at least one value"),
        ({"col": "doc", "fields": {}}, "Pick at least one value"),
        ({"col": "doc", "fields": ["sku"]}, "Pick at least one value"),
        ({"fields": {"sku": ""}}, "Pick a column"),
        ({"col": "nowhere", "fields": {"sku": ""}}, 'The column "nowhere"'),
        ({"col": "doc", "fields": {"": "x"}}, "Type the name of a value inside the cell"),
        ({"col": "doc", "fields": {"a..b": ""}}, "cannot be read"),
        ({"col": "doc", "fields": {"a.": ""}}, "cannot be read"),
        ({"col": "doc", "fields": {"a[0]": ""}}, "cannot be read"),
        ({"col": "doc", "fields": {"a[x]": ""}}, "cannot be read"),
        ({"col": "doc", "fields": {'a."b': ""}}, "cannot be read"),
        ({"col": "doc", "fields": {"sku": 5}}, "must be text"),
        ({"col": "doc", "fields": {"sku": "__x"}}, 'cannot start with "__"'),
        ({"col": "doc", "fields": {"sku": "same", "dims": "Same"}}, "two columns called"),
        ({"col": "doc", "fields": {"sku": ""}, "prefix": 5}, "prefix must be text"),
        ({"col": "doc", "fields": {"sku": ""}, "sep": None}, "must be text"),
    ],
)
def test_settings_that_do_not_work_are_refused(case, orders, params, message):
    before = len(case.recipe["nodes"][orders]["steps"])
    with pytest.raises(UserError) as caught:
        steps.add_step(case, orders, "json_fields", params)
    assert message in caught.value.message and len(case.recipe["nodes"][orders]["steps"]) == before


def test_paths():
    assert ops_reshape.json_path("sku") == '$."sku"'
    assert ops_reshape.json_path(" address.city ") == '$."address"."city"'
    assert ops_reshape.json_path("items[1].price") == '$."items"[0]."price"'
    assert ops_reshape.json_path("[12][2]") == "$[11][1]"
    assert ops_reshape.json_path('"unit.price".net') == '$."unit.price"."net"'
    assert ops_reshape.json_path("first name") == '$."first name"'
    assert ops_reshape.json_path("$.a[0]") == "$.a[0]"
    assert ops_reshape.path_parts('a."b.c"[3].d') == ["a", "b.c", 3, "d"]


def test_a_rename_follows_the_column_and_the_step_previews(case, orders):
    sid = add_step(case, orders, "json_fields", col="doc", fields={"sku": ""})
    steps.add_step(case, orders, "rename", {"map": {"doc": "body"}}, at=1)
    assert steps.get_step(case.recipe["nodes"][orders], sid)["params"]["col"] == "body"
    assert [row[0] for row in table(case, orders, "sku")] == [inside(row["doc"], "sku") for row in ROWS]
    answer = engine.preview(case, orders, "json_fields", {"col": "body", "fields": {"dims.w": ""}})
    assert answer["ok"], answer.get("error")


# ---------------------------------------------------------------- the keys a column holds


def keys(client, case, nid, col, at=None) -> dict:
    answer = client.post(f"/api/cases/{case.id}/nodes/{nid}/json_keys", json={"col": col, **({"at": at} if at else {})})
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_the_keys_of_a_json_column(client, case, orders):
    data = keys(client, case, orders, "doc")
    docs = [parsed(row["doc"]) for row in ROWS if row["doc"]]
    assert data["col"] == "doc" and data["rows"] == len([row for row in ROWS if row["doc"]]) == 22
    found = {entry["path"]: entry for entry in data["keys"]}
    objects = [doc for doc in docs if isinstance(doc, dict)]
    assert found["sku"] == {"path": "sku", "kind": "value", "rows": sum("sku" in doc for doc in objects)}
    assert found["dims"] == {"path": "dims", "kind": "group", "rows": sum("dims" in doc for doc in objects)}
    assert found["dims.w"]["rows"] == sum("w" in doc.get("dims", {}) for doc in objects) == 4
    assert found["dims.d"] == {"path": "dims.d", "kind": "value", "rows": 1}
    assert found["parts"] == {"path": "parts", "kind": "list", "rows": sum("parts" in doc for doc in objects), "items": 3}
    assert [found[f"parts[{n}]"]["rows"] for n in (1, 2, 3)] == [sum(len(doc.get("parts", [])) >= n for doc in objects) for n in (1, 2, 3)]
    assert found['"note.text"'] == {"path": '"note.text"', "kind": "value", "rows": 1}
    assert [found[f"[{n}]"]["rows"] for n in (1, 2, 3)] == [1, 1, 1]  # the one cell that is a list itself
    assert list(found)[:5] == ["sku", "dims", "dims.w", "dims.h", "parts"]  # in the order met
    # every path that is listed can be given to the step as it is
    add_step(case, orders, "json_fields", col="doc", fields={path: "" for path in found})
    assert engine.node_status(case, orders)["status"] == "ok" and len(names(case, orders)) == 10 + len(found)


def test_the_keys_at_a_step_and_of_other_columns(client, case, orders):
    keep = add_step(case, orders, "filter", where={"col": "region", "op": "=", "value": "North"})
    assert keys(client, case, orders, "doc", at="start")["rows"] == 22
    north = [parsed(row["doc"]) for row in ROWS if row["region"] == "North"]
    data = keys(client, case, orders, "doc", at=keep)
    assert data["rows"] == len(north) == 5 and {entry["path"] for entry in data["keys"]} == {"sku", "dims", "dims.w", "dims.h", "dims.d", "parts", "parts[1]"}
    assert keys(client, case, orders, "carrier")["keys"] == [] and keys(client, case, orders, "units")["keys"] == []
    add_step(case, orders, "formula", name="box", expr="{'a': units, 'b': {'c': id}}")
    assert [entry["path"] for entry in keys(client, case, orders, "box")["keys"]] == ["a", "b", "b.c"]
    answer = client.post(f"/api/cases/{case.id}/nodes/{orders}/json_keys", json={"col": "nowhere"})
    assert answer.status_code == 400 and "nowhere" in answer.json()["error"]["message"]
    assert client.post(f"/api/cases/{case.id}/nodes/{orders}/json_keys", json={}).status_code == 400
    assert client.post(f"/api/cases/{case.id}/nodes/n99/json_keys", json={"col": "doc"}).status_code == 404


def test_keys_of_plain_python():
    found = ops_reshape.keys_of(['{"a":1,"b":{"c":[1,2],"d":{}}}', '{"a":{"x":1}}', "nope", None, '[{"k":1},[2]]', '{"q\\"q":1,"":2," pad":3}'])
    assert found == [
        {"path": "a", "kind": "group", "rows": 2}, {"path": "b", "kind": "group", "rows": 1},
        {"path": "b.c", "kind": "list", "rows": 1, "items": 2}, {"path": "b.c[1]", "kind": "value", "rows": 1},
        {"path": "b.c[2]", "kind": "value", "rows": 1}, {"path": "b.d", "kind": "group", "rows": 1}, {"path": "a.x", "kind": "value", "rows": 1},
        {"path": "[1]", "kind": "group", "rows": 1}, {"path": "[1].k", "kind": "value", "rows": 1}, {"path": "[2]", "kind": "list", "rows": 1, "items": 1},
        {"path": '" pad"', "kind": "value", "rows": 1},
    ]  # fmt: skip
    many = ops_reshape.keys_of([json.dumps({f"k{n}": n for n in range(600)}), json.dumps(list(range(50)))])
    assert len(many) == ops_reshape.KEYS_MAX == 500


# ---------------------------------------------------------------- one row per item of a JSON list


def test_one_row_per_item_of_a_json_list_with_its_position(case, orders):
    made = nodes.add_node(case, "explode", [orders], {"col": "doc", "how": "json", "position": True})
    assert names(case, made) == ["id", "region", "carrier", "units", "cost", "weight", "day", "seen", "tags", "doc", "doc_item"]
    want = []
    for row in ROWS:
        value = parsed(row["doc"])
        if isinstance(value, list) and value:
            want += [(row["id"], inside(row["doc"], n), n + 1) for n in range(len(value))]
        elif isinstance(value, list):
            want.append((row["id"], None, None))  # an empty list keeps its row, blank
        else:
            want.append((row["id"], row["doc"], None))  # a cell that is no list stays as it is
    assert table(case, made, "id", "doc", "doc_item") == want
    assert [row for row in want if row[0] == "6"] == [("6", "1", 1), ("6", "2", 2), ("6", "3", 3)] and ("11", None, None) in want
    assert len(want) == 24 + 2 and len(set(rids(case, made))) == 26
    assert nodes.describe(case.recipe["nodes"][made], case.recipe, case.files) == "Explode doc as JSON array, with position"
    plain = nodes.add_node(case, "explode", [orders], {"col": "doc", "how": "json"})
    assert names(case, plain) == names(case, orders) and table(case, plain, "id", "doc") == [row[:2] for row in want]


def test_items_that_are_lists_groups_and_blanks(case):
    cells = ['[1, "two", {"k": [3]}, [4, 5], null, true, 1.50]', "[[]]", '["a"]']
    nid = add_table(case, "t", ["n", "cell"], [[str(i), cell] for i, cell in enumerate(cells)])
    made = nodes.add_node(case, "explode", [nid], {"col": "cell", "how": "json", "position": True})
    want = []
    for i, cell in enumerate(cells):
        want += [(str(i), inside(cell, n), n + 1) for n in range(len(json.loads(cell)))]
    got = table(case, made)
    assert [row[:1] + row[2:] for row in got] == [(n, position) for n, _, position in want]
    assert [row[1] for row in got] == ["1", "two", '{"k":[3]}', "[4,5]", None, "true", "1.5", "[]", "a"]
    again = nodes.add_node(case, "explode", [made], {"col": "cell", "how": "json"})  # a list inside a list, split once more
    assert [row[1] for row in table(case, again)] == ["1", "two", '{"k":[3]}', "4", "5", None, "true", "1.5", None, "a"]


def test_a_list_column_made_by_a_formula_splits_into_rows(case, orders):
    add_step(case, orders, "formula", name="pair", expr="CASE WHEN units > 8 THEN [units, units * 2] WHEN units > 6 THEN [] END")
    made = nodes.add_node(case, "explode", [orders], {"col": "pair", "how": "json", "position": True})
    want = []
    for row in ROWS:
        if row["units"] is not None and row["units"] > 8:
            want += [(row["id"], str(row["units"]), 1), (row["id"], str(row["units"] * 2), 2)]
        else:
            want.append((row["id"], None, None))
    assert table(case, made, "id", "pair", "pair_item") == want and len(want) == 24 + 4


def test_text_with_a_separator_can_be_numbered_too(case, orders):
    made = nodes.add_node(case, "explode", [orders], {"col": "tags", "by": ",", "position": True})
    assert names(case, made)[8:10] == ["tags", "tags_item"]
    want = []
    for row in ROWS:
        items = [item.strip() for item in (row["tags"] or "").split(",") if item.strip()]
        want += [(row["id"], item, n) for n, item in enumerate(items, start=1)] or [(row["id"], None, None)]
    assert table(case, made, "id", "tags", "tags_item") == want
    assert [row for row in want if row[0] == "4"] == [("4", "c", 1), ("4", "a", 2)]  # an empty item is dropped, then they are numbered
    old = nodes.add_node(case, "explode", [orders], {"col": "tags"})
    assert table(case, old, "id", "tags") == [row[:2] for row in want] and names(case, old) == names(case, orders)
    taken = add_table(case, "t", ["x", "x_item"], [["a,b", "keep"]])
    numbered = nodes.add_node(case, "explode", [taken], {"col": "x", "position": True})
    assert names(case, numbered) == ["x", "x_item_2", "x_item"] and table(case, numbered) == [("a", 1, "keep"), ("b", 2, "keep")]


def test_one_row_per_item_saved_before_the_options_still_builds(case, orders):
    made = nodes.add_node(case, "explode", [orders], {"col": "tags", "by": ","})
    before = table(case, made)

    def as_it_was(recipe: dict) -> None:
        recipe["nodes"][made]["params"] = {"col": "tags", "by": ","}

    case.commit("as saved by an older version", as_it_was)
    assert table(case, made) == before and len(before) == 24 + 4
    assert nodes.describe(case.recipe["nodes"][made], case.recipe, case.files) == 'Explode tags by ","'


def test_settings_of_one_row_per_item_are_checked(case, orders):
    for params, message in [
        ({"col": "doc", "how": "xml"}, "not a kind of list"),
        ({"col": "doc", "position": "yes"}, "switched on or off"),
        ({"col": "doc", "how": "json", "by": ""}, "what separates the items"),
    ]:
        with pytest.raises(UserError, match=message):
            nodes.clean_params(case, case.recipe, "explode", [orders], params)
    assert nodes.clean_params(case, case.recipe, "explode", [orders], {"col": "doc", "how": "json"})[1] == {"col": "doc", "by": ",", "how": "json", "position": False}


def test_the_catalog_offers_all_of_it(client):
    body = client.get("/api/catalog").json()
    step = next(entry for entry in body["steps"] if entry["op"] == "json_fields")
    assert (step["label"], step["group"], step["sentence"]) == ("Extract JSON", "Columns", "JSON fields as columns.")
    assert [(f["name"], f["kind"], f["label"]) for f in step["fields"]] == [
        ("col", "col", "Column"), ("fields", "map", "Fields"), ("prefix", "text", "Prefix"), ("sep", "text", "Separator"),
    ]
    assert step["fields"][2]["optional"] is True and step["fields"][3]["default"] == "_"
    assert {"parse json", "extract struct fields", "flatten struct", "array elements to columns", "json_normalize"} <= set(step["synonyms"])
    explode = next(entry for entry in body["nodes"] if entry["kind"] == "explode")
    fields = {f["name"]: f for f in explode["fields"]}
    assert list(fields) == ["col", "how", "by", "position"]
    assert fields["how"]["options"] == [{"value": "text", "label": "Delimited text"}, {"value": "json", "label": "JSON array"}]
    assert fields["how"]["default"] == "text" and fields["by"]["when"] == {"how": "text"} and fields["position"] == {"name": "position", "kind": "bool", "label": "With position", "default": False}
    assert {"explode array", "explode array with position", "posexplode"} <= set(explode["synonyms"])
    moved = catalog.moved(catalog.step("json_fields"), {"col": "doc", "fields": {"doc": "doc"}}, [{"doc": "body"}])
    assert moved == {"col": "body", "fields": {"doc": "doc"}}  # the paths and the new names are not column names
