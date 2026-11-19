"""Join keys (SPEC 6 amendments, 13, 14): always compared as text through joins.key_sql, "exact" or
"loose", blank keys never match, and a recipe saved with the old ignore_case flag still reads."""

import pytest

from app import engine, joins, nodes
from app.errors import UserError
from tests.helpers import add_table, column, status, table

HOWS = ("left", "inner", "full", "left_only")


def join(case, left, right, on, **params) -> str:
    pairs = [{"left": a, "right": b} for a, b in on]
    return nodes.add_node(case, "join", [left, right], {"on": pairs, **params})


def say(case, nid) -> str:
    return nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files)


def ids(case, nid) -> list:
    """The left id and the right id of every row of a join, in display order."""
    return table(case, nid, "id", "rid")


@pytest.fixture
def orders(case) -> str:
    """Keys as text: one with leading zeros, one plain, one with spaces around it, three blank."""
    rows = [["a", "00123"], ["b", "123"], ["c", " 123 "], ["d", "456"], ["e", None], ["f", ""], ["g", "   "], ["h", "123.0"]]
    return add_table(case, "orders", ["id", "sku"], rows)


@pytest.fixture
def products(case) -> str:
    """Keys as whole numbers, one of them blank."""
    return add_table(case, "products", ["rid", "sku no"], [["p1", "123"], ["p2", "456"], ["p3", None], ["p4", "789"]], types={"sku no": "int"})


# ---------------------------------------------------------------- a number key against a text key


def test_a_number_key_matches_the_same_text_and_nothing_else(case, orders, products):
    nid = join(case, orders, products, [("sku", "sku no")])
    assert case.recipe["nodes"][nid]["params"]["match"] == "exact"
    # 123 is "123": not "00123", not " 123 " (exact means character for character), not "123.0"
    assert ids(case, nid) == [("a", None), ("b", "p1"), ("c", None), ("d", "p2"), ("e", None), ("f", None), ("g", None), ("h", None)]
    assert say(case, nid) == "Left join products on sku = sku no"


def test_the_number_side_can_be_the_left_one(case, orders, products):
    nid = join(case, products, orders, [("sku no", "sku")], how="inner")
    assert table(case, nid, "rid", "id") == [("p1", "b"), ("p2", "d")]


def test_loose_matching_ignores_spaces_and_a_trailing_point_zero_but_keeps_leading_zeros(case, orders, products):
    nid = join(case, orders, products, [("sku", "sku no")], match="loose")
    assert ids(case, nid) == [("a", None), ("b", "p1"), ("c", "p1"), ("d", "p2"), ("e", None), ("f", None), ("g", None), ("h", "p1")]


def test_a_decimal_key_and_a_whole_number_key_meet_only_under_loose(case):
    left = add_table(case, "l", ["id", "k"], [["a", "5"], ["b", "7.5"]], types={"k": "decimal"})
    right = add_table(case, "r", ["rid", "k"], [["x", "5"], ["y", "7"]], types={"k": "int"})
    exact = join(case, left, right, [("k", "k")])
    assert ids(case, exact) == [("a", None), ("b", None)]  # as text, 5.0 is not 5
    loose = join(case, left, right, [("k", "k")], match="loose")
    assert ids(case, loose) == [("a", "x"), ("b", None)]


def test_dates_and_yes_no_keys_compare_as_their_text(case):
    left = add_table(case, "l", ["id", "day", "ok"], [["a", "2026-03-09", "yes"], ["b", "2026-03-10", "no"]], types={"day": "date", "ok": "bool"})
    right = add_table(case, "r", ["rid", "day", "ok"], [["x", "2026-03-09", "true"], ["y", "3/10/2026", "false"]])
    by_day = join(case, left, right, [("day", "day")])
    assert ids(case, by_day) == [("a", "x"), ("b", None)]
    by_flag = join(case, left, right, [("ok", "ok")])
    assert ids(case, by_flag) == [("a", "x"), ("b", "y")]


# ---------------------------------------------------------------- loose and exact


@pytest.fixture
def places(case) -> tuple[str, str]:
    left = add_table(case, "shipments", ["id", "dc"], [["a", "Reno, NV"], ["b", "reno nv"], ["c", "RENO  NV "], ["d", "Reno-NV"], ["e", "Reno NV"], ["f", "Reno"], ["g", "Renonv."]])
    right = add_table(case, "sites", ["rid", "site"], [["x", "reno nv"], ["y", "Sparks NV"]])
    return left, right


def test_reno_nv_matches_under_loose_only(case, places):
    exact = join(case, *places, [("dc", "site")])
    assert ids(case, exact) == [("a", None), ("b", "x"), ("c", None), ("d", None), ("e", None), ("f", None), ("g", None)]
    loose = join(case, *places, [("dc", "site")], match="loose")
    assert ids(case, loose) == [("a", "x"), ("b", "x"), ("c", "x"), ("d", "x"), ("e", "x"), ("f", None), ("g", "x")]
    assert say(case, loose) == "Left join sites on dc = site, normalized keys"
    assert "ignoring" not in say(case, exact)


def test_what_is_equal_under_exact_is_equal_under_loose(case, places):
    exact = join(case, *places, [("dc", "site")], how="inner")
    loose = join(case, *places, [("dc", "site")], how="inner", match="loose")
    assert set(ids(case, exact)) <= set(ids(case, loose))


@pytest.mark.parametrize("match", joins.MATCHES)
def test_the_join_and_its_preview_agree_for_every_how(case, places, match):
    left, right = places
    sides = [{"name": case.recipe["nodes"][nid]["name"], "table": engine.ensure(case, nid), "columns": engine.columns(case, nid)} for nid in places]
    on = [{"left": "dc", "right": "site"}]
    for how in HOWS:
        nid = nodes.add_node(case, "join", [left, right], {"on": on, "how": how, "match": match})
        with case.db() as cur:
            promised = joins.preview(cur, sides[0], sides[1], on, how, match)
        assert status(case, nid)["rows"] == promised["result_rows"], (how, match)
        assert [c["name"] for c in status(case, nid)["columns"]] == [c["name"] for c in promised["result_columns"]], (how, match)


def test_the_join_uses_the_key_rule_of_the_joins_module(monkeypatch, case, places):
    """One definition: when the rule changes there, the join table changes with it."""
    monkeypatch.setattr(nodes, "key_sql", lambda col_sql, match: f"left(CAST({col_sql} AS VARCHAR), 1)")
    nid = join(case, *places, [("dc", "site")], how="inner")
    assert column(case, nid, "id") == ["b"]  # only "reno nv" starts with the same letter as a site: r


# ---------------------------------------------------------------- blank keys


@pytest.mark.parametrize("match", joins.MATCHES)
def test_blank_keys_match_nothing_under_every_how(case, match):
    blanks = [None, "", "   ", "\t"]
    left = add_table(case, "l", ["id", "k"], [[f"l{i}", key] for i, key in enumerate(blanks)] + [["l9", "k"]])
    right = add_table(case, "r", ["rid", "key"], [[f"r{i}", key] for i, key in enumerate(blanks)] + [["r9", "K" if match == "loose" else "k"]])
    on = [("k", "key")]
    assert ids(case, join(case, left, right, on, match=match)) == [("l0", None), ("l1", None), ("l2", None), ("l3", None), ("l9", "r9")]
    assert ids(case, join(case, left, right, on, match=match, how="inner")) == [("l9", "r9")]
    full = ids(case, join(case, left, right, on, match=match, how="full"))
    assert full == [("l0", None), ("l1", None), ("l2", None), ("l3", None), ("l9", "r9"), (None, "r0"), (None, "r1"), (None, "r2"), (None, "r3")]
    left_only = join(case, left, right, on, match=match, how="left_only")
    assert column(case, left_only, "id") == ["l0", "l1", "l2", "l3"]  # a blank key has no match, so its row is listed


def test_a_blank_in_one_of_two_keys_matches_nothing(case):
    left = add_table(case, "l", ["id", "a", "b"], [["1", "x", "y"], ["2", "x", None], ["3", None, "y"]])
    right = add_table(case, "r", ["rid", "a", "b"], [["p", "x", "y"], ["q", "x", None], ["s", None, None]])
    nid = join(case, left, right, [("a", "a"), ("b", "b")])
    assert ids(case, nid) == [("1", "p"), ("2", None), ("3", None)]


# ---------------------------------------------------------------- every how, awkward names


@pytest.mark.parametrize("match", joins.MATCHES)
def test_every_how_with_awkward_names(case, match):
    key, other = 'the "key"', "it's a sélect"
    left = add_table(case, "left table", ["id", key, "select"], [["a", "K1", "1"], ["b", "K2", "2"], ["c", "K2", "3"], ["d", "K9", "4"]])
    right = add_table(case, 'right "table"', ["rid", other, "select"], [["x", "K1", "10"], ["y", "K2", "20"], ["z", "K7", "30"]])
    on = [(key, other)]
    rows = {how: join(case, left, right, on, how=how, match=match) for how in HOWS}
    assert ids(case, rows["left"]) == [("a", "x"), ("b", "y"), ("c", "y"), ("d", None)]
    assert ids(case, rows["inner"]) == [("a", "x"), ("b", "y"), ("c", "y")]
    assert ids(case, rows["full"]) == [("a", "x"), ("b", "y"), ("c", "y"), ("d", None), (None, "z")]
    assert table(case, rows["left_only"], "id", key) == [("d", "K9")]
    assert [c["name"] for c in status(case, rows["left"])["columns"]] == ["id", key, "select", "rid", 'select (right "table")']
    assert [c["name"] for c in status(case, rows["full"])["columns"]] == ["id", key, "select", "rid", other, 'select (right "table")']
    assert [c["name"] for c in status(case, rows["left_only"])["columns"]] == ["id", key, "select"]


# ---------------------------------------------------------------- settings, old recipes


def test_match_is_checked_and_defaults_to_exact(case, places):
    nid = join(case, *places, [("dc", "site")])
    assert case.recipe["nodes"][nid]["params"] == {"how": "left", "on": [{"left": "dc", "right": "site"}], "match": "exact", "take": None, "one": "all", "prefix": None}
    before = case.recipe
    with pytest.raises(UserError) as caught:
        join(case, *places, [("dc", "site")], match="fuzzy")
    assert caught.value.message == '"fuzzy" is not a way to match keys. Use "exact" or "loose".' and case.recipe is before


def test_the_old_ignore_case_flag_is_read_as_loose(case, places):
    """As sent by an older client: it is stored as match and the flag is gone."""
    nid = join(case, *places, [("dc", "site")], ignore_case=True)
    assert case.recipe["nodes"][nid]["params"] == {"how": "left", "on": [{"left": "dc", "right": "site"}], "match": "loose", "take": None, "one": "all", "prefix": None}
    off = join(case, *places, [("dc", "site")], ignore_case=False)
    assert case.recipe["nodes"][off]["params"]["match"] == "exact"
    both = join(case, *places, [("dc", "site")], ignore_case=True, match="exact")  # match wins when both are sent
    assert case.recipe["nodes"][both]["params"]["match"] == "exact"


def test_a_recipe_stored_with_ignore_case_still_builds_and_reads_as_loose(case, places):
    nid = join(case, *places, [("dc", "site")])

    def as_saved_by_an_older_version(recipe: dict) -> None:
        params = recipe["nodes"][nid]["params"]
        del params["match"]
        params["ignore_case"] = True

    case.commit("an old recipe", as_saved_by_an_older_version)
    assert ids(case, nid)[:5] == [("a", "x"), ("b", "x"), ("c", "x"), ("d", "x"), ("e", "x")]
    assert say(case, nid).endswith(", normalized keys")
    assert nodes.join_match({"ignore_case": False}) == "exact" and nodes.join_match({}) == "exact"
    nodes.update_node(case, nid, {"params": {**case.recipe["nodes"][nid]["params"], "how": "inner"}})  # saved again: tidied
    assert case.recipe["nodes"][nid]["params"] == {"how": "inner", "on": [{"left": "dc", "right": "site"}], "match": "loose", "take": None, "one": "all", "prefix": None}
