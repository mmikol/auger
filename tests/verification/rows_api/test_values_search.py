"""Is in / Not in pick from EVERY value of a column, not only the most common (H45): the value list of a column
(POST C/nodes/{id}/values) searches all of them on the server, with `q` and with the "contains" filter the page's
picker sends (views/data/queries.js useValues `find`). A made-up table of its own: 900 different place names in
several scripts, one written with a comma, the first ones more common than the rest. Every expected value is
worked out again in plain Python from the rows."""

from __future__ import annotations

from collections import Counter

import pytest

from tests.helpers import add_table
from tests.verification.rows_api.test_rows_kit import post

PLACES = [f"Ort {i:03d}" for i in range(1, 881)] + [
    "Malmö, centrum", "Zürich Altstadt", "São Paulo", "Ålesund", "東京都", "Москва", "İzmir", "Łódź", "Kraków", "Reykjavík",
    "Düsseldorf", "Genève", "Århus", "Česká Lípa", "Zaragoza", "Ørsta", "Θεσσαλονίκη", "Kyiv", "Gdańsk", "Ñuñoa",
]


@pytest.fixture
def places(case):
    rows, n = [], 0
    for i, place in enumerate(PLACES):
        for _ in range(4 if i < 150 else 1):   # the first 150 are the most common
            n += 1
            rows.append([place, n])
    nid = add_table(case, "orte", ["Ort", "Nr"], rows, {"Nr": "int"})
    return nid, rows


def _expected(rows, text: str, limit: int = 200) -> tuple[list[str], int]:
    """Values containing `text` (any case), most frequent first, ties in value order: (the first `limit`, how many)."""
    counts = Counter(place for place, _ in rows if text.lower() in place.lower())
    ordered = sorted(counts, key=lambda place: (-counts[place], place))
    return ordered[:limit], len(ordered)


def test_the_first_list_holds_the_most_common_values_and_says_how_many_there_are(case, client, places):
    nid, rows = places
    found = post(client, case.id, f"nodes/{nid}/values", {"col": "Ort", "limit": 200})
    want, total = _expected(rows, "")
    assert total == 900 and found["distinct"] == 900
    assert [item["value"] for item in found["values"]] == want
    assert "Ort 250" not in want and "Zürich Altstadt" not in want and "東京都" not in want   # outside the 200 most common


@pytest.mark.parametrize("text", ["Ort 25", "ort 25", "malmö", "MALMÖ, C", "東京", "łódź", "Ø", "a"])
def test_a_search_reaches_every_value_of_the_column(case, client, places, text):
    nid, rows = places
    want, total = _expected(rows, text)
    by_q = post(client, case.id, f"nodes/{nid}/values", {"col": "Ort", "q": text, "limit": 200})
    by_filter = post(client, case.id, f"nodes/{nid}/values", {"col": "Ort", "filter": {"col": "Ort", "op": "contains", "value": text}, "limit": 200})
    for found in (by_q, by_filter):
        assert [item["value"] for item in found["values"]] == want, text
        assert found["distinct"] == total, text
        assert [item["n"] for item in found["values"]] == [sum(1 for place, _ in rows if place == value) for value in want]


def test_ort_250_and_a_name_with_a_comma_are_found(case, client, places):
    nid, _ = places
    assert [item["value"] for item in post(client, case.id, f"nodes/{nid}/values", {"col": "Ort", "q": "Ort 25", "limit": 200})["values"]][:3] == [
        "Ort 250", "Ort 251", "Ort 252"]   # "Ort 025" does not hold "ort 25"
    assert [item["value"] for item in post(client, case.id, f"nodes/{nid}/values", {"col": "Ort", "q": ", c", "limit": 200})["values"]] == ["Malmö, centrum"]
