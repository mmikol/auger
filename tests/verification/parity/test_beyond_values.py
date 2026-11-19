"""Named values (app/values.py) and saved formulas (app/functions.py): {name} in formulas, filters
and step fields, a change that rebuilds exactly what uses it, undo, the routes. Expected numbers
are worked out here in plain Python from ORDERS."""

from __future__ import annotations

from datetime import date

import pytest

from app import cases, engine, functions, steps, values
from app.errors import NotFound, UserError
from tests.helpers import add_step, add_table, column, status, table

HEADER = ["id", "region", "units", "price", "day"]
ORDERS = [
    (1, "EU", 3, 10.0, date(2026, 1, 5)),
    (2, "US", 5, 20.0, date(2026, 2, 10)),
    (3, "EU", 2, 7.5, date(2026, 3, 15)),
    (4, "APAC", 8, 1.25, date(2026, 1, 20)),
    (5, "US", 1, 100.0, date(2026, 2, 28)),
    (6, None, 4, 2.0, date(2026, 3, 1)),
]
TYPES = {"id": "int", "units": "int", "price": "decimal", "day": "date"}


def orders(case, name="orders") -> str:
    rows = [[str(item) if item is not None else None for item in row] for row in ORDERS]
    return add_table(case, name, HEADER, rows, types=TYPES)


@pytest.fixture
def builds(monkeypatch) -> list[str]:
    built: list[str] = []
    real = engine._materialize

    def counting(case, cur, state, node, node_hash, inputs):
        built.append(node["name"])
        return real(case, cur, state, node, node_hash, inputs)

    monkeypatch.setattr(engine, "_materialize", counting)
    return built


def floats(found: list) -> list[float]:
    return [round(float(item), 6) for item in found]


# ---------------------------------------------------------------- values in formulas


def test_a_value_in_a_formula_and_a_change_rebuilds_only_what_uses_it(case, builds):
    a, b = orders(case, "a"), orders(case, "b")
    values.set_value(case, "tax", "number", 0.2)
    add_step(case, a, "formula", name="gross", expr="units * price * (1 + {tax})")
    add_step(case, b, "formula", name="double", expr="units * 2")
    assert floats(column(case, a, "gross")) == [round(u * p * 1.2, 6) for _, _, u, p, _ in ORDERS]
    assert case.recipe["nodes"][a]["steps"][-1]["params"]["expr"] == "units * price * (1 + {tax})"  # the recipe keeps the name
    before = engine.hashes(case)
    column(case, b, "double")
    del builds[:]
    values.set_value(case, "tax", "number", "0.5")  # typed as text, read as a number
    after = engine.hashes(case)
    assert after[a] != before[a] and after[b] == before[b]
    assert floats(column(case, a, "gross")) == [round(u * p * 1.5, 6) for _, _, u, p, _ in ORDERS]
    assert column(case, b, "double") == [u * 2 for _, _, u, _, _ in ORDERS]
    assert builds == ["a"]
    assert case.undo() == "Changed the value tax" and engine.hashes(case) == before
    del builds[:]
    assert floats(column(case, a, "gross")) == [round(u * p * 1.2, 6) for _, _, u, p, _ in ORDERS] and builds == []  # still stored
    assert case.redo() == "Changed the value tax" and case.recipe["values"] == {"tax": {"kind": "number", "value": 0.5}}


def test_a_value_nobody_uses_changes_no_hash(case):
    a = orders(case, "a")
    add_step(case, a, "formula", name="double", expr="units * 2")
    before = engine.hashes(case)
    values.set_value(case, "tax", "number", 0.2)
    values.set_value(case, "label", "text", "{tax} is not a value here")
    assert engine.hashes(case) == before


def test_every_kind_of_value_in_sql(case):
    a = orders(case)
    values.set_value(case, "regions", "list", ["EU", "US"])
    values.set_value(case, "start", "date", "2026-02-01")
    values.set_value(case, "measure", "column", "units")
    values.set_value(case, "word", "text", "it's")
    add_step(case, a, "formula", name="in_list", expr="region IN {regions}")
    add_step(case, a, "formula", name="late", expr="day >= {start}")
    add_step(case, a, "formula", name="twice", expr="{measure} * 2")
    add_step(case, a, "formula", name="said", expr="{word} || ' {word}'")  # inside quotes it is plain text
    assert status(case, a)["status"] == "ok"
    assert column(case, a, "in_list") == [None if region is None else region in ("EU", "US") for _, region, *_ in ORDERS]
    assert column(case, a, "late") == [day >= date(2026, 2, 1) for *_, day in ORDERS]
    assert column(case, a, "twice") == [units * 2 for _, _, units, _, _ in ORDERS]
    assert set(column(case, a, "said")) == {"it's {word}"}
    assert [values.as_sql(entry) for entry in case.recipe["values"].values()] == ["('EU', 'US')", "DATE '2026-02-01'", '"units"', "'it''s'"]


def test_values_in_filters_and_step_fields(case):
    a = orders(case)
    values.set_value(case, "min_units", "number", 3)
    values.set_value(case, "regions", "list", ["EU", "US"])
    values.set_value(case, "by", "column", "price")
    values.set_value(case, "top", "number", 2)
    add_step(case, a, "filter", where={"all": [{"col": "units", "op": ">=", "value": "{min_units}"}, {"col": "region", "op": "in", "value": {"named": "regions"}}]})
    kept = [row for row in ORDERS if row[2] >= 3 and row[1] in ("EU", "US")]
    assert column(case, a, "id") == [row[0] for row in kept]
    add_step(case, a, "sort", by=[{"col": "{by}", "dir": "desc"}])
    assert column(case, a, "id") == [row[0] for row in sorted(kept, key=lambda row: -row[3])]
    add_step(case, a, "filter", where={"sql": "units > {min_units}"})
    assert column(case, a, "id") == [row[0] for row in sorted(kept, key=lambda row: -row[3]) if row[2] > 3]
    values.set_value(case, "min_units", "number", 1)  # one change, both filters move
    wide = sorted((row for row in ORDERS if row[2] >= 1 and row[1] in ("EU", "US")), key=lambda row: -row[3])
    assert column(case, a, "id") == [row[0] for row in wide if row[2] > 1]
    listed = values.listing(case.recipe)
    assert [entry["name"] for entry in listed] == ["min_units", "regions", "by", "top"]
    used = {entry["name"]: [(place["table"], place["step"]) for place in entry["used"]] for entry in listed}
    ids = [step["id"] for step in case.recipe["nodes"][a]["steps"]]
    assert used == {"min_units": [("orders", ids[1]), ("orders", ids[3])], "regions": [("orders", ids[1])], "by": [("orders", ids[2])], "top": []}


def test_a_preview_reads_values_and_a_missing_one_is_named(case):
    a = orders(case)
    values.set_value(case, "tax", "number", 0.1)
    found = engine.preview(case, a, "filter", {"where": {"sql": "price * (1 + {tax}) > 20"}})
    assert found["ok"] and found["rows_after"] == sum(price * 1.1 > 20 for *_, price, _ in ORDERS)
    wrong = engine.preview(case, a, "formula", {"name": "x", "expr": "price * {taxx}"})
    assert not wrong["ok"] and wrong["error"].startswith('There is no value called "taxx".')
    with pytest.raises(UserError, match='no value called "taxx"'):
        add_step(case, a, "formula", name="x", expr="price * {taxx}")
    with pytest.raises(UserError, match='no value called "nope"'):
        add_step(case, a, "filter", where={"col": "units", "op": ">", "value": {"named": "nope"}})
    assert len(case.recipe["nodes"][a]["steps"]) == 1  # only the types


def test_a_value_that_stops_fitting_shows_on_the_table_not_on_the_change(case):
    a = orders(case)
    values.set_value(case, "by", "column", "price")
    add_step(case, a, "formula", name="more", expr="{by} + 1")
    values.set_value(case, "by", "column", "no such column")
    found = status(case, a)
    assert found["status"] == "error" and "no such column" in found["error"]["message"]
    assert found["rows"] == len(ORDERS)  # built up to the step before
    values.set_value(case, "by", "column", "units")
    assert column(case, a, "more") == [units + 1 for _, _, units, _, _ in ORDERS]


def test_kinds_are_checked(case):
    for kind, value in (("number", "abc"), ("number", True), ("date", "15/03/2026"), ("date", 5), ("list", "a,b"), ("list", [[1]]), ("column", ""), ("text", 3), ("sum", 1)):
        with pytest.raises(UserError):
            values.set_value(case, "v", kind, value)
    for name in ("", "2x", "a b", "a-b", "x" * 41, None):
        with pytest.raises(UserError):
            values.set_value(case, name, "number", 1)
    assert "values" not in case.recipe
    assert values.check("number", "1,250") == 1250 and values.check("number", " 2.5 ") == 2.5 and values.check("date", " 2026-03-15 ") == "2026-03-15"


def test_rename_and_delete(case):
    a = orders(case)
    values.set_value(case, "tax", "number", 0.2)
    add_step(case, a, "formula", name="gross", expr="price * (1 + {tax}) /* '{tax}' */")
    add_step(case, a, "filter", where={"col": "price", "op": ">", "value": "{tax}"})
    before = engine.hashes(case)
    with pytest.raises(UserError, match='"tax" is used in orders'):
        values.delete_value(case, "tax")
    assert values.set_value(case, "tax", "number", 0.2, new_name="vat") == "vat"
    listed = case.recipe["nodes"][a]["steps"]
    assert listed[1]["params"]["expr"] == "price * (1 + {vat}) /* '{tax}' */" and listed[2]["params"]["where"]["value"] == "{vat}"
    assert list(case.recipe["values"]) == ["vat"] and engine.hashes(case) == before  # same numbers: nothing to rebuild
    assert case.log()[-1]["label"] == "Renamed the value vat"
    with pytest.raises(NotFound):
        values.delete_value(case, "tax")
    steps.delete_step(case, a, listed[1]["id"])
    steps.delete_step(case, a, listed[2]["id"])
    values.delete_value(case, "vat")
    assert "values" not in case.recipe and case.undo() == "Removed the value vat" and case.recipe["values"] == {"vat": {"kind": "number", "value": 0.2}}


def test_fill_leaves_what_it_does_not_know_and_hands_back_the_same_object():
    known = {"n": {"kind": "number", "value": 3}, "c": {"kind": "column", "value": 'a "b"'}}
    params = {"expr": "x + 1", "where": {"col": "a", "op": "=", "value": "{m}"}, "name": "{ n }"}
    assert values.fill(params, known) is params and values.fill(params, None) is params
    filled = values.fill({"expr": "{n} + {c} + {m} + '{n}' + \"{n}\"", "cols": ["{c}", "{n}", "x{n}"], "v": {"named": "n"}, "w": {"named": "m"}}, known)
    assert filled == {"expr": "3 + \"a \"\"b\"\"\" + {m} + '{n}' + \"{n}\"", "cols": ['a "b"', 3, "x{n}"], "v": 3, "w": {"named": "m"}}
    assert values.missing(filled) == "m" and values.missing(values.fill({"expr": "{n}"}, known)) is None
    assert values.names_in({"expr": "{a} + '{b}'", "x": {"named": "c"}, "y": "{d}"}) == {"a", "c"}


# ---------------------------------------------------------------- the routes


def test_the_value_routes(client):
    cid = client.post("/api/cases", json={"name": "Values"}).json()["case"]["id"]
    case = cases.get(cid)
    a = orders(case)
    base = f"/api/cases/{cid}"
    state = client.put(f"{base}/values/tax", json={"kind": "number", "value": 0.2}).json()
    assert state["name"] == "tax" and state["recipe"]["values"] == {"tax": {"kind": "number", "value": 0.2}} and state["history"]["undo_label"] == "Added the value tax"
    sid = client.post(f"{base}/nodes/{a}/steps", json={"op": "formula", "params": {"name": "gross", "expr": "price * (1 + {tax})"}}).json()["step_id"]
    assert client.get(f"{base}/values").json() == {"values": [{"name": "tax", "kind": "number", "value": 0.2, "used": [{"node": a, "table": "orders", "step": sid}]}]}
    stale = client.put(f"{base}/values/tax", json={"kind": "number", "value": 0.3}, headers={"X-Rev": str(state["rev"])})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale" and case.recipe["values"]["tax"]["value"] == 0.2
    fresh = client.put(f"{base}/values/tax", json={"kind": "number", "value": 0.3, "name": "vat"}, headers={"X-Rev": str(case.rev)})
    assert fresh.status_code == 200 and fresh.json()["name"] == "vat"
    rows = client.get(f"{base}/nodes/{a}/rows", params={"limit": 3}).json()
    assert [round(row[-1], 6) for row in rows["rows"]] == [round(price * 1.3, 6) for *_, price, _ in ORDERS[:3]]
    assert client.put(f"{base}/values/x", json={"kind": "date", "value": "soon"}).status_code == 400
    assert client.delete(f"{base}/values/vat").status_code == 400 and client.delete(f"{base}/values/nope").status_code == 404
    assert client.post(f"{base}/undo").json()["recipe"]["values"] == {"tax": {"kind": "number", "value": 0.2}}
    kinds = client.get("/api/catalog").json()["value_kinds"]
    assert [kind["value"] for kind in kinds] == list(values.KINDS) and [kind["label"] for kind in kinds] == list(values.KIND_LABELS.values())


# ---------------------------------------------------------------- saved formulas


def test_a_saved_formula_is_called_like_a_function_and_a_change_rebuilds_its_users(case, builds):
    a, b = orders(case, "a"), orders(case, "b")
    functions.set_function(case, "margin", ["sale", "cost"], "(sale - cost) / nullif(sale, 0)", "Margin")
    add_step(case, a, "formula", name="m", expr="margin(price, units)")
    add_step(case, b, "formula", name="double", expr="units * 2")
    assert floats(column(case, a, "m")) == [round((p - u) / p, 6) for _, _, u, p, _ in ORDERS]
    before = engine.hashes(case)
    column(case, b, "double")
    del builds[:]
    functions.set_function(case, "margin", ["sale", "cost"], "(sale - cost) / nullif(cost, 0)", "Markup")
    after = engine.hashes(case)
    assert after[a] != before[a] and after[b] == before[b]
    assert floats(column(case, a, "m")) == [round((p - u) / u, 6) for _, _, u, p, _ in ORDERS] and builds == ["a"]
    assert case.undo() == "Changed the formula margin"
    assert floats(column(case, a, "m")) == [round((p - u) / p, 6) for _, _, u, p, _ in ORDERS]
    assert case.recipe["functions"] == {"margin": {"args": ["sale", "cost"], "expr": "(sale - cost) / nullif(sale, 0)", "note": "Margin"}}


def test_saved_formulas_call_each_other_and_read_values(case):
    a = orders(case)
    values.set_value(case, "tax", "number", 0.25)
    functions.set_function(case, "gross", ["net"], "net * (1 + {tax})")
    functions.set_function(case, "total", ["n", "each"], "gross(n * each)")
    add_step(case, a, "formula", name="t", expr="total(units, price)")
    add_step(case, a, "filter", where={"sql": "total(units, price) > 30"})
    kept = [(u, p) for _, _, u, p, _ in ORDERS if u * p * 1.25 > 30]
    assert floats(column(case, a, "t")) == [round(u * p * 1.25, 6) for u, p in kept]
    values.set_value(case, "tax", "number", 0.0)  # two formulas away from the table
    kept = [(u, p) for _, _, u, p, _ in ORDERS if u * p > 30]
    assert floats(column(case, a, "t")) == [round(u * p, 6) for u, p in kept]
    listed = functions.listing(case.recipe)[len(functions.BUILTIN) :]
    assert listed == [
        {"name": "gross", "words": "gross", "insert": "gross(net)", "example": "gross(net)", "result": None, "group": "Saved", "args": ["net"], "expr": "net * (1 + {tax})", "note": ""},
        {"name": "total", "words": "total", "insert": "total(n, each)", "example": "total(n, each)", "result": None, "group": "Saved", "args": ["n", "each"], "expr": "gross(n * each)", "note": ""},
    ]
    with pytest.raises(UserError, match='"gross" is used in orders, the formula total'):
        functions.delete_function(case, "gross")
    with pytest.raises(UserError, match='"total" is used in orders'):
        functions.delete_function(case, "total")
    with pytest.raises(UserError, match='"tax" is used in the formula gross'):
        values.delete_value(case, "tax")


def test_a_saved_formula_is_checked_like_any_formula(case):
    orders(case)
    bad = [
        ("margin", ["a"], "a +", None),  # not an expression
        ("margin", ["a"], "a; DROP TABLE x", None),
        ("margin", ["a"], "(SELECT max(units) FROM orders)", "reads the table"),
        ("margin", ["a"], "a * price", None),  # a column is not an argument
        ("margin", ["a"], "nosuchfunction(a)", None),
        ("margin", ["a"], "a * {nope}", 'no value called "nope"'),
        ("round", ["a"], "a + 1", "already the name of a function"),
        ("Margin", ["a"], "a", "small letters"),
        ("margin", ["a", "a"], "a", "same name"),
        ("margin", ["1a"], "1", "arguments"),
        ("margin", ["a"], "margin(a)", None),  # calls itself
    ]
    for name, args, expr, said in bad:
        with pytest.raises(UserError, match=said):
            functions.set_function(case, name, args, expr)
    assert "functions" not in case.recipe and case.history_info()["undo_label"].startswith("orders")
    assert functions.set_function(case, "margin", ["a"], "a + 1") == "margin"
    with case.db() as cur:
        assert functions._stored(cur) == ["margin"]


def test_macros_follow_the_recipe_after_undo_and_a_restart(case, data_dir):
    a = orders(case)
    functions.set_function(case, "plus", ["a"], "a + 1")
    add_step(case, a, "formula", name="p", expr="plus(units)")
    assert column(case, a, "p") == [u + 1 for _, _, u, _, _ in ORDERS]
    case.undo(), case.undo()
    assert "functions" not in case.recipe
    found = engine.preview(case, a, "formula", {"name": "p", "expr": "plus(units)"})
    assert not found["ok"]  # the formula is gone with the undo
    case.redo(), case.redo()
    cid = case.id
    cases.close_all()
    again = cases.get(cid)
    functions.set_function(again, "plus", ["a"], "a + 10")
    assert column(again, a, "p") == [u + 10 for _, _, u, _, _ in ORDERS]
    functions.delete_function(again, "plus") if not functions.users(again.recipe, "plus") else None
    assert functions.users(again.recipe, "plus") == ["orders"]


def test_the_formula_routes(client):
    cid = client.post("/api/cases", json={"name": "Formulas"}).json()["case"]["id"]
    a = orders(cases.get(cid))
    base = f"/api/cases/{cid}"
    state = client.put(f"{base}/functions/margin", json={"args": ["sale", "cost"], "expr": "(sale - cost) / sale", "note": "Margin"}).json()
    assert state["name"] == "margin" and state["recipe"]["functions"]["margin"]["args"] == ["sale", "cost"]
    listed = client.get(f"{base}/functions").json()["functions"]
    assert len(listed) == len(functions.BUILTIN) + 1 and listed[-1]["insert"] == "margin(sale, cost)" and listed[-1]["words"] == "Margin"
    assert len(client.get("/api/functions").json()["functions"]) == len(functions.BUILTIN)
    made = client.post(f"{base}/nodes/{a}/steps", json={"op": "formula", "params": {"name": "m", "expr": "margin(price, 1)"}})
    assert made.status_code == 200
    refused = client.put(f"{base}/functions/margin", json={"args": ["sale"], "expr": "sale +"})
    assert refused.status_code == 400 and cases.get(cid).recipe["functions"]["margin"]["expr"] == "(sale - cost) / sale"
    rows = client.get(f"{base}/nodes/{a}/rows", params={"limit": 2}).json()["rows"]
    assert [round(row[-1], 6) for row in rows] == [round((p - 1) / p, 6) for *_, p, _ in ORDERS[:2]]  # the refused change left the macro alone
    assert client.delete(f"{base}/functions/margin").status_code == 400 and client.delete(f"{base}/functions/nope").status_code == 404
    stale = client.put(f"{base}/functions/other", json={"args": [], "expr": "1"}, headers={"X-Rev": "0"})
    assert stale.status_code == 409
