"""How values travel (SPEC 1.5): text as text, whole numbers as numbers or - past 2^53 - 1 - as
text, decimals as numbers, yes/no as true/false, dates and times as "YYYY-MM-DD[ HH:MM:SS]",
blanks as null; and what the grid does with values that are not finite or of a type it has no
form for."""

from __future__ import annotations

import json

import pytest

from app import nodes, rows
from tests.helpers import add_table
from tests.verification.rows_api.test_rows_kit import get

ODD = """select * from (values
 (1, CAST(9007199254740993 AS BIGINT), CAST(170141183460469231731687303715884105727 AS HUGEINT), CAST(1.5 AS DOUBLE),
  CAST(0.1 AS FLOAT), CAST(12345.678 AS DECIMAL(18,3)), TRUE, DATE '2026-03-09', TIMESTAMP '2026-03-09 14:30:15', 'text',
  TIME '14:30:15', [1, 2]),
 (2, NULL, NULL, CAST('nan' AS DOUBLE), NULL, NULL, FALSE, DATE 'infinity', TIMESTAMP 'infinity', '', NULL, NULL),
 (3, -9007199254740993, -5, CAST('inf' AS DOUBLE), CAST(2.5 AS FLOAT), CAST(-0.001 AS DECIMAL(18,3)), NULL,
  DATE '0044-03-15 (BC)', TIMESTAMP '294247-01-10 04:00:54', '  ', TIME '00:00:00', [])
) t(i, big, huge, dbl, flt, dec, flag, day, stamp, txt, tm, lst)"""

EDGES = """select * from (values
 (CAST(9007199254740991 AS BIGINT), CAST(18446744073709551615 AS UBIGINT), CAST(-32768 AS SMALLINT),
  CAST(12345678901234567890.123456789 AS DECIMAL(38,9)), TIMESTAMP '2026-03-09 14:30:15.987654',
  TIMESTAMP_NS '2026-03-09 14:30:15.123456789', TIMESTAMPTZ '2026-03-09 14:30:15+02', DATE '0001-01-01',
  INTERVAL 3 DAY, CAST(-0.0 AS DOUBLE), CAST(1e-7 AS DOUBLE), CAST(1e21 AS DOUBLE)),
 (CAST(9007199254740992 AS BIGINT), CAST(255 AS UBIGINT), CAST(0 AS SMALLINT), CAST(-0.5 AS DECIMAL(38,9)),
  TIMESTAMP '1999-12-31 23:59:59', TIMESTAMP_NS '1970-01-01 00:00:00', TIMESTAMPTZ '2026-01-01 00:00:00+00',
  DATE '9999-12-31', INTERVAL 90 MINUTE, CAST(0.1 AS DOUBLE) + CAST(0.2 AS DOUBLE), CAST(-1e300 AS DOUBLE), CAST(123456789012.5 AS DOUBLE)),
 (CAST(-9007199254740991 AS BIGINT), NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL),
 (CAST(-9007199254740992 AS BIGINT), NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL)
) t(safe, ubig, small, wide, micro, nano, zoned, day, span, zero, tiny, large)"""


@pytest.fixture
def odd(case):
    return nodes.add_node(case, "sql", [], {"sql": ODD}, name="odd")


def test_each_family_in_its_json_form(case, client, odd):
    found = get(client, case.id, f"nodes/{odd}/rows")
    assert [(column["name"], column["type"], column["family"]) for column in found["columns"]] == [
        ("i", "INTEGER", "int"), ("big", "BIGINT", "int"), ("huge", "HUGEINT", "int"), ("dbl", "DOUBLE", "decimal"),
        ("flt", "FLOAT", "decimal"), ("dec", "DECIMAL(18,3)", "decimal"), ("flag", "BOOLEAN", "bool"), ("day", "DATE", "date"),
        ("stamp", "TIMESTAMP", "datetime"), ("txt", "VARCHAR", "text"), ("tm", "TIME", "other"), ("lst", "INTEGER[]", "other"),
    ]  # fmt: skip
    assert found["rows"] == [
        ["1", 1, "9007199254740993", "170141183460469231731687303715884105727", 1.5, 0.1, 12345.678, True, "2026-03-09",
         "2026-03-09 14:30:15", "text", "14:30:15", "[1, 2]"],
        ["2", 2, None, None, None, None, None, False, None, None, "", None, None],
        ["3", 3, "-9007199254740993", -5, None, 2.5, -0.001, None, "0044-03-15 (BC)", "294247-01-10 04:00:54", "  ",
         "00:00:00", "[]"],
    ]  # fmt: skip
    assert all(type(line[1]) is int for line in found["rows"]) and type(found["rows"][0][7]) is bool


def test_whole_numbers_change_to_text_exactly_past_two_to_the_53_minus_one(case, client):
    nid = nodes.add_node(case, "sql", [], {"sql": EDGES}, name="edges")
    response = client.get(f"/api/cases/{case.id}/nodes/{nid}/rows")
    body = response.text
    assert "[\"1\",9007199254740991," in body and "[\"2\",\"9007199254740992\"," in body
    assert "[\"3\",-9007199254740991," in body and "[\"4\",\"-9007199254740992\"," in body
    assert "NaN" not in body and "Infinity" not in body
    first, second = response.json()["rows"][:2]
    assert first[1:] == [
        9007199254740991, "18446744073709551615", -32768, 1.2345678901234567e19, "2026-03-09 14:30:15.987654",
        "2026-03-09 14:30:15.123456",  # the fraction of a second is kept (B11; nanoseconds to microseconds)
        "2026-03-09 12:30:15", "0001-01-01", "3 days", 0.0, 1e-07, 1e21,
    ]  # fmt: skip
    assert second[1:] == [
        "9007199254740992", 255, 0, -0.5, "1999-12-31 23:59:59", "1970-01-01 00:00:00", "2026-01-01 00:00:00", "9999-12-31",
        "01:30:00", 0.30000000000000004, -1e300, 123456789012.5,
    ]  # fmt: skip
    assert json.loads(body)["rows"][2][2:] == [None] * 11


def test_a_table_typed_by_the_import_travels_in_the_same_forms(case, client):
    header = ["name", "units", "cost", "late", "ship_date", "seen"]
    cells = [
        ["Reno NV", "24070", "12.50", "true", "2026-03-09", "2026-03-09 14:30:00"],
        ["  padded  ", "-7", "0", "false", "2026-12-31", "2026-12-31 23:59:59"],
        ["", None, None, None, None, None],
        [None, "9007199254740993", "1e3", "maybe", "31/31/2026", "not a time"],
    ]
    types = {"units": "int", "cost": "decimal", "late": "bool", "ship_date": "date", "seen": "datetime"}
    nid = add_table(case, "typed", header, cells, types)
    found = get(client, case.id, f"nodes/{nid}/rows")
    assert [column["family"] for column in found["columns"]] == ["text", "int", "decimal", "bool", "date", "datetime"]
    assert found["rows"] == [
        ["2", "Reno NV", 24070, 12.5, True, "2026-03-09", "2026-03-09 14:30:00"],
        ["3", "  padded  ", -7, 0.0, False, "2026-12-31", "2026-12-31 23:59:59"],
        ["4", "", None, None, None, None, None],
        ["5", None, "9007199254740993", None, None, None, None],
    ]


def test_values_that_are_not_finite_are_blank_everywhere_in_the_grid(case, odd):
    by_number = [line[1] for line in rows.page(case, odd, sort=[{"col": "dbl", "dir": "asc"}])["rows"]]
    assert by_number == [1, 2, 3]  # 1.5 first; nan and inf are blank, so they come last in display order
    assert [line[1] for line in rows.page(case, odd, sort=[{"col": "dbl", "dir": "desc"}])["rows"]] == [1, 2, 3]
    assert [line[1] for line in rows.page(case, odd, sort=[{"col": "day", "dir": "desc"}])["rows"]] == [1, 3, 2]
    assert [line[1] for line in rows.page(case, odd, sort=[{"col": "stamp", "dir": "asc"}])["rows"]] == [1, 3, 2]
    assert rows.aggregates(case, odd, "dbl") == {"rows": 3, "filled": 1, "distinct": 1, "sum": 1.5, "avg": 1.5, "min": 1.5, "max": 1.5}
    assert rows.aggregates(case, odd, "stamp")["filled"] == 2 and rows.aggregates(case, odd, "day")["filled"] == 2
    for q in ("nan", "inf", "infinity", "n", "i"):  # what shows as blank cannot be found by its hidden name
        assert rows.page(case, odd, q=q)["rows"] == [] or q in ("n", "i"), q
    assert [line[1] for line in rows.page(case, odd, q="n")["rows"]] == [2]  # the "No" of the yes/no column
    assert rows.page(case, odd, q="i")["rows"] == []


def test_types_without_a_form_of_their_own_sort_and_search_as_their_text(case, odd):
    assert [line[1] for line in rows.page(case, odd, sort=[{"col": "tm", "dir": "desc"}])["rows"]] == [1, 3, 2]
    assert [line[1] for line in rows.page(case, odd, sort=[{"col": "huge", "dir": "desc"}])["rows"]] == [1, 3, 2]
    assert [line[1] for line in rows.page(case, odd, q="14:30")["rows"]] == [1]
    assert [line[1] for line in rows.page(case, odd, q="1, 2")["rows"]] == [1]
    assert [line[1] for line in rows.page(case, odd, q="9,007")["rows"]] == [1, 3]
    model = {"col": "huge", "op": "=", "value": "170141183460469231731687303715884105727"}
    assert [line[1] for line in rows.page(case, odd, filter=model)["rows"]] == [1]
    assert [line[1] for line in rows.page(case, odd, filter={"col": "flt", "op": ">", "value": 0.05})["rows"]] == [1, 3]


def test_a_four_byte_decimal_reads_as_the_database_writes_it(case, odd):
    assert [line[5] for line in rows.page(case, odd)["rows"]] == [0.1, None, 2.5]
    assert rows.aggregates(case, odd, "flt") == {"rows": 3, "filled": 2, "distinct": 2, "sum": 2.6, "avg": 1.3, "min": 0.1, "max": 2.5}
