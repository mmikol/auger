"""A yes / no typed into a cell is read in the languages of app/locale_words.py (H24, last part; SPEC 31): "ja",
"oui", "sí", "nein" are taken; single letters other than y / n are not, as in one cell they say nothing."""

from __future__ import annotations

import pytest

from app.errors import UserError
from app.sqlutil import parse_cell


@pytest.mark.parametrize("typed, value", [
    ("ja", True), ("Nein", False), ("oui", True), ("non", False), ("sí", True), ("Sí", True), ("si", True), ("kyllä", True),
    ("evet", True), ("hayır", False), ("tak", True), ("nie", False), (" Yes ", True), ("n", False), ("1", True), ("0", False),
])  # fmt: skip
def test_yes_and_no_in_many_languages(typed, value) -> None:
    assert parse_cell(typed, "bool") is value


@pytest.mark.parametrize("typed", ["a", "s", "j", "maybe", "jaa"])
def test_what_is_not_a_yes_or_a_no_is_refused(typed) -> None:
    with pytest.raises(UserError):
        parse_cell(typed, "bool")
