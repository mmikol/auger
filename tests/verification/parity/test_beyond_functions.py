"""The list of functions the formula box offers (GET /api/functions, app/functions.py).

Every "insert" is run as a formula step on a real table, every "example" is run on its own, and
what each example gives is compared with the "result" the list states - and, for the ones that
plain Python can work out, with Python's own answer (hashlib, base64, datetime, math ...)."""

from __future__ import annotations

import base64
import hashlib
import math
import urllib.parse
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import duckdb
import pytest

from app import catalog, engine, functions
from tests.helpers import add_step, add_table, column, status

ROWS = [dict(zip(("group", "words", "name", "insert", "example", "result"), row)) for row in functions.BUILTIN]
IDS = [f"{row['group']}: {row['words']}" for row in ROWS]

# One row that every insert can work on. `value` is 0.5 so that arc sines and logarithms have an answer.
COLUMNS = {
    "text": "'Hello World'", "value": "0.5", "other": "2.0", "whole": "CAST(7 AS BIGINT)", "category": "'a'",
    "day": "DATE '2026-03-15'", "moment": "TIMESTAMP '2026-03-15 14:30:00'", "items": "[3, 1, 2]", "items2": "[2, 5]",
    "pairs": "map(['a', 'b'], [1, 2])", "record": "{'a': 1, 'b': 'x'}", "json": """'{"a": {"b": "c"}}'""",
}  # fmt: skip
TEXT_FOR = {  # inserts that read a text of a certain shape
    "From base 64": "'aGk='", "From hexadecimal": "'ff'", "Hexadecimal to text": "'6869'", "Text to date": "'15/03/2026'",
    "Text to date and time": "'15/03/2026 14:30'", "Version parts": "'1.2.3'", "Read a web address": "'a%20b'",
}  # fmt: skip


def show(value: Any) -> str:
    """A fetched value the way the list writes results."""
    if value is None:
        return "blank"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float, Decimal)):
        number = float(value)
        return str(int(number)) if number.is_integer() else repr(number)
    if isinstance(value, datetime):
        return value.replace(tzinfo=None).isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(show(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{key}: {show(item)}" for key, item in value.items()) + "}"
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode()
    return str(value)


def same(found: str, stated: str) -> bool:
    try:
        return math.isclose(float(found), float(stated), rel_tol=1e-9, abs_tol=1e-12)
    except ValueError:
        return found == stated


@pytest.fixture(scope="module")
def db():
    con = duckdb.connect(":memory:")
    yield con
    con.close()


def test_the_list_is_well_formed():
    assert len(ROWS) >= 200
    assert {row["group"] for row in ROWS} | {functions.SAVED} == set(functions.GROUPS)
    assert [row["group"] for row in ROWS] == sorted((row["group"] for row in ROWS), key=functions.GROUPS.index)  # group by group
    labels = [(row["group"], row["words"]) for row in ROWS]
    assert len(set(labels)) == len(labels), "two entries of a group read the same"
    for row in ROWS:
        assert all(isinstance(row[key], str) and row[key].strip() == row[key] and row[key] for key in row), row
        assert len(row["words"]) <= 32 and row["words"][0].isupper() or row["words"][0].isdigit() or row["words"] == "e to the power", row["words"]
        assert not any(word in row["words"].lower().split() for word in ("null", "struct", "array", "regex", "string", "varchar")), row["words"]


@pytest.mark.parametrize("row", ROWS, ids=IDS)
def test_every_example_runs_and_gives_the_result_it_states(db, row):
    found = db.execute(f"SELECT {row['example']}").fetchone()[0]
    assert same(show(found), row["result"]), f"{row['example']} gives {show(found)!r}, the list says {row['result']!r}"


@pytest.mark.parametrize("row", ROWS, ids=IDS)
def test_every_insert_runs_on_a_table(db, row):
    given = {**COLUMNS, "text": TEXT_FOR.get(row["words"], COLUMNS["text"])}
    table = "SELECT " + ", ".join(f"{value} AS {name}" for name, value in given.items())
    answer = db.execute(f"SELECT {row['insert']} AS answer FROM ({table}) UNION ALL SELECT {row['insert']} FROM ({table})").fetchall()
    assert len(answer) == 2


def _levenshtein(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, start=1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, start=1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


PYTHON = {  # what plain Python says each of these examples gives
    "Swap characters": "hello".translate(str.maketrans("lo", "01")),
    "Cut into chunks": show(["abcdefghij"[i : i + 4] for i in range(0, 10, 4)]),
    "Tidy spaces": " ".join("  a   b ".split()),
    "Edits apart": str(_levenshtein("kitten", "sitting")),
    "Number as text": f"{1234.5:,.2f}",
    "Pad on the left": "42".rjust(5, "0"),
    "Pad on the right": "42".ljust(5, "0"),
    "Sentence case": "hELLO".capitalize(),
    "Title case": "hello world".title(),
    "Text after": "a b".partition(" ")[2],
    "Part of a text": "hello"[1:4],
    "Where a text is": str("hello".find("lo") + 1),
    "Backwards": "abc"[::-1],
    "Read a web address": urllib.parse.unquote("a%20b"),
    "Write for a web address": urllib.parse.quote("a b"),
    "Divide": str(7 / 2),
    "Divide, whole": str(7 // 2),
    "Remainder, never negative": str(-7 % 3),
    "Round": str(round(3.14159, 2)),
    "Round up": str(math.ceil(2.1)),
    "Power": str(3**2),
    "Logarithm, any base": str(math.log(8, 2)),
    "Radians to degrees": str(math.degrees(math.pi)),
    "Bits in one only": str(6 ^ 5),
    "Flip bits": str(~5),
    "Miles to km": str(10 * 1.609344),
    "Pounds to kg": str(100 * 0.45359237),
    "Add days": (date(2026, 3, 15) + timedelta(days=3)).isoformat(),
    "Add minutes": (datetime(2026, 3, 15, 14, 30) + timedelta(minutes=90)).isoformat(sep=" "),
    "Time between": str((date(2026, 3, 15) - date(2026, 3, 1)).days),
    "Milliseconds to date and time": datetime.utcfromtimestamp(1700000000).isoformat(sep=" "),
    "Name of the day": date(2026, 3, 15).strftime("%A"),
    "Date as text": date(2026, 3, 15).strftime("%d %b %Y"),
    "End of month": (date(2026, 3, 1) - timedelta(days=1)).isoformat(),
    "End of quarter": (date(2026, 4, 1) - timedelta(days=1)).isoformat(),
    "Next Monday": next(d for d in (date(2026, 3, 15) + timedelta(days=n) for n in range(1, 8)) if d.weekday() == 0).isoformat(),
    "Every 15 minutes": datetime(2026, 3, 15, 14, 40 - 40 % 15).isoformat(sep=" "),
    "To base 64": base64.b64encode(b"hi").decode(),
    "From base 64": base64.b64decode("aGk=").decode(),
    "To hexadecimal": f"{255:X}",
    "From hexadecimal": str(int("ff", 16)),
    "Hexadecimal to text": bytes.fromhex("6869").decode(),
    "To octal": f"{8:o}",
    "To binary": f"{5:b}",
    "Where the pattern is": str("Hello World".find("Wor") + 1),
    "Items not in another": show([v for v in [1, 2, 3] if v not in [2]]),
    "Sort a list": show(sorted([3, 1, 2])),
    "Reverse a list": show([3, 1, 2][::-1]),
    "Total of a list": str(sum([3, 1, 2])),
    "Place in a list": str([3, 1, 2].index(2) + 1),
    "Fingerprint": hashlib.sha256(b"abc").hexdigest(),
    "Short fingerprint": hashlib.md5(b"abc").hexdigest(),
}  # fmt: skip


@pytest.mark.parametrize("words", sorted(PYTHON))
def test_python_agrees_with_the_stated_results(words):
    rows = [row for row in ROWS if row["words"] == words]
    assert len(rows) == 1, words
    assert same(PYTHON[words], rows[0]["result"]), f"{words}: Python says {PYTHON[words]!r}, the list says {rows[0]['result']!r}"


def test_the_route_serves_the_list(client):
    body = client.get("/api/functions").json()
    assert body["groups"] == list(functions.GROUPS) and len(body["functions"]) == len(ROWS)
    assert set(body["functions"][0]) == {"name", "words", "insert", "example", "result", "group"}
    found = next(entry for entry in body["functions"] if entry["words"] == "Round")
    assert found == {"group": "Number", "words": "Round", "name": "round", "insert": "round(value, 1)", "example": "round(3.14159, 2)", "result": "3.14"}
    assert client.post("/api/functions", json={}).status_code in (404, 405)


def test_inserts_work_as_formula_steps_in_the_app(case):
    """A handful of inserts typed into a real formula step, columns named as the inserts name them."""
    nid = add_table(case, "t", ["text", "value", "other", "whole", "category"], [["Hello World", "2.5", "2", "7", "a"], ["bye now", "4", "0", "9", "a"]],
                    types={"value": "decimal", "other": "decimal", "whole": "int"})  # fmt: skip
    picked = {"Round": [2.5, 4.0], "Divide": [1.25, None], "First characters": ["Hel", "bye"], "Total": [6.5, 6.5], "Remainder": [1, 0], "Title case": ["Hello World", "Bye Now"]}
    for words, expected in picked.items():
        row = next(row for row in ROWS if row["words"] == words)
        add_step(case, nid, "formula", name=words, expr=row["insert"])
        assert status(case, nid)["status"] == "ok"
        got = [None if item is None else float(item) if isinstance(expected[0], float) else item for item in column(case, nid, words)]
        assert got == expected, words
    assert engine.columns(case, nid)[-1]["name"] == "Title case" and len(catalog.STEPS) > 0
