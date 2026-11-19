"""Text (gap list E1-E8): parts and patterns of a text, more text functions, per-character replace,
split by pattern or width, encode / decode, text similarity, a number as text, ids - each against
the same thing done in plain Python (re, urllib, base64, hashlib, unicodedata, str)."""

from __future__ import annotations

import base64
import hashlib
import re
import unicodedata
import uuid
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import quote, unquote

import pytest

from app import engine, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, column, names, rids

HEADER = ["n", "txt", "other", "num", "whole", "day"]
ROWS = [
    ["1", "Hello World", "hello world", "1234567.891", "1234567", "2026-01-05"],
    ["2", "ab-12-cd-345", "ab-12-cd", "-0.004", "-42", "2026-01-06"],
    ["3", None, "x", None, None, None],
    ["4", "", "", "0", "0", "2026-01-07"],
    ["5", "Crème brûlée, s'il vous plaît", "creme brulee", "-1234.5", "1000", "2026-01-08"],
    ["6", "a  b\tc", "a b c", "2.5", "7", "2026-01-09"],
    ["7", "   ", "kitten", "999.995", "999999999999", "2026-01-10"],
    ["8", "sitting", "KITTEN", "0.125", "-1", "2026-01-11"],
    ["9", "MARTHA x9y8", "marhta", "12", "12", "2026-01-12"],
    ["10", "éa", "ea", "1000", "5", "2026-01-13"],
]
TYPES = {"num": "decimal", "whole": "int", "day": "date"}
TXT = [row[1] for row in ROWS]
OTHER = [row[2] for row in ROWS]
NUM = [None if row[3] is None else float(row[3]) for row in ROWS]
WHOLE = [None if row[4] is None else int(row[4]) for row in ROWS]


@pytest.fixture
def nid(case) -> str:
    return add_table(case, "words", HEADER, ROWS, types=TYPES)


def blank(cell: str | None) -> bool:
    return cell is None or not cell.strip()


def made(case, nid, op: str, **params) -> list:
    before = names(case, nid)
    add_step(case, nid, op, **params)
    new = [name for name in names(case, nid) if name not in before]
    assert len(new) == 1, new
    return column(case, nid, new[0])


def said(case, nid) -> str:
    return steps.describe(case.recipe["nodes"][nid]["steps"][-1])


def or_blank(text: str | None) -> str | None:
    return text or None


# ---------------------------------------------------------------- E1: parts and patterns


@pytest.mark.parametrize("n", [1, 3, 50])
def test_first_and_last_characters(case, nid, n):
    assert made(case, nid, "extract", col="txt", part="first", n=n) == [None if cell is None else or_blank(cell[:n]) for cell in TXT]
    assert said(case, nid) == f"Left {n} of txt"
    assert made(case, nid, "extract", col="txt", part="last", n=n, name="tail") == [None if cell is None else or_blank(cell[-n:]) for cell in TXT]
    assert said(case, nid) == f"Right {n} of txt as tail"


@pytest.mark.parametrize("start, length", [(1, 2), (4, 5), (7, None), (2, 1), (40, 3)])
def test_from_a_position(case, nid, start, length):
    def cut(cell):
        return or_blank(cell[start - 1 :] if length is None else cell[start - 1 : start - 1 + length])

    params = {"length": length} if length else {}
    assert made(case, nid, "extract", col="txt", part="from", start=start, **params) == [None if cell is None else cut(cell) for cell in TXT]
    assert made(case, nid, "extract", col="whole", part="from", start=start, **params, name="digits") == [
        None if n is None else or_blank(str(n)[start - 1 :] if length is None else str(n)[start - 1 : start - 1 + length]) for n in WHOLE
    ]


@pytest.mark.parametrize("pattern, group", [(r"\d+", 0), (r"([a-z]+)-(\d+)", 2), (r"([a-z]+)-(\d+)", 1), (r"[A-Z]\w*", 0), (r"(é)|(è)", 2), (r"(x)", 1)])  # a part the pattern has not is refused: parity/test_units_audit.py
def test_the_first_match_of_a_pattern(case, nid, pattern, group):
    def first(cell):
        found = re.search(pattern, cell, re.ASCII)  # in a pattern \w, \d and \s are the plain ASCII ones
        if found is None or group > found.re.groups:
            return None
        return or_blank(found.group(group))

    assert made(case, nid, "extract", col="txt", part="pattern", pattern=pattern, group=group) == [None if cell is None else first(cell) for cell in TXT]


@pytest.mark.parametrize("pattern, sep", [(r"\d+", ", "), (r"[A-Z]", ""), (r"[aeiouéèû]", "|"), (r"\w+", " / ")])
def test_every_match_of_a_pattern(case, nid, pattern, sep):
    want = [None if cell is None else or_blank(sep.join(re.findall(pattern, cell, re.ASCII))) for cell in TXT]
    assert made(case, nid, "extract", col="txt", part="all", pattern=pattern, sep=sep) == want
    assert said(case, nid) == f'All regex matches "{pattern}" in txt'


def test_parts_that_cannot_be_read_are_refused(case, nid):
    bad = [
        {"part": "first"}, {"part": "first", "n": 0}, {"part": "last", "n": 1.5}, {"part": "from"}, {"part": "from", "start": 0},
        {"part": "from", "start": 1, "length": 0}, {"part": "pattern"}, {"part": "pattern", "pattern": "("}, {"part": "pattern", "pattern": "a", "group": -1},
        {"part": "all", "pattern": "a", "sep": 3}, {"part": "middle"},
    ]  # fmt: skip
    for params in bad:
        with pytest.raises(UserError):
            add_step(case, nid, "extract", col="txt", **params)
    assert made(case, nid, "extract", col="txt", part="between", find="-", end="-") == [None, "12", None, None, None, None, None, None, None, None]


# ---------------------------------------------------------------- E2: more text functions


def test_sentence_case_accents_and_blank_if_empty(case, nid):
    add_step(case, nid, "text", cols=["txt"], fn="sentence")
    assert column(case, nid, "txt") == [None if cell is None else cell[:1].upper() + cell[1:].lower() for cell in TXT]
    assert said(case, nid) == "Sentence case txt"
    steps.update_step(case, nid, case.recipe["nodes"][nid]["steps"][-1]["id"], params={"cols": ["txt"], "fn": "accents"})
    plain = lambda cell: "".join(ch for ch in unicodedata.normalize("NFD", cell) if unicodedata.category(ch) != "Mn")  # noqa: E731
    assert column(case, nid, "txt") == [None if cell is None else plain(cell) for cell in TXT]
    assert column(case, nid, "txt")[4] == "Creme brulee, s'il vous plait" and said(case, nid) == "Strip accents in txt"
    steps.update_step(case, nid, case.recipe["nodes"][nid]["steps"][-1]["id"], params={"fn": "blank"})
    assert column(case, nid, "txt") == [None if blank(cell) else cell for cell in TXT]  # filled cells are left exactly as they are
    assert column(case, nid, "other") == [None if blank(cell) else cell for cell in OTHER]
    assert said(case, nid) == "Empty to null in all text columns"
    shown = engine.preview(case, nid, "text", {"cols": ["txt"], "fn": "blank"})
    assert shown["ok"]


# ---------------------------------------------------------------- E3: each character


@pytest.mark.parametrize("find, to", [("lo-", "01_"), ("aeé", "AEE"), ("abc", ""), (" \t", "__"), ("'", "’")])
def test_replace_each_character(case, nid, find, to):
    table = str.maketrans(find, to) if to else str.maketrans("", "", find)
    add_step(case, nid, "replace", cols=["txt"], find=find, mode="chars", **{"with": to})
    assert column(case, nid, "txt") == [None if cell is None else cell.translate(table) for cell in TXT]
    assert column(case, nid, "other") == OTHER
    assert said(case, nid) == f'Replace characters "{find}" with "{to or ""}" in txt'


def test_each_character_needs_one_new_character_each(case, nid):
    for to in ("x", "xyzw"):
        with pytest.raises(UserError, match="one new character"):
            add_step(case, nid, "replace", find="abc", mode="chars", **{"with": to})
    add_step(case, nid, "replace", find="LOW", mode="chars", **{"with": "123"})  # capitals always count here; every text column
    assert column(case, nid, "txt")[0] == "Hello 3orld" and column(case, nid, "other")[7] == "KITTEN"


# ---------------------------------------------------------------- E4: split by pattern or width


def pieces(parts: list[str], rest: str | None, count: int) -> list[str | None]:
    """The first count - 1 parts, then whatever is left; nothing there or nothing in it: a blank."""
    out = [or_blank(part) for part in parts[: count - 1]]
    out += [None] * (count - 1 - len(out))
    return [*out, or_blank(rest)]


@pytest.mark.parametrize("pattern", [r"-", r"\s+", r"[-,]\s*", r"\d+", r"l+"])
@pytest.mark.parametrize("count", [1, 2, 3])
def test_split_at_a_pattern(case, nid, pattern, count):
    into = [f"p{i}" for i in range(1, count + 1)]
    add_step(case, nid, "split", col="txt", mode="pattern", pattern=pattern, into=into)
    want = []
    for cell in TXT:
        if cell is None:
            want.append((None,) * count)
            continue
        parts = re.split(pattern, cell, maxsplit=count - 1, flags=re.ASCII) if count > 1 else [cell]
        want.append(tuple(pieces(parts[: count - 1], parts[count - 1] if len(parts) >= count else None, count)))
    assert list(zip(*(column(case, nid, name) for name in into))) == want
    assert said(case, nid) == f'Split txt by regex "{pattern}" into {", ".join(into)}'
    assert names(case, nid)[1 : 2 + count] == ["txt", *into]


@pytest.mark.parametrize("width, count", [(1, 2), (3, 2), (4, 3), (5, 1), (100, 2)])
def test_split_every_n_characters(case, nid, width, count):
    into = [f"w{i}" for i in range(1, count + 1)]
    add_step(case, nid, "split", col="txt", mode="width", width=width, into=into)
    want = []
    for cell in TXT:
        if cell is None:
            want.append((None,) * count)
            continue
        chunks = [cell[at : at + width] for at in range(0, len(cell), width)]
        want.append(tuple(pieces(chunks, cell[(count - 1) * width :], count)))
    assert list(zip(*(column(case, nid, name) for name in into))) == want
    assert said(case, nid) == f"Split txt at fixed width {width} into {', '.join(into)}"


def test_a_split_saved_before_reads_the_same_and_bad_settings_are_refused(case, nid):
    add_step(case, nid, "split", col="txt", by="-", into=["a", "b"])
    assert column(case, nid, "a")[1] == "ab" and column(case, nid, "b")[1] == "12-cd-345" and said(case, nid) == 'Split txt by "-" into a, b'
    for params in ({"mode": "pattern"}, {"mode": "pattern", "pattern": "["}, {"mode": "width"}, {"mode": "width", "width": 0}, {"mode": "words"}, {"mode": "text"}):
        with pytest.raises(UserError):
            add_step(case, nid, "split", col="txt", into=["c", "d"], **params)


# ---------------------------------------------------------------- E5: encode / decode


def python_encode(fn: str, cell: str) -> str | None:
    try:
        if fn == "url":
            return quote(cell, safe="-_.~")
        if fn == "unurl":
            return unquote(cell, errors="strict")
        if fn == "base64":
            return base64.b64encode(cell.encode()).decode()
        if fn == "unbase64":
            return base64.b64decode(cell, validate=True).decode()
        if fn == "hex":
            return cell.encode().hex().upper()
        return bytes.fromhex(cell).decode()
    except (ValueError, UnicodeDecodeError):
        return None  # not Base64, not hex, or not text once decoded


@pytest.mark.parametrize("fn, back", [("url", "unurl"), ("base64", "unbase64"), ("hex", "unhex")])
def test_encode_and_back(case, nid, fn, back):
    want = [None if blank(cell) else python_encode(fn, cell) for cell in TXT]
    assert made(case, nid, "encode", cols=["txt"], fn=fn, name="coded") == want
    assert want[0] == {"url": "Hello%20World", "base64": "SGVsbG8gV29ybGQ=", "hex": "48656C6C6F20576F726C64"}[fn]
    add_step(case, nid, "encode", cols=["coded"], fn=back)  # in place
    assert column(case, nid, "coded") == [None if blank(cell) else cell for cell in TXT]
    assert said(case, nid).endswith(" decode coded")


@pytest.mark.parametrize("fn", ["unbase64", "unhex", "unurl"])
def test_what_cannot_be_decoded_is_blank(case, fn):
    cells = ["aGk=", "6869", "a%20b%C3%A9", "@@@", "zz", "/w==", "FF", "68 69", "a+b", "%zz", None]
    nid = add_table(case, "coded", ["n", "c"], [[str(i), cell] for i, cell in enumerate(cells)])
    want = [None if cell is None else python_encode(fn, cell) for cell in cells]
    if fn == "unurl":
        want[9] = None  # a % that starts no code cannot be decoded: blank, as SPEC 15.7 says (defects-audit 2)
    if fn == "unhex":
        want[7] = None  # no spaces between the pairs
    add_step(case, nid, "encode", cols=["c"], fn=fn)
    assert column(case, nid, "c") == want


def test_encode_several_columns_and_other_kinds(case, nid):
    add_step(case, nid, "encode", cols=["whole", "day"], fn="hex", name="hex")
    assert column(case, nid, "whole_hex") == [None if n is None else str(n).encode().hex().upper() for n in WHOLE]
    assert column(case, nid, "day_hex")[0] == "2026-01-05".encode().hex().upper()
    assert said(case, nid) == "Hex encode whole, day as hex"
    with pytest.raises(UserError):
        add_step(case, nid, "encode", cols=["txt"], fn="rot13")
    with pytest.raises(UserError):
        add_step(case, nid, "encode", fn="url")


# ---------------------------------------------------------------- E6: how close two texts are


def edits(a: str, b: str) -> int:
    """The fewest single characters to add, drop or swap for another (Levenshtein), row by row."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, start=1):
        new = [i]
        for j, y in enumerate(b, start=1):
            new.append(min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y)))
        row = new
    return row[-1]


def score(a: str, b: str) -> float:
    """1 minus the edits over the length of the longer text."""
    return 1 - edits(a, b) / max(len(a), len(b))


def test_the_python_copies_know_the_textbook_cases():
    assert edits("kitten", "sitting") == 3 and edits("", "abc") == 3 and edits("flaw", "lawn") == 2 and edits("é", "e") == 1
    assert score("kitten", "sitting") == pytest.approx(4 / 7) and score("abc", "abc") == 1 and score("abc", "xyz") == 0


def test_edits_between_two_columns(case, nid):
    want = [None if blank(a) or blank(b) else edits(a.lower(), b.lower()) for a, b in zip(TXT, OTHER)]
    assert made(case, nid, "similar", col="txt", against="column", to="other", how="edits") == want
    assert want[0] == 0 and want[7] == 3  # capitals are ignored: "Hello World" is "hello world"; sitting / KITTEN
    assert want[4] == 20 and want[9] == 1  # an accent is one character, not the two or three it is stored as
    assert said(case, nid) == "Levenshtein distance of txt and other"
    assert names(case, nid)[2] == "txt_edits"


def test_a_score_against_another_column(case, nid):
    want = [None if blank(a) or blank(b) else score(a.lower(), b.lower()) for a, b in zip(TXT, OTHER)]
    got = made(case, nid, "similar", col="txt", to="other", how="score", name="close")
    assert [g is None for g in got] == [w is None for w in want]
    assert [round(g, 9) for g in got if g is not None] == [round(w, 9) for w in want if w is not None]
    assert got[0] == 1.0 and 0 < got[8] < 1 and said(case, nid) == "Similarity of txt and other as close"


@pytest.mark.parametrize("typed", ["hello world", "KITTEN", "é"])
def test_against_a_typed_text(case, nid, typed):
    want = [None if blank(a) else edits(a.lower(), typed.lower()) for a in TXT]
    assert made(case, nid, "similar", col="txt", against="text", text=typed) == want
    assert said(case, nid) == f'Levenshtein distance of txt and "{typed}"'
    got = made(case, nid, "similar", col="txt", against="text", text=typed, how="score")
    assert [None if g is None else round(g, 9) for g in got] == [None if blank(a) else round(score(a.lower(), typed.lower()), 9) for a in TXT]


def test_similarity_of_numbers_as_written_and_what_is_refused(case, nid):
    assert made(case, nid, "similar", col="whole", against="text", text="1234567")[:2] == [0, edits("-42", "1234567")]
    for params in ({"against": "text"}, {"against": "text", "text": "  "}, {"against": "column"}, {"to": "nowhere"}, {"to": "other", "how": "sound"}):
        with pytest.raises(UserError):
            add_step(case, nid, "similar", col="txt", **params)


# ---------------------------------------------------------------- E7: a number as text


def written(number: float | int | None, places: int, thousands: bool, before: str = "", after: str = "") -> str | None:
    if number is None:
        return None
    # a half goes away from zero, like the Round step (the number as it is held, so 1.005 stays below the half)
    rounded = Decimal(number).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    text = format(rounded, f"{',' if thousands else ''}.{places}f") if places or isinstance(number, float) else format(number, "," if thousands else "")
    sign = ""
    if text.startswith("-"):
        text = text[1:]
        sign = "-" if any(ch in "123456789" for ch in text) else ""  # minus nothing is nothing
    return f"{sign}{before}{text}{after}"


@pytest.mark.parametrize("places, thousands", [(2, True), (0, True), (3, False), (1, False), (12, True)])
def test_a_number_written_out(case, nid, places, thousands):
    got = made(case, nid, "number_text", cols=["num"], places=places, thousands=thousands)
    assert got == [written(n, places, thousands) for n in NUM]
    assert names(case, nid)[3:5] == ["num", "num_text"]
    assert said(case, nid) == f"Format number num, {places} decimal{'' if places == 1 else 's'}"


def test_the_written_numbers_read_as_expected(case, nid):
    assert made(case, nid, "number_text", cols=["num"]) == [
        "1,234,567.89", "0.00", None, "0.00", "-1,234.50", "2.50", "1,000.00", "0.13", "12.00", "1,000.00",
    ]  # fmt: skip  (defaults: 2 places, thousands separators; 0.125 is held exactly at the half and goes away from zero)
    got = made(case, nid, "number_text", cols=["num"], places=1, before="$", after=" USD", name="price")
    assert got == [written(n, 1, True, "$", " USD") for n in NUM] and got[4] == "-$1,234.5 USD" and got[1] == "$0.0 USD"


def test_whole_numbers_are_written_from_the_number_itself(case, nid):
    assert made(case, nid, "number_text", cols=["whole"], places=0) == [written(n, 0, True) for n in WHOLE]
    assert column(case, nid, "whole_text")[6] == "999,999,999,999"
    assert made(case, nid, "number_text", cols=["whole"], places=0, thousands=False, name="plain") == [None if n is None else str(n) for n in WHOLE]
    add_step(case, nid, "number_text", cols=["num", "whole"], places=2, name="txt2")
    assert column(case, nid, "whole_txt2") == [written(None if n is None else float(n), 2, True) for n in WHOLE]
    assert column(case, nid, "num_txt2") == [written(n, 2, True) for n in NUM]
    for params in ({"cols": ["txt"]}, {"cols": ["num"], "places": -1}, {"cols": ["num"], "places": 13}, {"cols": ["num"], "thousands": "yes"}, {"cols": ["num"], "before": 3}):
        with pytest.raises(UserError):
            add_step(case, nid, "number_text", **params)


# ---------------------------------------------------------------- E8: ids


def cell_text(position: int, name: str) -> str:
    """A cell as the id reads it: its text, a number or a date as the table shows it, nothing for a blank."""
    if name == "num":
        return "" if NUM[position] is None else str(NUM[position])
    cell = ROWS[position][HEADER.index(name)]
    return "" if blank(cell) else cell


@pytest.mark.parametrize("cols", [["txt"], ["n", "txt"], ["whole", "day", "other"], ["num"], None])
def test_an_id_from_columns(case, nid, cols):
    picked = cols or HEADER
    want = [hashlib.sha256("\x1f".join(cell_text(i, name) for name in picked).encode()).hexdigest() for i in range(len(ROWS))]
    got = made(case, nid, "make_id", how="columns", **({"cols": cols} if cols else {}))
    assert got == want and names(case, nid)[-1] == "id"
    assert said(case, nid) == (f"Generate ID: hash of {', '.join(cols)}" if cols else "Generate ID: hash of all columns")


def test_the_same_values_give_the_same_id_and_other_values_another(case, nid):
    got = made(case, nid, "make_id", cols=["other"], name="key")
    again = add_table(case, "more", ["other", "x"], [["kitten", "1"], ["KITTEN", "2"], [None, "3"], ["", "4"]])
    add_step(case, again, "make_id", cols=["other"], name="key")
    there = column(case, again, "key")
    assert there[0] == got[6] and there[1] == got[7] and there[0] != there[1]  # capitals count
    assert there[2] == there[3] == got[3]  # a blank cell and an empty one are the same nothing
    assert len(set(got)) == len({cell or "" for cell in OTHER})


def test_an_id_per_row_stays_with_the_row(case, nid):
    got = made(case, nid, "make_id", how="random", name="uid")
    assert len(set(got)) == len(ROWS) and all(str(uuid.UUID(value)) == value for value in got)
    assert said(case, nid) == "Generate ID: UUID as uid"
    by_row = dict(zip(rids(case, nid), got))
    steps.add_step(case, nid, "sort", {"by": [{"col": "txt", "dir": "desc"}]}, at=1)  # the table is built again, in another order
    steps.add_step(case, nid, "filter", {"where": {"col": "whole", "op": ">", "value": 0}}, at=1)
    assert dict(zip(rids(case, nid), column(case, nid, "uid"))) == {rid: value for rid, value in by_row.items() if rid in rids(case, nid)}
    assert 0 < len(rids(case, nid)) < len(ROWS)
    with pytest.raises(UserError):
        add_step(case, nid, "make_id", how="sequence")
    with pytest.raises(UserError):
        add_step(case, nid, "make_id", cols=["nowhere"])


def test_edits_are_counted_in_characters_in_any_alphabet(case):
    pairs = [
        ("съешь же ещё этих мягких французских булок, да выпей чаю", "съешь ещё этих мягких французких булок да выпей чаю!"),  # 30+ odd characters
        ("αβγδεζηθικλμνξοπρστυφχψω", "αβγδεζηθικλμνξοπρστυφχψ"),
        ("naïve café", "naive cafe"),
        ("日本語のテキスト", "日本語テキスト"),
        ("tab\x01here é", "tab here e"),  # holds one of the stand-in characters itself
        ("plain", "plane"),
    ]
    assert len({ch for ch in pairs[0][0] + pairs[0][1] if ord(ch) > 127}) > 26
    nid = add_table(case, "alphabets", ["n", "a", "b"], [[str(i), a, b] for i, (a, b) in enumerate(pairs)])
    assert made(case, nid, "similar", col="a", to="b") == [edits(a.lower(), b.lower()) for a, b in pairs]
    got = made(case, nid, "similar", col="a", to="b", how="score")
    assert [round(value, 9) for value in got] == [round(score(a.lower(), b.lower()), 9) for a, b in pairs]
