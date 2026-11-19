"""Fix 3: the "clean" text operation removes everything infer counts as a stray space when it lists
a column under "tidy", so the tidy step added at import really fixes the cells infer flagged."""

from __future__ import annotations

import re
import unicodedata

import pytest

from app import engine, infer, typeparse
from tests.helpers import add_step, add_table, column

JOINERS = "\u200c\u200d"  # they belong inside emoji and some scripts: stray only at an end of a cell
STRAY = sorted(set(typeparse.WHITE) | set(infer._ODD_SPACES))  # every character infer's rule names
NAMES = [unicodedata.name(ch, f"U+{ord(ch):04X}").lower().replace(" ", "-") for ch in STRAY]


def tidy(case, nid) -> list[str]:
    """The columns infer wants tidied, asked of the table as it is now."""
    with case.db() as cur:
        return infer.infer_types(cur, engine.ensure(case, nid), engine.columns(case, nid))["tidy"]


def cleaned_by_hand(text: str) -> str:
    """What "clean" should make of a text, in plain Python: ends cut, zero-width spaces dropped,
    runs of white space of any kind turned into one plain space."""
    text = text.strip(typeparse.WHITE)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf" or ch in JOINERS)
    return re.sub(r"[ \t\r\n\f\u00a0\u2007\u202f]+", " ", text)


def test_the_list_of_stray_characters_is_the_one_this_test_knows():
    # if infer starts counting another character, this fails first: add it to "clean" and to the list here
    assert set(STRAY) == set(" \t\r\n\u00a0\u2007\u202f\u200b\u200c\u200d\ufeff")
    assert all(ch in typeparse.WHITE for ch in infer._ODD_SPACES)


@pytest.mark.parametrize("ch", STRAY, ids=NAMES)
@pytest.mark.parametrize("where", ["start", "end", "inside", "doubled", "alone"])
def test_what_infer_lists_under_tidy_is_fixed_by_the_clean_step(case, ch, where):
    cell = {
        "start": f"{ch}Kestrel Logistics",
        "end": f"Kestrel Logistics{ch}",
        "inside": f"Kestrel{ch}Logistics",
        "doubled": f"Kestrel{ch}{ch}Logistics",
        "alone": ch,
    }[where]
    rows = [[str(n), "Kestrel Logistics" if n % 3 else cell, "plain"] for n in range(30)]
    nid = add_table(case, "carriers", ["id", "carrier name", "other"], rows)
    # what infer's docstring promises: stray at the start or the end, doubled, non-breaking or zero-width.
    # A cell of white space only says nothing (it is blank, not untidy); one tab, line break or joiner
    # inside a text is no stray space.
    stray = where in ("start", "end") or ch in "\u00a0\u2007\u202f\u200b\ufeff" or (where == "doubled" and ch == " ")
    listed = tidy(case, nid)
    assert listed == (["carrier name"] if stray and where != "alone" else [])
    add_step(case, nid, "text", cols=["carrier name"], fn="clean")
    assert tidy(case, nid) == [], f"{cell!r} is still listed after cleaning"
    values = set(column(case, nid, "carrier name"))
    assert values == {"Kestrel Logistics", cleaned_by_hand(cell)}
    assert not any(infer._UNTIDY_RE.search(value) for value in values)  # nothing is left where infer looks


@pytest.mark.parametrize("ch", [ch for ch in STRAY if ch not in " \t\r\n" + JOINERS], ids=[name for ch, name in zip(STRAY, NAMES) if ch not in " \t\r\n" + JOINERS])
def test_every_invisible_or_unusual_space_is_listed_wherever_it_stands(case, ch):
    rows = [[f"Reno{ch}NV"], ["Reno NV"]] * 10
    nid = add_table(case, "lanes", ["origin"], rows)
    assert tidy(case, nid) == ["origin"]
    add_step(case, nid, "text", cols=["origin"], fn="clean")
    assert tidy(case, nid) == []
    width = unicodedata.category(ch) != "Cf"  # a space with a width becomes a plain space; one without goes
    assert set(column(case, nid, "origin")) == ({"Reno NV"} if width else {"Reno NV", "RenoNV"})


MESSY = [
    ("\u200b Kestrel\u00a0 \u2007Logistics\ufeff \u202f", "Kestrel Logistics"),
    ("  a  b  ", "a b"),
    ("\ufeffid", "id"),
    ("Ke\u200bstrel", "Kestrel"),
    ("tab\there\r\nnext", "tab here next"),
    ("\u200d\u200c x \u200c\u200d", "x"),
    ("\U0001f468\u200d\U0001f469\u200d\U0001f467 family", "\U0001f468\u200d\U0001f469\u200d\U0001f467 family"),  # an emoji keeps its joiners
    ("می\u200cخواهم", "می\u200cخواهم"),  # so does Persian
    ("it's \"quoted\"  ", "it's \"quoted\""),
    ("\u00a0", ""),
    ("", ""),
    (None, None),
    ("already clean", "already clean"),
]


def test_clean_against_a_plain_python_reading(case):
    nid = add_table(case, "t", ["id", "text"], [[str(n), text] for n, (text, _) in enumerate(MESSY)])
    add_step(case, nid, "text", cols=["text"], fn="clean")
    got = column(case, nid, "text")
    assert got == [want for _, want in MESSY]
    assert got == [None if text is None else cleaned_by_hand(text) for text, _ in MESSY]
    assert tidy(case, nid) == []


def test_clean_on_every_text_column_and_twice_changes_nothing_more(case):
    nid = add_table(case, "t", ["a", "b", "n"], [["\u200bx ", " y\u00a0\u00a0z", "1"], ["x", "y z", "2"]], types={"n": "int"})
    assert tidy(case, nid) == ["a", "b"]
    add_step(case, nid, "text", fn="clean")  # no columns named: every text column
    once = (column(case, nid, "a"), column(case, nid, "b"), column(case, nid, "n"))
    assert once == (["x", "x"], ["y z", "y z"], [1, 2])
    add_step(case, nid, "text", fn="clean")
    assert (column(case, nid, "a"), column(case, nid, "b"), column(case, nid, "n")) == once and tidy(case, nid) == []


def test_three_thousand_random_texts_against_the_plain_python_reading(case):
    """The step only runs its passes on a text that has something to tidy (one pattern decides):
    whatever the text, the result must be what the passes alone would give."""
    import random

    dice = random.Random(20261117)
    alphabet = list("abZ9é'\".,-") + ["\f", "\v", "\U0001f468\u200d\U0001f469", "日本"] + STRAY * 3
    texts = ["".join(dice.choice(alphabet) for _ in range(dice.randrange(0, 13))) for _ in range(3000)]
    nid = add_table(case, "random", ["id", "text"], [[str(n), text] for n, text in enumerate(texts)])
    assert column(case, nid, "text") == texts  # stored as they are
    add_step(case, nid, "text", cols=["text"], fn="clean")
    got = column(case, nid, "text")
    assert got == [cleaned_by_hand(text) for text in texts]
    assert sum(1 for text, after in zip(texts, got) if text != after) > 2000  # most of them needed tidying
    assert sum(1 for text, after in zip(texts, got) if text == after) > 50  # and some did not
