"""The routes of combining tables: previews that read an input as it leaves a step (the open
defect of the boards), the new kinds and options over HTTP, splitting in two, rows typed by hand,
and the catalog entries that let the page draw them."""

from __future__ import annotations

import pytest

from app import catalog, joins, nodes, steps
from tests.helpers import add_step, add_table, table
from tests.verification.parity.test_combine_kit import ORDER_COLUMNS, ORDERS, RATES, joined, key, rows_of, tables  # noqa: F401

CUST = [{"left": "cust", "right": "cust"}]


def ok(answer) -> dict:
    assert answer.status_code == 200, answer.text
    return answer.json()


@pytest.fixture
def base(case) -> str:
    return f"/api/cases/{case.id}"


# ---------------------------------------------------------------- inputs written {"table", "at"}


@pytest.fixture
def cut(case, tables) -> tuple[str, str, list[dict]]:  # noqa: F811
    """orders with two steps: keep the rows with a customer, then keep amt > 25. -> (first step id, second, rows after the first)"""
    orders = tables[0]
    filled = add_step(case, orders, "filter", where={"col": "cust", "op": "not_blank"})
    big = add_step(case, orders, "filter", where={"col": "amt", "op": ">", "value": 25})
    after_first = [order for order in ORDERS if key(order["cust"]) is not None]
    return filled, big, after_first


def test_a_table_preview_reads_an_input_at_a_step(case, client, base, tables, cut):  # noqa: F811
    orders, (filled, big, after_first) = tables[0], cut
    ask = {"kind": "group", "params": {"by": [{"col": "cust"}], "aggs": [{"agg": "count", "name": "rows"}]}}
    counts: dict[str, int] = {}
    for order in after_first:
        counts[order["cust"]] = counts.get(order["cust"], 0) + 1
    at_first = ok(client.post(f"{base}/nodes/preview", json={**ask, "inputs": [{"table": orders, "at": filled}]}))
    assert at_first["ok"] and {row[1]: row[2] for row in at_first["rows"]} == counts
    whole = ok(client.post(f"{base}/nodes/preview", json={**ask, "inputs": [orders]}))
    at_end = ok(client.post(f"{base}/nodes/preview", json={**ask, "inputs": [{"table": orders, "at": big}]}))
    assert whole["rows"] == at_end["rows"] and sum(row[2] for row in whole["rows"]) == sum(1 for o in after_first if (o["amt"] or 0) > 25)
    at_start = ok(client.post(f"{base}/nodes/preview", json={**ask, "inputs": [{"table": orders, "at": "start"}]}))
    assert sum(row[2] for row in at_start["rows"]) == len(ORDERS)
    made = ok(client.post(f"{base}/nodes", json={**ask, "inputs": [{"table": orders, "at": filled}]}))["id"]
    assert [list(row) for row in table(case, made)] == [row[1:] for row in at_first["rows"]]  # the preview is the table


def test_a_join_preview_reads_either_side_at_a_step(case, client, base, tables, cut):  # noqa: F811
    (orders, rates), (filled, _, after_first) = tables, cut
    ask = {"right": rates, "on": CUST, "how": "left", "take": ["tag"]}
    matched = [o for o in after_first if any(key(rate["cust"]) == key(o["cust"]) for rate in RATES)]
    at_first = ok(client.post(f"{base}/join/preview", json={**ask, "left": {"table": orders, "at": filled}}))
    assert at_first["left"]["rows"] == len(after_first) and at_first["left"]["matched_rows"] == len(matched)
    at_start = ok(client.post(f"{base}/join/preview", json={**ask, "left": {"table": orders, "at": "start"}}))
    assert at_start["left"]["rows"] == len(ORDERS) and at_start["result_rows"] == len(joined("left", [("cust", "=", "cust")]))
    assert [row[1:] for row in at_start["sample"]] == [list(map(_shown, row)) for row in rows_of(joined("left", [("cust", "=", "cust")]), ["tag"])[:20]]
    keep = add_step(case, rates, "filter", where={"col": "cust", "op": "=", "value": "acme"})
    add_step(case, rates, "filter", where={"col": "cust", "op": "=", "value": "nobody"})
    swapped = ok(client.post(f"{base}/join/preview", json={"left": orders, "right": {"table": rates, "at": keep}, "on": CUST, "how": "inner"}))
    assert swapped["right"]["rows"] == sum(1 for rate in RATES if rate["cust"] == "acme") > 0
    pairs = ok(client.post(f"{base}/join/suggest", json={"left": {"table": orders, "at": "start"}, "right": rates}))["pairs"]
    assert isinstance(pairs, list)


def _shown(value):
    """A cell before the types are set: the text the file holds."""
    return None if value is None else value.isoformat() if hasattr(value, "isoformat") else str(value)


def test_inputs_that_cannot_be_read_are_refused_in_plain_words(client, base, tables):  # noqa: F811
    orders, rates = tables
    group = {"kind": "group", "params": {"by": [], "aggs": [{"agg": "count", "name": "rows"}]}}
    gone = client.post(f"{base}/nodes/preview", json={**group, "inputs": [{"table": orders, "at": "s999"}]}).json()
    assert gone["ok"] is False and gone["error"]["message"] == "That step is no longer in orders."
    odd = client.post(f"{base}/nodes/preview", json={**group, "inputs": [{"table": orders, "step": "s1"}]}).json()
    assert odd["ok"] is False and odd["error"]["message"].startswith("An input names a table id")
    missing = client.post(f"{base}/join/preview", json={"left": {"table": "n99"}, "right": rates, "on": CUST})
    assert missing.status_code == 400 and missing.json()["error"]["message"] == "Pick tables that exist in this EDA."
    sql = client.post(f"{base}/nodes/preview", json={"kind": "sql", "inputs": [{"table": orders, "at": "start"}], "params": {"sql": "select 1 as a"}}).json()
    assert sql["ok"] is False and sql["error"]["message"] == "SQL reads whole tables."  # as POST nodes answers


# ---------------------------------------------------------------- the new kinds and actions over HTTP


def test_the_new_kinds_are_made_and_previewed_like_any_table(case, client, base, tables):  # noqa: F811
    orders, rates = tables
    days = {"kind": "sequence", "inputs": [], "params": {"what": "dates", "from": "2026-01-01", "to": "2026-01-10", "step": 3, "unit": "day"}}
    seen = ok(client.post(f"{base}/nodes/preview", json=days))
    assert seen["ok"] and [row[1] for row in seen["rows"]] == ["2026-01-01", "2026-01-04", "2026-01-07", "2026-01-10"] and seen["total"] == 4
    made = ok(client.post(f"{base}/nodes", json=days))
    assert made["nodes"][made["id"]]["rows"] == 4 and made["recipe"]["nodes"][made["id"]]["name"] == "dates"
    blank = ok(client.post(f"{base}/nodes", json={"kind": "blank", "inputs": [], "params": {"columns": ["name", "qty"]}, "name": "typed"}))
    assert blank["nodes"][blank["id"]]["rows"] == 0 and [c["name"] for c in blank["nodes"][blank["id"]]["columns"]] == ["name", "qty"]
    cross = ok(client.post(f"{base}/nodes", json={"kind": "join", "inputs": [orders, rates], "params": {"how": "cross", "take": ["tag"]}}))
    assert cross["nodes"][cross["id"]]["rows"] == len(ORDERS) * len(RATES)
    wrong = client.post(f"{base}/nodes", json={"kind": "sequence", "inputs": [], "params": {"from": 1, "to": 5, "step": 0}})
    assert wrong.status_code == 400 and wrong.json()["error"]["message"] == "The step cannot be 0."
    bad = client.post(f"{base}/nodes/preview", json={"kind": "sequence", "inputs": [], "params": {"from": 1, "to": 5, "step": 0}}).json()
    assert bad["ok"] is False and bad["error"]["message"] == "The step cannot be 0."


def test_rows_are_typed_into_a_table_over_http(case, client, base):
    nid = ok(client.post(f"{base}/nodes", json={"kind": "blank", "inputs": [], "params": {"columns": ["name", "qty"]}}))["id"]
    first = ok(client.post(f"{base}/nodes/{nid}/add-rows", json={"rows": [["bolt", "3"], ["nut", None]]}))
    second = ok(client.post(f"{base}/nodes/{nid}/add-rows", json={"rows": [{"name": "gear"}]}))
    assert first["step_id"] == second["step_id"] and second["nodes"][nid]["rows"] == 3
    assert table(case, nid) == [("bolt", "3"), ("nut", None), ("gear", None)]
    assert second["nodes"][nid]["sentences"][first["step_id"]] == "Insert 3 rows"
    generic = ok(client.post(f"{base}/nodes/{nid}/steps", json={"op": "add_rows", "params": {"rows": [["pin", "9"]]}, "at": 0}))
    assert generic["nodes"][nid]["rows"] == 4
    refused = client.post(f"{base}/nodes/{nid}/add-rows", json={"rows": [["a", "b", "c"]]})
    assert refused.status_code == 400 and "more cells than" in refused.json()["error"]["message"]
    assert client.post(f"{base}/nodes/{nid}/add-rows", json={}).status_code == 400
    assert client.post(f"{base}/nodes/n99/add-rows", json={"rows": [["a"]]}).status_code == 404
    assert ok(client.post(f"{base}/undo"))["nodes"][nid]["rows"] == 3


def test_a_table_is_split_in_two_over_http(case, client, base, tables):  # noqa: F811
    orders = tables[0]
    where = {"col": "amt", "op": "<=", "value": 10}
    answer = ok(client.post(f"{base}/nodes/{orders}/branch", json={"where": where}))
    yes, no = answer["ids"]
    small = [order["id"] for order in ORDERS if order["amt"] is not None and order["amt"] <= 10]
    assert [row[0] for row in table(case, yes)] == small and answer["nodes"][yes]["rows"] == len(small)
    assert answer["nodes"][no]["rows"] == len(ORDERS) - len(small)
    assert [answer["recipe"]["nodes"][made]["name"] for made in (yes, no)] == ["orders_yes", "orders_no"]
    assert answer["history"]["undo_label"] == "Split orders in two"
    undone = ok(client.post(f"{base}/undo"))
    assert yes not in undone["recipe"]["nodes"] and no not in undone["recipe"]["nodes"]
    step = add_step(case, orders, "filter", where={"col": "amt", "op": "not_blank"})
    at = ok(client.post(f"{base}/nodes/{orders}/branch", json={"where": where, "at": step}))
    assert at["recipe"]["nodes"][at["ids"][0]]["at"] == [step]
    assert at["nodes"][at["ids"][1]]["rows"] == sum(1 for order in ORDERS if order["amt"] is not None) - len(small)
    for body in ({}, {"where": {"col": "nope", "op": "=", "value": 1}}, {"where": where, "at": "s999"}):
        assert client.post(f"{base}/nodes/{orders}/branch", json=body).status_code == 400
    assert client.post(f"{base}/nodes/n99/branch", json={"where": where}).status_code == 404


# ---------------------------------------------------------------- the catalog draws them


def node_entry(kind: str) -> dict:
    return next(entry for entry in catalog.catalog()["nodes"] if entry["kind"] == kind)


def field(entry: dict, name: str) -> dict:
    return next(f for f in entry["fields"] if f["name"] == name)


def test_the_catalog_lists_every_option_with_plain_labels(client):
    served = ok(client.get("/api/catalog"))
    join = next(entry for entry in served["nodes"] if entry["kind"] == "join")
    assert [option["value"] for option in field(join, "how")["options"]] == list(joins.HOWS) == list(nodes.JOIN_HOW)
    labels = {option["value"]: option["label"] for option in field(join, "how")["options"]}
    assert (labels["right"], labels["left_match"], labels["cross"]) == ("Right join", "Left semi join", "Cross join")
    assert [op["value"] for op in field(join, "on")["ops"]] == list(joins.PAIR_OPS)
    assert {op["value"]: op["label"] for op in field(join, "on")["ops"]}["nearest_before"] == "As-of"
    assert [option["value"] for option in field(join, "one")["options"]] == list(joins.ONES) and field(join, "one")["default"] == "all"
    assert field(join, "prefix") == {"name": "prefix", "kind": "text", "label": "Prefix", "optional": True}
    stack = next(entry for entry in served["nodes"] if entry["kind"] == "append")
    assert [option["value"] for option in field(stack, "columns")["options"]] == list(nodes.STACK_COLUMNS)
    assert field(stack, "label") == {"name": "label", "kind": "bool", "label": "Source column", "default": True}
    for kind, label in (("lookup", "Map from table"), ("sequence", "Generate series"), ("blank", "Empty table"), ("branch", "Branch")):
        entry = next(entry for entry in served["nodes"] if entry["kind"] == kind)
        assert entry["label"] == label and entry["group"] == "Combine"
    lookup = node_entry("lookup")
    assert [(f["name"], f["kind"], f.get("input", 0)) for f in lookup["fields"]] == [
        ("cols", "cols", 0), ("key", "col", 1), ("value", "col", 1), ("default", "text", 0), ("match", "choice", 0),
    ]  # fmt: skip
    rows = next(entry for entry in served["steps"] if entry["op"] == "add_rows")
    assert rows["by_hand"] is True and rows["fields"] == [{"name": "rows", "kind": "rows", "label": "Rows"}] and "add_rows" in steps.OPS


@pytest.mark.parametrize(
    "typed, wanted",
    [
        ("mapping join", "lookup"), ("lookup table", "lookup"), ("crosswalk", "lookup"), ("range", "sequence"), ("date range", "sequence"),
        ("calendar table", "sequence"), ("manually entered table", "blank"), ("empty table", "blank"), ("split on condition", "branch"),
        ("insert row", "add_rows"), ("union", "append"), ("vlookup", "join"),
    ],
)  # fmt: skip
def test_the_names_other_tools_use_find_the_entry(typed, wanted):
    found = [entry.get("op") or entry["kind"] for entry in (*catalog.STEPS, *catalog.NODES) if typed in (entry["label"].lower(), *entry["synonyms"])]
    assert found == [wanted]


def test_a_rename_follows_into_a_join_with_operators(case, tables):  # noqa: F811
    orders, rates = tables
    on = [*CUST, {"left": "day", "right": "from", "op": "nearest_before"}]
    made = nodes.add_node(case, "join", [orders, rates], {"on": on, "take": ["tag"]})
    before = table(case, made)
    add_step(case, rates, "rename", map={"from": "starts", "tag": "label"})
    add_step(case, orders, "rename", map={"day": "ordered"})
    params = case.recipe["nodes"][made]["params"]
    assert params["on"] == [*CUST, {"left": "ordered", "right": "starts", "op": "nearest_before"}] and params["take"] == ["label"]
    assert table(case, made) == before
