"""The join with all its options (J1-J6): the rows of the built table against two loops in plain
Python, the preview's row counts against the built table, and recipes saved before the options."""

from __future__ import annotations

import pytest

from app import engine, joins, nodes
from app.errors import UserError
from tests.helpers import add_table, names, rids, status, table
from tests.verification.parity.test_combine_kit import ORDER_COLUMNS, ORDERS, RATES, joined, key, matches, rows_of, tables  # noqa: F401

CUST = [{"left": "cust", "right": "cust"}]
BAND = [*CUST, {"left": "day", "right": "from", "op": ">="}, {"left": "day", "right": "to", "op": "<="}]
BAND_PY = [("cust", "=", "cust"), ("day", ">=", "from"), ("day", "<=", "to")]
TAKE = ["rate", "tag"]


def build(case, tables, **params) -> str:  # noqa: F811
    return nodes.add_node(case, "join", list(tables), {"take": TAKE, **params})


# ---------------------------------------------------------------- J1: right, has a match


@pytest.mark.parametrize("how", ["left", "inner", "full", "right", "left_only", "left_match"])
@pytest.mark.parametrize("loose", [False, True])
def test_every_way_to_keep_rows_gives_the_rows_two_loops_give(case, tables, how, loose):  # noqa: F811
    nid = build(case, tables, on=CUST, how=how, match="loose" if loose else "exact")
    found = joined(how, [("cust", "=", "cust")], loose=loose)
    take = [] if how in ("left_only", "left_match") else (["cust", *TAKE] if how in ("full", "right") else TAKE)
    if how in ("full", "right"):  # the key of the second table comes along, under a name of its own
        nid = nodes.add_node(case, "join", list(tables), {"on": CUST, "how": how, "match": "loose" if loose else "exact", "take": take})
        assert names(case, nid) == [*ORDER_COLUMNS, "cust (rates)", "rate", "tag"]
    assert table(case, nid) == rows_of(found, take)
    assert len(set(rids(case, nid))) == len(found)  # every row has an identity of its own


def test_has_a_match_repeats_no_row_and_adds_no_column(case, tables):  # noqa: F811
    nid = build(case, tables, on=CUST, how="left_match")
    kept = [order for order in ORDERS if any(key(order["cust"]) == key(rate["cust"]) for rate in RATES if key(rate["cust"]))]
    assert names(case, nid) == ORDER_COLUMNS and [row[0] for row in table(case, nid)] == [order["id"] for order in kept]
    other = build(case, tables, on=CUST, how="left_only")
    assert sorted(row[0] for row in table(case, nid) + table(case, other)) == sorted(order["id"] for order in ORDERS)


# ---------------------------------------------------------------- J2: every combination


def test_every_combination(case, tables):  # noqa: F811
    nid = build(case, tables, how="cross")
    assert table(case, nid) == rows_of(joined("cross", []), TAKE) and status(case, nid)["rows"] == len(ORDERS) * len(RATES) == 1040
    assert case.recipe["nodes"][nid]["params"]["on"] == []
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files) == "Cross join rates"


def test_every_combination_is_refused_above_the_row_limit(case, tables, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.ops_combine.CROSS_MAX", 1039)
    with pytest.raises(UserError) as caught:
        build(case, tables, how="cross")
    assert "1,040 rows" in caught.value.message and "1,039" in caught.value.message
    monkeypatch.setattr("app.ops_combine.CROSS_MAX", 1040)
    assert status(case, build(case, tables, how="cross"))["rows"] == 1040
    assert joins.CROSS_MAX == 5_000_000


# ---------------------------------------------------------------- J3: one match per row


@pytest.mark.parametrize("how", ["left", "inner", "full", "right"])
@pytest.mark.parametrize("one", ["first", "last"])
def test_one_match_per_row(case, tables, how, one):  # noqa: F811
    take = ["cust", *TAKE] if how in ("full", "right") else TAKE
    nid = nodes.add_node(case, "join", list(tables), {"on": CUST, "how": how, "one": one, "take": take})
    found = joined(how, [("cust", "=", "cust")], one=one)
    assert table(case, nid) == rows_of(found, take)
    lefts = [i for i, _ in found if i is not None]
    assert len(lefts) == len(set(lefts))  # no row of the first table comes out twice
    if how == "left":
        assert status(case, nid)["rows"] == len(ORDERS) and "grew" not in status(case, nid)


def test_one_match_is_the_same_with_pairs_that_compare_sizes(case, tables):  # noqa: F811
    for one in ("first", "last"):
        nid = build(case, tables, on=BAND, how="left", one=one)
        assert table(case, nid) == rows_of(joined("left", BAND_PY, one=one), TAKE)
    assert nodes.clean_params(case, case.recipe, "join", list(tables), {"on": CUST, "one": True})[1]["one"] == "first"


# ---------------------------------------------------------------- J4: pair operators


@pytest.mark.parametrize("how", ["left", "inner", "full", "right", "left_only", "left_match"])
def test_a_range_join_gives_the_rows_two_loops_give(case, tables, how):  # noqa: F811
    nid = build(case, tables, on=BAND, how=how)
    take = [] if how in ("left_only", "left_match") else TAKE
    found = joined(how, BAND_PY)
    assert table(case, nid) == rows_of(found, take)
    assert 0 < len(matches(BAND_PY)) < len(matches([("cust", "=", "cust")]))  # the dates do narrow the match


@pytest.mark.parametrize("op", ["<", "<=", ">", ">="])
def test_each_operator_alone_compares_the_values_themselves(case, tables, op):  # noqa: F811
    nid = build(case, tables, on=[{"left": "day", "right": "from", "op": op}], how="inner")
    assert table(case, nid) == rows_of(joined("inner", [("day", op, "from")]), TAKE)
    nid = build(case, tables, on=[{"left": "amt", "right": "rate", "op": op}], how="inner")  # whole number against decimal
    assert table(case, nid) == rows_of(joined("inner", [("amt", op, "rate")]), TAKE)


def test_the_right_column_of_a_size_pair_is_kept_and_an_equal_one_is_not(case, tables):  # noqa: F811
    nid = nodes.add_node(case, "join", list(tables), {"on": BAND, "how": "inner"})
    assert names(case, nid) == [*ORDER_COLUMNS, "from", "to", "rate", "tag"]


def test_pairs_that_cannot_be_compared_are_refused_in_plain_words(case, tables):  # noqa: F811
    with pytest.raises(UserError) as caught:
        build(case, tables, on=[{"left": "id", "right": "rate", "op": "<"}])
    assert caught.value.message.startswith('"id" and "rate" are different types')
    with pytest.raises(UserError):
        build(case, tables, on=[{"left": "cust", "right": "cust", "op": "about"}])
    with pytest.raises(UserError):
        build(case, tables, on=[])


# ---------------------------------------------------------------- J5: closest earlier

NEAREST = [*CUST, {"left": "day", "right": "from", "op": "nearest_before"}]


def nearest_py() -> dict[int, int]:
    best: dict[int, int] = {}
    for i, j in matches([("cust", "=", "cust"), ("day", ">=", "from")]):
        if i not in best or RATES[j]["from"] > RATES[best[i]]["from"]:
            best[i] = j
    return best


def test_closest_earlier_takes_the_latest_row_that_is_not_after(case, tables):  # noqa: F811
    best = nearest_py()
    assert len(best) >= 5 and any(len([1 for i, _ in matches([("cust", "=", "cust"), ("day", ">=", "from")]) if i == left]) > 1 for left in best)
    nid = build(case, tables, on=NEAREST, how="left")
    assert table(case, nid) == rows_of([(i, best.get(i)) for i in range(len(ORDERS))], TAKE)
    nid = build(case, tables, on=NEAREST, how="inner")
    assert table(case, nid) == rows_of(sorted(best.items()), TAKE)
    nid = build(case, tables, on=NEAREST, how="left_only")
    assert [row[0] for row in table(case, nid)] == [ORDERS[i]["id"] for i in range(len(ORDERS)) if i not in best]
    nid = build(case, tables, on=NEAREST, how="left_match")
    assert [row[0] for row in table(case, nid)] == [ORDERS[i]["id"] for i in sorted(best)]
    used = set(best.values())
    nid = build(case, tables, on=NEAREST, how="right")
    assert status(case, nid)["rows"] == len(best) + len(RATES) - len(used)


def test_closest_earlier_goes_with_equal_pairs_only(case, tables):  # noqa: F811
    for on in (
        [*NEAREST, {"left": "day", "right": "to", "op": "<="}],
        [*NEAREST, {"left": "amt", "right": "rate", "op": "nearest_before"}],
    ):
        with pytest.raises(UserError) as caught:
            build(case, tables, on=on)
        assert "Closest earlier" in caught.value.message


# ---------------------------------------------------------------- J6: name prefix


def test_a_prefix_goes_before_every_added_name(case, tables):  # noqa: F811
    nid = nodes.add_node(case, "join", list(tables), {"on": CUST, "how": "full", "prefix": "r_"})
    assert names(case, nid) == [*ORDER_COLUMNS, "r_cust", "r_from", "r_to", "r_rate", "r_tag"]
    nid = nodes.add_node(case, "join", list(tables), {"on": CUST, "prefix": "a"})  # "a" + "mt" is taken by the first table
    other = add_table(case, "more", ["cust", "mt"], [["acme", "1"]])
    nid = nodes.add_node(case, "join", [tables[0], other], {"on": CUST, "prefix": "a"})
    assert names(case, nid) == [*ORDER_COLUMNS, "amt (more)"]
    with pytest.raises(UserError):
        nodes.add_node(case, "join", list(tables), {"on": CUST, "prefix": "__x"})


# ---------------------------------------------------------------- the preview counts what the table has

CONFIGS = [
    {"on": CUST},
    {"on": CUST, "match": "loose"},
    {"on": CUST, "one": "first"},
    {"on": CUST, "one": "last", "match": "loose"},
    {"on": BAND},
    {"on": BAND, "one": "first"},
    {"on": NEAREST},
    {"on": [{"left": "day", "right": "from", "op": "<"}]},
]


@pytest.mark.parametrize("config", CONFIGS, ids=lambda config: "-".join(f"{len(config['on'])}{config.get('match', '')}{config.get('one', '')}".split()))
def test_the_preview_counts_the_rows_every_way_of_joining_gives(case, tables, client, config):  # noqa: F811
    left, right = tables
    built = {how: status(case, build(case, tables, how=how, **config))["rows"] for how in joins.HOWS}
    for how in joins.HOWS:
        answer = client.post(f"/api/cases/{case.id}/join/preview", json={"left": left, "right": right, "how": how, "take": TAKE, **config})
        assert answer.status_code == 200, answer.text
        body = answer.json()
        assert body["result_rows_by_how"] == built and body["result_rows"] == built[how]
        nid = build(case, tables, how=how, **config)
        assert [column["name"] for column in body["result_columns"]] == names(case, nid) == [c["name"] for c in body["sample_columns"]]
        assert body["one"] == config.get("one", "all") and len(body["sample"]) == min(20, built[how])


def test_the_preview_of_matched_and_unmatched_rows_is_what_two_loops_count(case, tables, client):  # noqa: F811
    left, right = tables
    for config, conds in (({"on": BAND}, BAND_PY), ({"on": CUST}, [("cust", "=", "cust")])):
        body = client.post(f"/api/cases/{case.id}/join/preview", json={"left": left, "right": right, **config}).json()
        found = matches(conds)
        assert body["left"]["matched_rows"] == len({i for i, _ in found}) and body["left"]["rows"] == len(ORDERS)
        assert body["right"]["matched_rows"] == len({j for _, j in found}) and body["right"]["rows"] == len(RATES)
        assert body["left"]["unmatched_rows"] == len(ORDERS) - len({i for i, _ in found})
        assert body.get("plain", False) is (config["on"] is BAND)


def test_one_match_keeps_the_totals_of_the_first_table(case, client):
    left = add_table(case, "sales", ["k", "units"], [["a", "5"], ["b", "7"], ["c", "1"]], types={"units": "int"})
    right = add_table(case, "info", ["k", "w"], [["a", "1"], ["a", "2"], ["b", "3"]], types={"w": "int"})
    ask = {"left": left, "right": right, "on": [{"left": "k", "right": "k"}], "how": "left"}
    plain = client.post(f"/api/cases/{case.id}/join/preview", json=ask).json()
    assert plain["result_rows"] == 4 and plain["totals"][0] == {"column": "units", "side": "left", "before": 13, "after": 18}
    assert plain["fix"] is not None
    once = client.post(f"/api/cases/{case.id}/join/preview", json={**ask, "one": "first"}).json()
    assert once["result_rows"] == 3 and once["totals"] == [] and once["fix"] is None
    assert not any("double-count" in note["message"] for note in once["warnings"])
    cross = client.post(f"/api/cases/{case.id}/join/preview", json={"left": left, "right": right, "how": "cross"}).json()
    assert cross["result_rows"] == 9 and cross["plain"] is True and cross["relationship"] == "many-to-many"
    assert [column["name"] for column in cross["result_columns"]] == ["k", "units", "k (info)", "w"]


# ---------------------------------------------------------------- recipes saved before the options


def test_a_join_saved_before_the_options_still_reads_and_builds_the_same(case, tables):  # noqa: F811
    nid = build(case, tables, on=CUST, how="left")
    before, old_hash = table(case, nid), engine.hashes(case)[nid]
    assert case.recipe["nodes"][nid]["params"] == {"how": "left", "on": CUST, "match": "exact", "take": TAKE, "one": "all", "prefix": None}

    def age(recipe: dict) -> None:
        recipe["nodes"][nid]["params"] = {"how": "left", "on": CUST, "ignore_case": False, "take": TAKE}

    case.commit("an old recipe", age)
    assert engine.hashes(case)[nid] != old_hash and status(case, nid)["status"] == "ok" and table(case, nid) == before
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files) == "Left join rates on cust"
    nodes.update_node(case, nid, {"params": {"how": "inner", "on": CUST, "ignore_case": True}})
    assert case.recipe["nodes"][nid]["params"]["match"] == "loose" and case.recipe["nodes"][nid]["params"]["one"] == "all"


def test_the_sentence_names_the_options(case, tables):  # noqa: F811
    nid = build(case, tables, on=NEAREST, how="right", match="loose")
    said = nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files)
    assert said == "Right join rates on cust and day as-of from, normalized keys"
    nid = build(case, tables, on=CUST, how="left", one="last")
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files).endswith(", last match")
