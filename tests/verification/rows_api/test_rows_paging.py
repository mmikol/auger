"""Paging, "total" and "matched" on a generated table of 300,000 rows (SPEC 4, 14).

Every cell of the table is a formula of its row number, so what a page must hold is worked out
here in plain Python, without asking the database.
"""

from __future__ import annotations

import time
from datetime import date, timedelta

import pytest

from app import cases, engine, rows
from tests.verification.rows_api.test_rows_kit import add_generated, get, keep, post, use

N = 300_000
GROUPS = ["alpha", "Beta", "gamma", "DELTA", "epsilon"]
HEADER = ["id", "grp", "n", "amount", "day", "flag", "note"]
SELECT = """'R' || lpad(CAST(i AS VARCHAR), 6, '0'),
    (['alpha', 'Beta', 'gamma', 'DELTA', 'epsilon'])[1 + i % 5],
    CAST((i * 7919) % 1000 AS VARCHAR),
    CAST(((i * 31) % 10007) / 100.0 AS VARCHAR),
    strftime(DATE '2025-01-01' + CAST(i % 365 AS INTEGER), '%Y-%m-%d'),
    CASE WHEN i % 3 = 0 THEN 'true' ELSE 'false' END,
    CASE WHEN i % 50 = 0 THEN NULL WHEN i % 50 = 1 THEN '  ' ELSE 'note ' || CAST(i % 997 AS VARCHAR) END"""
TYPES = {"n": "int", "amount": "decimal", "day": "date", "flag": "bool"}


def grp(i: int) -> str:
    return GROUPS[i % 5]


def n(i: int) -> int:
    return (i * 7919) % 1000


def amount(i: int) -> float:
    return ((i * 31) % 10007) / 100.0


def note(i: int) -> str | None:
    return None if i % 50 == 0 else "  " if i % 50 == 1 else f"note {i % 997}"


def row(i: int) -> list:
    """Row i as the API sends it: [rid, id, grp, n, amount, day, flag, note]."""
    day = (date(2025, 1, 1) + timedelta(days=i % 365)).isoformat()
    return [str(i + 2), f"R{i:06d}", grp(i), n(i), amount(i), day, i % 3 == 0, note(i)]


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    def make() -> dict:
        case = cases.create("Paging")
        return {"case": case, "big": add_generated(case, "big", HEADER, SELECT, N, TYPES)}

    return keep(tmp_path_factory, make)


@pytest.fixture
def big(kept, monkeypatch, client):
    """(client, case id, node id) of the 300,000-row table."""
    use(kept, monkeypatch)
    return client, kept.case_id, kept["big"]


def page(big, **query) -> dict:
    client, case_id, nid = big
    return get(client, case_id, f"nodes/{nid}/rows", **query)


def test_the_first_page_is_the_top_of_the_table(big):
    found = page(big)
    assert found["columns"] == [
        {"name": "id", "type": "VARCHAR", "family": "text"},
        {"name": "grp", "type": "VARCHAR", "family": "text"},
        {"name": "n", "type": "BIGINT", "family": "int"},
        {"name": "amount", "type": "DOUBLE", "family": "decimal"},
        {"name": "day", "type": "DATE", "family": "date"},
        {"name": "flag", "type": "BOOLEAN", "family": "bool"},
        {"name": "note", "type": "VARCHAR", "family": "text"},
    ]
    assert found["rows"] == [row(i) for i in range(200)]
    assert (found["offset"], found["total"], found["matched"]) == (0, N, N)
    assert found["edited"] == {} and found["search"] is None


@pytest.mark.parametrize("offset", [1, 199, 200, 2047, 2048, 122_879, 122_880, 150_000, 245_760, 299_750, 299_800])
def test_a_page_anywhere_holds_exactly_its_rows(big, offset):
    found = page(big, offset=offset, limit=250)
    assert found["rows"] == [row(i) for i in range(offset, min(offset + 250, N))]
    assert (found["offset"], found["total"], found["matched"]) == (offset, N, N)


def test_the_end_of_the_table_and_beyond(big):
    assert page(big, offset=N - 1)["rows"] == [row(N - 1)]
    for offset in (N, N + 1, 10**9, 10**15):
        found = page(big, offset=offset)
        assert found["rows"] == [] and (found["total"], found["matched"], found["offset"]) == (N, N, offset)


def test_the_page_size_is_what_was_asked_up_to_a_thousand(big):
    assert len(page(big, limit=1)["rows"]) == 1
    assert len(page(big, limit=1000)["rows"]) == 1000
    capped = page(big, offset=5000, limit=50_000)
    assert capped["rows"] == [row(i) for i in range(5000, 6000)]
    counts = page(big, limit=0)
    assert counts["rows"] == [] and (counts["total"], counts["matched"]) == (N, N)
    assert page(big, offset=-5, limit=3)["rows"] == [row(i) for i in range(3)]  # a negative offset is the top


def test_pages_laid_end_to_end_are_the_table(big):
    seen = []
    for offset in range(290_000, N, 1000):
        seen += page(big, offset=offset, limit=1000)["rows"]
    assert seen == [row(i) for i in range(290_000, N)]


FILTERS = [
    ({"col": "grp", "op": "=", "value": "Beta"}, lambda i: grp(i) == "Beta"),
    ({"col": "n", "op": "between", "value": [100, 149]}, lambda i: 100 <= n(i) <= 149),
    ({"col": "note", "op": "is_blank"}, lambda i: i % 50 in (0, 1)),
    ({"col": "amount", "op": ">", "value": 99.5}, lambda i: amount(i) > 99.5),
    ({"col": "flag", "op": "=", "value": True}, lambda i: i % 3 == 0),
    ({"col": "day", "op": "<", "value": "2025-01-03"}, lambda i: i % 365 < 2),
    (
        {"all": [{"col": "grp", "op": "in", "value": ["alpha", "gamma"]}, {"not": {"col": "n", "op": "<", "value": 990}}]},
        lambda i: grp(i) in ("alpha", "gamma") and n(i) >= 990,
    ),
    ({"col": "id", "op": "ends_with", "value": "777"}, lambda i: i % 1000 == 777),
    ({"col": "id", "op": "=", "value": "R299999"}, lambda i: i == N - 1),
    ({"col": "id", "op": "=", "value": "nothing"}, lambda i: False),
]


@pytest.mark.parametrize("model, rule", FILTERS, ids=[str(number) for number in range(len(FILTERS))])
def test_matched_counts_the_rows_that_pass_the_filter(big, model, rule):
    passing = [i for i in range(N) if rule(i)]
    found = page(big, filter=model, limit=100)
    assert (found["total"], found["matched"]) == (N, len(passing))
    assert found["rows"] == [row(i) for i in passing[:100]]
    if len(passing) > 100:  # the last page of the filtered rows, and the one that straddles its end
        deep = page(big, filter=model, offset=len(passing) - 60, limit=100)
        assert deep["rows"] == [row(i) for i in passing[-60:]] and deep["matched"] == len(passing)
    assert page(big, filter=model, offset=len(passing))["rows"] == []


SEARCHES = [
    ("note 55", lambda i: note(i) is not None and "note 55" in note(i)),
    ("R29999", lambda i: i >= 299_990),
    ("  DELTA ", lambda i: grp(i) == "DELTA"),
    ("2025-12-3", lambda i: i % 365 in (363, 364)),
    ("100.06", lambda i: "100.06" in repr(amount(i))),
    ("zzz", lambda i: False),
]


@pytest.mark.parametrize("q, rule", SEARCHES, ids=[text.strip() for text, _ in SEARCHES])
def test_matched_counts_the_rows_the_search_finds(big, q, rule):
    passing = [i for i in range(N) if rule(i)]
    found = page(big, q=q, limit=50)
    assert (found["total"], found["matched"]) == (N, len(passing))
    assert found["rows"] == [row(i) for i in passing[:50]]


def test_filter_and_search_together_narrow_each_other(big):
    model = {"col": "grp", "op": "=", "value": "gamma"}
    passing = [i for i in range(N) if grp(i) == "gamma" and note(i) is not None and "note 12" in note(i)]
    found = page(big, filter=model, q="note 12", offset=40, limit=30)
    assert found["matched"] == len(passing) and found["rows"] == [row(i) for i in passing[40:70]]


SORTS = [
    ([{"col": "n", "dir": "desc"}], lambda i: (-n(i), i)),
    ([{"col": "amount", "dir": "asc"}], lambda i: (amount(i), i)),
    ([{"col": "grp", "dir": "asc"}, {"col": "amount", "dir": "desc"}], lambda i: (grp(i).lower(), -amount(i), i)),
    ([{"col": "note", "dir": "desc"}], lambda i: (i % 50 < 2, [] if i % 50 < 2 else [-ord(char) for char in note(i)] + [1], i)),
    ([{"col": "flag", "dir": "desc"}, {"col": "day", "dir": "asc"}], lambda i: (i % 3 != 0, i % 365, i)),
    ([{"col": "id", "dir": "desc"}], lambda i: -i),
]


@pytest.mark.parametrize("sort, rank", SORTS, ids=["+".join(item["col"] for item in sort) for sort, _ in SORTS])
def test_a_sorted_table_pages_in_one_stable_order(big, sort, rank):
    order = sorted(range(N), key=rank)
    for offset in (0, 200, 123_456, N - 150):
        found = page(big, sort=sort, offset=offset, limit=200)
        assert [line[0] for line in found["rows"]] == [str(i + 2) for i in order[offset : offset + 200]], offset
        assert found["rows"][0] == row(order[offset]) and (found["total"], found["matched"]) == (N, N)


def test_sorted_and_filtered_pages_neither_repeat_nor_skip_a_row(big):
    model = {"col": "n", "op": "in", "value": [7, 77, 777]}
    sort = [{"col": "grp", "dir": "desc"}, {"col": "n", "dir": "asc"}]
    order = sorted((i for i in range(N) if n(i) in (7, 77, 777)), key=lambda i: ([-ord(char) for char in grp(i).lower()] + [1], n(i), i))
    seen = []
    for offset in range(0, len(order) + 170, 170):
        found = page(big, sort=sort, filter=model, offset=offset, limit=170)
        assert found["matched"] == len(order)
        seen += [line[0] for line in found["rows"]]
    assert seen == [str(i + 2) for i in order]


def test_the_post_form_takes_the_same_names_in_its_body(big):
    client, case_id, nid = big
    model = {"col": "__rid", "op": "in", "value": [str(i + 2) for i in range(0, N, 60)]}  # 5,000 row ids: too long for an address
    body = {"offset": 4990, "limit": 20, "sort": [{"col": "n", "dir": "asc"}], "filter": model, "q": "R"}
    found = post(client, case_id, f"nodes/{nid}/rows", body)
    order = sorted(range(0, N, 60), key=lambda i: (n(i), i))
    assert found["matched"] == 5000 and found["rows"] == [row(i) for i in order[4990:]]
    assert post(client, case_id, f"nodes/{nid}/rows", {})["rows"] == [row(i) for i in range(200)]


def test_matched_is_counted_once_and_remembered(kept, monkeypatch):
    use(kept, monkeypatch)
    case, nid = kept.case, kept["big"]
    model = {"col": "grp", "op": "=", "value": "alpha"}

    def alphas(text: str) -> int:
        return sum(1 for i in range(0, N, 5) if note(i) is not None and text in note(i))

    assert rows.page(case, nid, filter=model, q="note 1", limit=1)["matched"] == alphas("note 1")
    counts = case.memo["rows"].counts
    assert len(counts) == 1
    key = next(iter(counts))
    counts[key] = (-1, None)  # a count that only the memory can give back
    assert rows.page(case, nid, offset=10, limit=5, sort=[{"col": "n", "dir": "asc"}], filter=model, q=" note 1 ")["matched"] == -1
    assert rows.page(case, nid, filter=model, q="note 2", limit=1)["matched"] == alphas("note 2") and len(counts) == 2
    assert rows.page(case, nid, filter=model, limit=1)["matched"] == N // 5 and len(counts) == 3
    assert rows.page(case, nid, limit=1)["matched"] == N and len(counts) == 3  # no condition: nothing to count


def test_a_search_is_tried_once_and_then_paged_and_sorted_from_memory(kept, monkeypatch):
    """The rows a condition lets through are remembered by position while they are few: a later
    page, or the same rows in another order, never runs the condition again."""
    use(kept, monkeypatch)
    case, nid = kept.case, kept["big"]
    passing = [i for i in range(N) if note(i) is not None and "note 55" in note(i)]
    first = rows.page(case, nid, q="note 55 ", limit=100)
    assert first["matched"] == len(passing) and first["rows"] == [row(i) for i in passing[:100]]
    (key, (matched, positions)), = case.memo["rows"].counts.items()
    assert matched == len(passing) and list(positions) == passing  # row i of the file sits at position i
    with case.lock:
        view = rows._view(case, nid, None, None, "note 55")
    assert view.where and key == (view.table, view.where)
    by_n = [{"col": "n", "dir": "desc"}]
    for statement in (rows._page_sql(view, [], True, 100, 100, positions), rows._page_sql(view, rows._sort_keys(by_n, view), True, 0, 100, positions)):
        assert "note 55" not in statement and "contains(" not in statement
    assert rows.page(case, nid, 100, 100, None, None, "note 55")["rows"] == [row(i) for i in passing[100:200]]
    order = sorted(passing, key=lambda i: (-n(i), i))
    assert rows.page(case, nid, 250, 100, by_n, None, "note 55")["rows"] == [row(i) for i in order[250:350]]
    assert rows.page(case, nid, len(passing) - 3, 100, by_n, None, "note 55")["rows"] == [row(i) for i in order[-3:]]
    assert len(case.memo["rows"].counts) == 1


@pytest.mark.parametrize("matches", [rows.POSITIONS_MAX - 1, rows.POSITIONS_MAX, rows.POSITIONS_MAX + 1])
def test_just_few_enough_rows_to_remember_and_just_too_many(kept, monkeypatch, matches):
    use(kept, monkeypatch)
    case, nid = kept.case, kept["big"]
    model = {"col": "id", "op": "<", "value": f"R{matches:06d}"}  # the first `matches` rows of the table
    sort = [{"col": "amount", "dir": "asc"}]
    order = sorted(range(matches), key=lambda i: (amount(i), i))
    for offset in (0, matches - 150, matches - 1):
        plain = rows.page(case, nid, offset, 200, None, model)
        assert plain["matched"] == matches and plain["rows"] == [row(i) for i in range(offset, min(offset + 200, matches))]
        assert rows.page(case, nid, offset, 200, sort, model)["rows"] == [row(i) for i in order[offset : offset + 200]]
    assert rows.page(case, nid, matches, 200, sort, model)["rows"] == []
    (_, positions), = case.memo["rows"].counts.values()
    assert (positions is not None) == (matches <= rows.POSITIONS_MAX)


def test_the_plain_page_is_read_by_position_not_from_the_top(kept, monkeypatch):
    use(kept, monkeypatch)
    case, nid = kept.case, kept["big"]
    rows.page(case, nid)
    assert case.memo["rows"].facts[engine.ensure(case, nid)] == (N, True)  # stored in display order: positions can be trusted
    started = time.perf_counter()
    for offset in range(N - 4000, N, 200):
        assert rows.page(case, nid, offset=offset)["rows"][0][0] == str(offset + 2)
    assert time.perf_counter() - started < 1.0  # 20 pages from the far end; a scan from the top takes far longer
