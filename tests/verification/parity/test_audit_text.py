"""Audit of the text steps (gap list E1-E8) through the HTTP API.

The table holds padded text, a blank, an empty cell, a cell of spaces only, separators of two
kinds, accents and capitals, digits inside words, a percent sign, a column whose name has a space
and a quote in it, and numbers that end in a half. Every expected cell is written out by hand or
made by plain Python (slices, `re`, `urllib`, `base64`, `hashlib`, an edit distance written here).
"""

from __future__ import annotations

import base64
import hashlib
import re
from urllib.parse import quote

import pytest

from tests.verification.parity.test_audit_kit import api, close, plain  # noqa: F401 - fixture

ODD = 'we"ird col'
HEADER = ["id", "s", "t", "amt", ODD]
ROWS = [
    ["1", "Hello World", "hello world", "1234.5", "a b"],
    ["2", "  padded  ", "padded", "-0.005", "x"],
    ["3", None, "x", None, None],
    ["4", "", "", "0", ""],
    ["5", "a,b;c", "A,B;C", "1234567.891", "p,q"],
    ["6", "Zoë Ünï", "Zoe Uni", "-1234.565", "é"],
    ["7", "AB12-cd34", "ab12-CD34", "2.5", "77"],
    ["8", "100%", "50%", "0.125", "%"],
    ["9", "   ", "y", "-2.5", "z"],
]
S = [row[1] for row in ROWS]
T = [row[2] for row in ROWS]
FILLED = [s if s and s.strip() else None for s in S]  # what the steps read: a cell of nothing is no value


@pytest.fixture
def words(api):
    return api.table("words", HEADER, ROWS, {"amt": "decimal"})


def made(api, nid, op, params, *cols):
    """The columns the step made (or the ones named), then the step is undone."""
    before = api.names(nid)
    api.step(nid, op, params)
    names = api.names(nid)
    picked = list(cols) or [name for name in names if name not in before]
    found = [api.col(nid, name) for name in picked]
    api.post("/undo")
    assert api.names(nid) == before
    return found[0] if len(found) == 1 else found


def none(value):
    return value if value else None


# --- E1: parts of a text ---------------------------------------------------------------------------------


def cut(text, how):
    return None if text is None or text == "" else none(how(text))


@pytest.mark.parametrize(
    "params, how",
    [
        ({"part": "first", "n": 3}, lambda s: s[:3]),
        ({"part": "last", "n": 2}, lambda s: s[-2:]),
        ({"part": "first", "n": 400}, lambda s: s),
        ({"part": "from", "start": 2, "length": 3}, lambda s: s[1:4]),
        ({"part": "from", "start": 3}, lambda s: s[2:]),
        ({"part": "from", "start": 50}, lambda s: ""),
    ],
)  # fmt: skip
def test_characters_by_position_count_letters_not_bytes(api, words, params, how):
    assert made(api, words, "extract", {"col": "s", **params}) == [cut(s, how) for s in S]


def first_match(pattern, group=0):
    def how(text):
        found = re.search(pattern, text, re.ASCII)
        return found.group(group) if found else ""

    return how


@pytest.mark.parametrize(
    "params, how",
    [
        ({"part": "pattern", "pattern": r"(\d+)-", "group": 1}, first_match(r"(\d+)-", 1)),
        ({"part": "pattern", "pattern": r"(\d+)-"}, first_match(r"(\d+)-")),
        ({"part": "pattern", "pattern": r"\w+"}, first_match(r"\w+")),  # \w is the plain one: Zoë gives Zo
        ({"part": "pattern", "pattern": "[a-z]+"}, first_match("[a-z]+")),  # capitals are not ignored
        ({"part": "all", "pattern": r"\d+", "sep": "|"}, lambda s: "|".join(re.findall(r"\d+", s))),
        ({"part": "all", "pattern": r"\w+"}, lambda s: ", ".join(re.findall(r"\w+", s, re.ASCII))),
    ],
)  # fmt: skip
def test_patterns(api, words, params, how):
    assert made(api, words, "extract", {"col": "s", **params}) == [cut(s, how) for s in FILLED]


def test_the_older_markers_read_as_before(api, words):
    assert made(api, words, "extract", {"col": "s", "part": "before", "find": " "}) == ["Hello", None, None, None, None, "Zoë", None, None, None]
    assert made(api, words, "extract", {"col": "s", "part": "after", "find": ","}) == [None, None, None, None, "b;c", None, None, None, None]
    assert made(api, words, "extract", {"col": "s", "part": "between", "find": ",", "end": ";"})[4] == "b"
    assert made(api, words, "extract", {"col": "s", "find": " "})[0] == "Hello"  # no part: before


def test_a_part_of_a_number_and_of_a_column_with_a_quote_in_its_name(api, words):
    assert made(api, words, "extract", {"col": "amt", "part": "first", "n": 2})[:2] == ["12", "-0"]
    name = "o'k \"q\""
    api.step(words, "extract", {"col": ODD, "part": "first", "n": 1, "name": name})
    assert api.names(words)[-1] == name and api.col(words, name) == ["a", "x", None, None, "p", "é", "7", "%", "z"]


@pytest.mark.parametrize(
    "params",
    [
        {"part": "first", "n": 0}, {"part": "first", "n": -1}, {"part": "last", "n": 1.5}, {"part": "first"}, {"part": "from", "start": 0},
        {"part": "from", "start": 1, "length": 0}, {"part": "pattern", "pattern": "("}, {"part": "pattern", "pattern": ""}, {"part": "all", "pattern": "[a"},
        {"part": "pattern", "pattern": r"\d", "group": -1}, {"part": "middle"}, {"part": "pattern"},
    ],
)  # fmt: skip
def test_a_part_that_cannot_be_read_is_refused_in_words(api, words, params):
    api.refused_step(words, "extract", {"col": "s", **params})


# --- E2: clean text --------------------------------------------------------------------------------------


def test_sentence_case_accents_and_blank_if_empty(api, words):
    assert made(api, words, "text", {"cols": ["s"], "fn": "sentence"}, "s") == ["Hello world", "  padded  ", None, "", "A,b;c", "Zoë ünï", "Ab12-cd34", "100%", "   "]
    assert made(api, words, "text", {"cols": ["s"], "fn": "accents"}, "s") == [s if s != "Zoë Ünï" else "Zoe Uni" for s in S]
    assert made(api, words, "text", {"cols": ["s"], "fn": "blank"}, "s") == ["Hello World", "  padded  ", None, None, "a,b;c", "Zoë Ünï", "AB12-cd34", "100%", None]
    # no columns picked: every text column, and only those
    s, odd, amt = made(api, words, "text", {"fn": "accents"}, "s", ODD, "amt")
    assert s[5] == "Zoe Uni" and odd[5] == "e" and amt[0] == 1234.5


def test_the_older_ways_read_as_before(api, words):
    assert made(api, words, "text", {"cols": ["s"], "fn": "upper"}, "s")[5] == "ZOË ÜNÏ"
    assert made(api, words, "text", {"cols": ["s"], "fn": "lower"}, "s")[6] == "ab12-cd34"
    assert made(api, words, "text", {"cols": ["s"]}, "s")[1] == "padded"  # no fn: trim
    assert made(api, words, "text", {"cols": ["s"], "fn": "title"}, "s")[1] == "  Padded  "
    api.refused_step(words, "text", {"cols": ["amt"], "fn": "blank"})
    assert "nope" in api.refused_step(words, "text", {"cols": ["s"], "fn": "nope"})


# --- E3: each character ------------------------------------------------------------------------------------


def test_each_character_is_swapped_for_the_one_at_its_place(api, words):
    swap = str.maketrans("lo", "01")
    assert made(api, words, "replace", {"cols": ["s"], "find": "lo", "with": "01", "mode": "chars"}, "s") == [s if s is None else s.translate(swap) for s in S]
    assert made(api, words, "replace", {"cols": ["s"], "find": ",;", "with": "", "mode": "chars"}, "s")[4] == "abc"
    assert made(api, words, "replace", {"cols": ["s"], "find": "ëÜ", "with": "eU", "mode": "chars"}, "s")[5] == "Zoe Unï"
    # every text column when none is picked; the percent sign is a character like any other
    s, t, odd = made(api, words, "replace", {"find": "%", "with": "p", "mode": "chars"}, "s", "t", ODD)
    assert (s[7], t[7], odd[7]) == ("100p", "50p", "p")
    api.refused_step(words, "replace", {"cols": ["s"], "find": "abc", "with": "x", "mode": "chars"})
    api.refused_step(words, "replace", {"cols": ["s"], "find": "", "with": "", "mode": "chars"})


def test_the_older_ways_of_replacing_read_as_before(api, words):
    assert made(api, words, "replace", {"cols": ["s"], "find": "hello world", "with": "X"}, "s")[0] == "X"  # whole cell, capitals ignored
    assert made(api, words, "replace", {"cols": ["s"], "find": "o", "with": "0", "mode": "contains"}, "s")[0] == "Hell0 W0rld"
    assert made(api, words, "replace", {"cols": ["s"], "find": r"\d+", "with": "#", "mode": "regex"}, "s")[6:8] == ["AB#-cd#", "#%"]
    api.refused_step(words, "replace", {"cols": ["s"], "find": "(", "with": "#", "mode": "regex"})


# --- E4: split ---------------------------------------------------------------------------------------------


def pieces(parts: list[str], n: int) -> list:
    """The first n - 1 pieces, then the rest as it stood; empty pieces are blank."""
    return [none(part) for part in parts] + [None] * (n - len(parts))


def test_split_at_a_pattern(api, words):
    p, q, r = made(api, words, "split", {"col": "s", "mode": "pattern", "pattern": "[,;]", "into": ["p", "q", "r"]})
    assert (p[4], q[4], r[4]) == ("a", "b", "c") and (p[0], q[0], r[0]) == ("Hello World", None, None)
    p, q = made(api, words, "split", {"col": "s", "mode": "pattern", "pattern": "[,;]", "into": ["p", "q"]})
    assert (p[4], q[4]) == ("a", "b;c")  # the last column takes the rest
    a, b, c = made(api, words, "split", {"col": "s", "mode": "pattern", "pattern": r"\s+", "into": ["a", "b", "c"]})
    assert (a[0], b[0], c[0]) == ("Hello", "World", None) and (a[1], b[1], c[1]) == (None, "padded", None)
    assert p[2] is None and p[3] is None
    # a bracketed part in the pattern: the last column is still the rest of the cell, not the separator
    p, q = made(api, words, "split", {"col": "s", "mode": "pattern", "pattern": "(,|;)", "into": ["p", "q"]})
    assert (p[4], q[4]) == ("a", "b;c")
    p, q, r = made(api, words, "split", {"col": "s", "mode": "pattern", "pattern": r"(?P<sep>[,;])|(\s)", "into": ["p", "q", "r"]})
    assert (p[4], q[4], r[4]) == ("a", "b", "c") and (p[0], q[0], r[0]) == ("Hello", "World", None)


def test_split_every_n_characters(api, words):
    w1, w2 = made(api, words, "split", {"col": "s", "mode": "width", "width": 4, "into": ["w1", "w2"]})
    assert w1 == [cut(s, lambda s: s[:4]) for s in S] and w2 == [cut(s, lambda s: s[4:]) for s in S]
    four = made(api, words, "split", {"col": "s", "mode": "width", "width": 4, "into": ["w1", "w2", "w3", "w4"]})
    assert [column[0] for column in four] == ["Hell", "o Wo", "rld", None] and [column[5] for column in four] == ["Zoë ", "Ünï", None, None]


def test_the_older_split_reads_as_before(api, words):
    p, q = made(api, words, "split", {"col": "s", "by": ",", "into": ["p", "q"]})
    assert (p[4], q[4]) == ("a", "b;c") and (p[0], q[0]) == ("Hello World", None)


@pytest.mark.parametrize(
    "params",
    [
        {"mode": "width", "width": 0, "into": ["a", "b"]}, {"mode": "width", "width": 2.5, "into": ["a", "b"]}, {"mode": "pattern", "pattern": "(", "into": ["a", "b"]},
        {"mode": "pattern", "pattern": "", "into": ["a", "b"]}, {"mode": "width", "width": 2, "into": ["a", "a"]}, {"mode": "width", "width": 2, "into": []}, {"mode": "letters", "into": ["a", "b"]},
    ],
)  # fmt: skip
def test_a_split_that_cannot_be_read_is_refused_in_words(api, words, params):
    api.refused_step(words, "split", {"col": "s", **params})


# --- E5: encode and decode ----------------------------------------------------------------------------------


def test_encode(api, words):
    assert made(api, words, "encode", {"cols": ["s"], "fn": "url"}, "s") == [s and quote(s, safe="-_.~") for s in FILLED]
    assert made(api, words, "encode", {"cols": ["s"], "fn": "base64"}, "s") == [s and base64.b64encode(s.encode()).decode() for s in FILLED]
    assert made(api, words, "encode", {"cols": ["s"], "fn": "hex"}, "s") == [s and s.encode().hex().upper() for s in FILLED]


@pytest.mark.parametrize("there, back", [("url", "unurl"), ("base64", "unbase64"), ("hex", "unhex")])
def test_decode_brings_the_text_back(api, words, there, back):
    api.step(words, "encode", {"cols": ["s", ODD], "fn": there, "name": "enc"})
    assert api.names(words) == ["id", "s", "s_enc", "t", "amt", ODD, ODD + "_enc"]
    api.step(words, "encode", {"cols": ["s_enc", ODD + "_enc"], "fn": back})
    assert api.col(words, "s_enc") == FILLED and api.col(words, ODD + "_enc") == ["a b", "x", None, None, "p,q", "é", "77", "%", "z"]


def test_a_cell_that_is_not_base64_or_hex_is_blank_and_nothing_fails(api, words):
    assert made(api, words, "encode", {"cols": ["s"], "fn": "unbase64"}, "s") == [None] * 9
    assert made(api, words, "encode", {"cols": ["s"], "fn": "unhex"}, "s") == [None] * 9
    nid = api.table("codes", ["c"], [["4869"], ["48 69"], ["486"], ["zz"], ["FFFE"], [None]])
    assert made(api, nid, "encode", {"cols": ["c"], "fn": "unhex"}, "c") == ["Hi", None, None, None, None, None]  # FFFE is not text
    nid = api.table("b", ["c"], [["SGk="], ["SGk"], ["!!"], ["//4="], [None]])
    assert made(api, nid, "encode", {"cols": ["c"], "fn": "unbase64"}, "c")[::2] == ["Hi", None, None]
    assert "rot13" in api.refused_step(words, "encode", {"cols": ["s"], "fn": "rot13"})
    api.refused_step(words, "encode", {"cols": ["nope"], "fn": "url"})


# --- E6: how close two texts are -------------------------------------------------------------------------------


def edits(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def apart(a, b):
    return None if a is None or b is None else edits(a.lower(), b.lower())


def score(a, b):
    return None if a is None or b is None else 1 - edits(a.lower(), b.lower()) / max(len(a), len(b))


def test_edits_between_two_columns_ignore_capitals_and_count_letters(api, words):
    other = [none(t) for t in T]
    assert made(api, words, "similar", {"col": "s", "to": "t"}) == [apart(a, b) for a, b in zip(FILLED, other)] == [0, 4, None, None, 0, 3, 0, 2, None]
    found = made(api, words, "similar", {"col": "s", "to": "t", "how": "score"})
    assert all(close(a, b) for a, b in zip(found, [score(a, b) for a, b in zip(FILLED, other)])) and found[1] == 0.6


def test_edits_against_a_typed_text(api, words):
    assert made(api, words, "similar", {"col": "s", "against": "text", "text": "hello"}) == [apart(s, "hello") for s in FILLED]
    found = made(api, words, "similar", {"col": "s", "against": "text", "text": "Hello World", "how": "score"})
    assert all(close(a, b) for a, b in zip(found, [score(s, "Hello World") for s in FILLED])) and found[0] == 1
    assert all(value is None or 0 <= value <= 1 for value in found)
    api.refused_step(words, "similar", {"col": "s", "against": "text", "text": ""})
    api.refused_step(words, "similar", {"col": "s", "to": "zz"})
    api.refused_step(words, "similar", {"col": "s", "to": "t", "how": "sound"})


# --- E7: a number written out ------------------------------------------------------------------------------------


def test_a_number_as_text_rounds_a_half_away_from_zero_and_never_writes_minus_zero(api, words):
    assert made(api, words, "number_text", {"cols": ["amt"]}) == ["1,234.50", "-0.01", None, "0.00", "1,234,567.89", "-1,234.57", "2.50", "0.13", "-2.50"]
    assert made(api, words, "number_text", {"cols": ["amt"], "places": 0}) == ["1,235", "0", None, "0", "1,234,568", "-1,235", "3", "0", "-3"]
    assert made(api, words, "number_text", {"cols": ["amt"], "places": 1, "before": "$", "after": " USD"}) == [
        "$1,234.5 USD", "$0.0 USD", None, "$0.0 USD", "$1,234,567.9 USD", "-$1,234.6 USD", "$2.5 USD", "$0.1 USD", "-$2.5 USD",
    ]  # fmt: skip
    assert made(api, words, "number_text", {"cols": ["amt"], "places": 3, "thousands": False}) == ["1234.500", "-0.005", None, "0.000", "1234567.891", "-1234.565", "2.500", "0.125", "-2.500"]
    assert made(api, words, "number_text", {"cols": {"families": ["int", "decimal"]}, "places": 0})[0] == "1,235"


def test_whole_numbers_as_text(api):
    nid = api.table("n", ["k"], [["0"], ["-7"], ["999"], ["1000"], ["-1234567"], [None]], {"k": "int"})
    assert made(api, nid, "number_text", {"cols": ["k"], "places": 0}) == ["0", "-7", "999", "1,000", "-1,234,567", None]
    assert made(api, nid, "number_text", {"cols": ["k"], "before": "(", "after": ")"}) == ["(0.00)", "-(7.00)", "(999.00)", "(1,000.00)", "-(1,234,567.00)", None]


@pytest.mark.parametrize("params", [{"cols": ["amt"], "places": -1}, {"cols": ["amt"], "places": 1.5}, {"cols": ["s"]}, {"cols": ["amt"], "places": 40}, {"cols": []}, {"cols": ["amt"], "thousands": "yes"}])
def test_a_number_as_text_that_cannot_be_read_is_refused_in_words(api, words, params):
    api.refused_step(words, "number_text", params)


# --- E8: ids -----------------------------------------------------------------------------------------------------


def sha(*cells) -> str:
    return hashlib.sha256("\x1f".join(cell or "" for cell in cells).encode()).hexdigest()


def test_an_id_from_columns_is_the_same_for_the_same_values(api, words):
    assert made(api, words, "make_id", {"cols": ["s", "t"]}) == [sha(s, none(t)) for s, t in zip(FILLED, T)]
    twins = api.table("twins", ["a", "b"], [["ab", "c"], ["a", "bc"], ["ab", "c"], [None, "abc"], ["", "abc"], ["abc", None]])
    ids = made(api, twins, "make_id", {})
    assert ids == [sha("ab", "c"), sha("a", "bc"), sha("ab", "c"), sha("", "abc"), sha("", "abc"), sha("abc", "")]
    assert ids[0] == ids[2] and len({ids[0], ids[1], ids[3], ids[5]}) == 4  # the cells are kept apart
    api.step(twins, "make_id", {"cols": ["a"], "name": "key"})
    assert api.names(twins) == ["a", "b", "key"] and api.col(twins, "key")[0] == sha("ab")


def test_a_random_id_stays_with_its_row(api, words):
    api.step(words, "make_id", {"how": "random", "name": "rid"})
    first = dict(zip(api.col(words, "id"), api.col(words, "rid")))
    assert len(set(first.values())) == 9 and all(re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", value) for value in first.values())
    api.step(words, "sort", {"by": [{"col": "amt", "dir": "desc"}]})
    api.step(words, "filter", {"where": {"col": "amt", "op": ">", "value": 0}})
    assert api.col(words, "id") == ["5", "1", "7", "8"] and dict(zip(api.col(words, "id"), api.col(words, "rid"))) == {k: first[k] for k in "5178"}
    # a filter put in front of it changes no id either
    api.post(f"/nodes/{words}/steps", {"op": "filter", "params": {"where": {"col": "id", "op": "!=", "value": "1"}}, "at": 1})
    assert dict(zip(api.col(words, "id"), api.col(words, "rid"))) == {k: first[k] for k in "578"}
    api.post("/undo")
    api.post("/redo")
    assert dict(zip(api.col(words, "id"), api.col(words, "rid"))) == {k: first[k] for k in "578"}


@pytest.mark.parametrize("params", [{"cols": ["zz"]}, {"how": "nope"}, {"cols": []}])
def test_an_id_that_cannot_be_made_is_refused_in_words(api, words, params):
    api.refused_step(words, "make_id", params)


# --- no rows; a step in the middle of a path ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "op, params",
    [
        ("extract", {"col": "s", "part": "pattern", "pattern": r"\d+"}), ("text", {"cols": ["s"], "fn": "sentence"}), ("replace", {"cols": ["s"], "find": "ab", "with": "cd", "mode": "chars"}),
        ("split", {"col": "s", "mode": "width", "width": 2, "into": ["a", "b"]}), ("encode", {"cols": ["s"], "fn": "base64", "name": "e"}), ("similar", {"col": "s", "against": "text", "text": "x", "how": "score"}),
        ("number_text", {"cols": ["n"]}), ("make_id", {}), ("make_id", {"how": "random"}),
    ],
)  # fmt: skip
def test_the_text_steps_on_a_table_with_no_rows(api, op, params):
    nid = api.table("none", ["s", "n"], [], None)
    api.step(nid, "set_types", {"columns": {"n": "decimal"}})
    api.step(nid, op, params)
    assert api.rows(nid) == [] and api.status(nid)["rows"] == 0


def test_a_text_step_in_the_middle_is_edited_switched_off_and_undone(api, words):
    first = api.step(words, "extract", {"col": "s", "part": "first", "n": 3, "name": "head"})
    api.step(words, "filter", {"where": {"col": "head", "op": "in", "value": ["HEL", "LD"]}})
    assert api.col(words, "id") == []  # "in" is exact: Hel is not HEL
    mid = api.post(f"/nodes/{words}/steps", {"op": "text", "params": {"cols": ["head"], "fn": "upper"}, "at": 2})["step_id"]
    assert [step["op"] for step in api.case.recipe["nodes"][words]["steps"]] == ["set_types", "extract", "text", "filter"]
    assert api.col(words, "id") == ["1"]
    assert api.col(words, "head", at=mid) == ["HEL", "  P", None, None, "A,B", "ZOË", "AB1", "100", "   "]
    # edited: the step before now makes another text, and the filter after it finds it
    state = api.ok(api.client.patch(f"{api.base}/nodes/{words}/steps/{first}", json={"params": {"col": "s", "part": "last", "n": 2, "name": "head"}}))
    assert state["nodes"][words]["status"] == "ok" and api.col(words, "id") == ["1"] and api.col(words, "head") == ["LD"]
    assert api.col(words, "head", at=mid)[:2] == ["LD", "  "] and api.col(words, "head", at=first)[0] == "ld"
    # the middle step switched off: the rows are as if it were not there
    api.ok(api.client.patch(f"{api.base}/nodes/{words}/steps/{mid}", json={"enabled": False}))
    assert api.status(words)["status"] == "ok" and api.col(words, "id") == []
    api.post("/undo")
    assert api.col(words, "id") == ["1"]
    # the first step switched off: the column the later steps read is gone, and the table says which step fails
    state = api.ok(api.client.patch(f"{api.base}/nodes/{words}/steps/{first}", json={"enabled": False}))
    status = state["nodes"][words]
    assert status["status"] != "ok" and "head" in plain(status["error"]["message"]) and status["error"].get("step_id") == mid
    api.post("/undo")
    assert api.status(words)["status"] == "ok" and api.col(words, "head") == ["LD"]
    api.post("/undo")
    assert api.col(words, "id") == ["1"] and api.col(words, "head") == ["HEL"]
    api.post("/redo")
    assert api.col(words, "head") == ["LD"]
