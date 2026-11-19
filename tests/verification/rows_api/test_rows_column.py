"""One column at a time (SPEC 4, 14): the value list, the footer numbers and the rows that hold the
same value, each against a plain-Python count over the reference table of the combination tests."""

from __future__ import annotations

import math
from collections import Counter

import pytest

from app import cases, rows
from tests.helpers import add_table
from tests.verification.rows_api.test_rows_combinations import CELLS, FILTERS, KINDS, ROWS, SEARCHES
from tests.verification.rows_api.test_rows_kit import _query, ask, found_by, get, is_blank, keep, passes, post, refused, said, use

SAFE = 2**53 - 1


def as_json(value):
    """A typed value of the reference table in the form the API sends it."""
    if value is None or isinstance(value, (bool, str, float)):
        return value
    if isinstance(value, int):
        return value if abs(value) <= SAFE else str(value)
    return said(value)


def value_list(col: str, model=None, search: str | None = None, limit: int = 200) -> dict:
    kept = [row[col] for row in ROWS if passes(model, row)]
    counts = Counter(value for value in kept if not is_blank(value))
    listed = [value for value in counts if not search or search.lower() in said(value).lower()]
    listed.sort(key=lambda value: (-counts[value], value))
    return {
        "values": [{"value": as_json(value), "n": counts[value]} for value in listed[:limit]],
        "distinct": len(listed),
        "blank": sum(1 for value in kept if is_blank(value)),
    }


def footer(col: str, model=None, q=None) -> dict:
    kept = [row for row in ROWS if passes(model, row) and found_by(q, row, KINDS)]
    filled = [row[col] for row in kept if not is_blank(row[col])]
    found = {"rows": len(kept), "filled": len(filled), "distinct": len(set(filled))}
    if KINDS[col] in ("int", "decimal"):
        total = (sum(filled) if KINDS[col] == "int" else math.fsum(filled)) if filled else None
        found |= {"sum": as_json(total), "avg": total / len(filled) if filled else None}
    if KINDS[col] in ("int", "decimal", "date", "datetime"):
        found |= {"min": as_json(min(filled, default=None)), "max": as_json(max(filled, default=None))}
    return found


def close(found: dict, wanted: dict) -> bool:
    """Equal, with sums and averages of decimals compared as the decimals they are."""
    assert found.keys() == wanted.keys(), (found, wanted)
    for key, value in wanted.items():
        same = found[key] == pytest.approx(value, rel=1e-12, abs=1e-12) if isinstance(value, float) else found[key] == value
        assert same, (key, found, wanted)
    return True


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    def make() -> dict:
        case = cases.create("Columns")
        types = {"qty": "int", "price": "decimal", "ok": "bool", "day": "date", "seen": "datetime"}
        return {"case": case, "mix": add_table(case, "mix", list(KINDS), CELLS, types)}

    return keep(tmp_path_factory, make)


@pytest.fixture
def mix(kept, monkeypatch):
    use(kept, monkeypatch)
    return kept.case, kept["mix"]


@pytest.mark.parametrize("col", list(KINDS))
def test_the_value_list_of_a_column_under_every_filter(mix, col):
    case, nid = mix
    for model in FILTERS:
        assert rows.values(case, nid, col, model) == value_list(col, model), (col, model)


@pytest.mark.parametrize("col, search", [("name", "reno"), ("name", "NV"), ("name", ","), ("qty", "40"), ("price", ".5"), ("day", "03-1"), ("seen", "14:30"), ("code", "k00"), ("ok", "tru"), ("name", "zzz")])
def test_the_value_list_can_be_searched_and_cut(mix, col, search):
    case, nid = mix
    whole = rows.values(case, nid, col, None, f"  {search} ")
    assert whole == value_list(col, None, search)
    model = {"col": "qty", "op": "not_blank"}
    assert rows.values(case, nid, col, model, search, 2) == value_list(col, model, search, 2)
    cut = rows.values(case, nid, col, None, search, 0)
    assert cut["values"] == [] and (cut["distinct"], cut["blank"]) == (whole["distinct"], whole["blank"])


def test_the_value_list_through_the_api(mix, client):
    case, nid = mix
    model = {"col": "ok", "op": "=", "value": True}
    assert get(client, case.id, f"nodes/{nid}/values", col="name") == value_list("name")
    assert get(client, case.id, f"nodes/{nid}/values", col="NAME", filter=model, q="re", limit=3) == value_list("name", model, "re", 3)
    assert post(client, case.id, f"nodes/{nid}/values", {"col": "qty", "filter": model, "limit": 4}) == value_list("qty", model, None, 4)
    many = get(client, case.id, f"nodes/{nid}/values", col="code", limit=100_000)
    assert len(many["values"]) == many["distinct"] == len(ROWS) and many["blank"] == 0


@pytest.mark.parametrize("col", list(KINDS))
def test_the_footer_of_a_column_under_every_filter_and_search(mix, col):
    case, nid = mix
    for model in FILTERS:
        assert close(rows.aggregates(case, nid, col, model), footer(col, model)), (col, model)
    for q in SEARCHES:
        assert close(rows.aggregates(case, nid, col, None, q), footer(col, None, q)), (col, q)
    model = {"col": "name", "op": "not_blank"}
    assert close(rows.aggregates(case, nid, col, model, "5"), footer(col, model, "5"))


def test_footer_value_list_and_profile_use_the_rows_a_page_has_already_found(mix, monkeypatch):
    """Once a page of a search or filter was shown, the rows that pass are known by position: the
    footer, the value list and the profile of those rows read them by position - same numbers,
    without trying the condition again."""
    case, nid = mix
    seen = []
    column_values, profile_table = rows.profile.column_values, rows.profile.profile_table
    monkeypatch.setattr(rows.profile, "column_values", lambda cur, table, col, where=None, *more: seen.append(where) or column_values(cur, table, col, where, *more))
    monkeypatch.setattr(rows.profile, "profile_table", lambda cur, table, columns, where=None: seen.append(where) or profile_table(cur, table, columns, where))
    pairs = [(model, q) for model in FILTERS[1::7] for q in (None, "reno", "5", "zzz-nothing")] + [(None, q) for q in SEARCHES[3:]]
    for model, q in pairs:
        cold = {col: rows.aggregates(case, nid, col, model, q) for col in KINDS}
        listed = rows.values(case, nid, "name", {"all": [model, rows.search_filter(q, [{"name": name, "family": kind} for name, kind in KINDS.items()])]})
        assert "contains(" in seen[-1] or q is None
        matched = rows.page(case, nid, 0, 5, None, model, q)["matched"]  # from here on the rows are known by position
        for col in KINDS:
            warm = rows.aggregates(case, nid, col, model, q)
            assert warm == cold[col] and close(warm, footer(col, model, q)), (col, model, q)
        both = {"all": [model, rows.search_filter(q, [{"name": name, "family": kind} for name, kind in KINDS.items()])]}
        assert rows.page(case, nid, 0, 5, None, both)["matched"] == matched
        assert rows.values(case, nid, "name", both) == listed
        assert seen[-1] == "FALSE" if matched == 0 else seen[-1].startswith("rowid IN (SELECT unnest(["), (model, q)
        profiled = rows.table_profile(case, nid, model, q)
        assert profiled["rows"] == matched and (seen[-1] == "FALSE" if matched == 0 else seen[-1].startswith("rowid IN ("))
        assert {item["name"]: item["blank"] for item in profiled["columns"]} == {col: matched - footer(col, model, q)["filled"] for col in KINDS}


def test_the_footer_through_the_api(mix, client):
    case, nid = mix
    model = {"col": "day", "op": ">=", "value": "2026-03-09"}
    assert close(get(client, case.id, f"nodes/{nid}/aggregates", col="price", filter=model, q="reno"), footer("price", model, "reno"))
    assert close(post(client, case.id, f"nodes/{nid}/aggregates", {"col": "qty", "filter": model}), footer("qty", model))
    nothing = get(client, case.id, f"nodes/{nid}/aggregates", col="qty", q="zzz-nothing")
    assert nothing == {"rows": 0, "filled": 0, "distinct": 0, "sum": None, "avg": None, "min": None, "max": None}
    assert get(client, case.id, f"nodes/{nid}/aggregates", col="name") == footer("name")
    assert get(client, case.id, f"nodes/{nid}/aggregates", col="ok") == footer("ok")


SAME = [
    ("name", "Reno NV"), ("name", "reno nv"), ("name", " Memphis TN"), ("name", "Dallas TX "), ("name", "24,070"), ("name", ""),
    ("name", None), ("name", "nobody"), ("qty", "5"), ("qty", "4000"), ("qty", ""), ("qty", "9007199254740993"), ("price", "12.5"),
    ("price", "100"), ("ok", "true"), ("ok", "No"), ("ok", None), ("day", "2026-03-09"), ("seen", "2026-03-09 14:30:00"),
]  # fmt: skip


@pytest.mark.parametrize("col, value", SAME)
def test_the_rows_that_hold_the_same_value(mix, client, col, value):
    case, nid = mix
    model = {"col": col, "op": "=", "value": value}
    holders = [row["__rid"] for row in ROWS if passes(model, row)]
    query = {} if value is None else {"value": value}
    assert get(client, case.id, f"nodes/{nid}/similar", col=col, **query) == {"rows": len(holders)}
    assert rows.similar(case, nid, col, value) == {"rows": len(holders)}
    if holders:  # the row the user has just edited does not count as another row
        assert rows.similar(case, nid, col, value, rid=holders[0]) == {"rows": len(holders) - 1}
        assert get(client, case.id, f"nodes/{nid}/similar", col=col, rid=holders[-1], **query) == {"rows": len(holders) - 1}
    assert rows.similar(case, nid, col, value, rid="not a row") == {"rows": len(holders)}
    assert rows.page(case, nid, filter=model, limit=0)["matched"] == len(holders)  # the rows a "Change them too" would show


def test_a_condition_that_names_no_column_is_an_error_not_a_quiet_wrong_number(mix, client):
    """The queries behind the footer, the value list and the profile give names to their own
    columns, and the database lets a condition use such a name where the table has no column of
    that name: "v > 5" used to filter the value list by the very value it lists."""
    case, nid = mix
    for name in ("v", "n", "__r", "__v", "o", "before", "c0", "c1", "src.c1", "counted.v", "__page.rowid"):
        model = {"all": [{"col": "qty", "op": "not_blank"}, {"sql": f"{name} > '5'"}]}
        for path, col in (("rows", {}), ("rows", {"sort": [{"col": "qty"}]}), ("aggregates", {"col": "qty"}), ("values", {"col": "qty"}), ("profile", {})):
            message = refused(client.get(f"/api/cases/{case.id}/nodes/{nid}/{path}", params=_query({"filter": model, **col})))
            assert message.startswith("The filter does not work: there is no "), (name, path, message)
            assert f'called "{name.split(".")[0]}"' in message, (name, path, message)
    assert rows.values(case, nid, "qty", {"sql": "qty > 5"})["distinct"] == len({row["qty"] for row in ROWS if row["qty"] and row["qty"] > 5})


def test_what_cannot_be_asked_is_said_in_plain_words(mix, client):
    case, nid = mix
    at = f"nodes/{nid}"
    for path in ("values", "aggregates", "similar"):
        assert "Pick a column." in refused(ask(client, case.id, f"{at}/{path}"))
        assert 'The column "nope" no longer exists in mix.' in refused(ask(client, case.id, f"{at}/{path}", col="nope"))
    assert 'needs a number, but got "abc"' in refused(ask(client, case.id, f"{at}/similar", col="qty", value="abc"))
    assert 'needs a date such as 2026-03-15' in refused(ask(client, case.id, f"{at}/similar", col="day", value="soon"))
    assert "The filter in the address cannot be read." in refused(ask(client, case.id, f"{at}/values", col="name", filter="{oops"))
    assert "The limit must be a whole number." in refused(client.post(f"/api/cases/{case.id}/{at}/values", json={"col": "name", "limit": "many"}))
    assert refused(ask(client, case.id, f"{at}/values", col="name", limit="many")) == "That request cannot be read. "
    unknown = refused(ask(client, case.id, f"{at}/aggregates", col="qty", filter={"col": "gone", "op": "=", "value": 1}))
    assert 'The column "gone" no longer exists in mix.' in unknown
