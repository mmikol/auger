"""Words the user reads: plain English, no statistics or database jargon, numbers formatted the
same way everywhere."""

from __future__ import annotations

import re
from typing import Any, Iterator

import pytest

from app import explore
from app.errors import UserError
from app.explore_words import condition_label, fmt_count, fmt_gap, fmt_number, fmt_percent, fmt_share, fmt_times, fmt_value

BANNED = re.compile(
    r"\b(null|tuple|cardinality|predicate|p-value|significant|standard deviation|standard error|outlier|regex|simpson|blend\w*)\b",
    re.IGNORECASE,
)
ARTEFACTS = re.compile(r"\b(None|nan|inf|NaN|Infinity|no value)\b|\d\.\d{5,}|__\w+")
READ = {"sentence", "why", "text", "words", "label", "title", "subtitle", "name", "chip"}

LATE = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}}
MEASURES = [
    LATE,
    {"kind": "agg", "agg": "count"},
    {"kind": "agg", "agg": "sum", "col": "cost"},
    {"kind": "agg", "agg": "avg", "col": "cost", "where": {"col": "flag", "op": "=", "value": True}},
    {"kind": "ratio", "num": {"agg": "sum", "col": "cost"}, "den": {"agg": "sum", "col": "units"}},
    {"kind": "share", "name": "On time", "where": {"col": "late", "op": "=", "value": False}},
]
PATH = [{"col": "tier", "op": "=", "value": "gold"}, {"col": "day", "op": ">=", "value": "2026-02-02"}]


def read(value: Any, key: str = "") -> Iterator[tuple[str, str]]:
    """Every text of a response that is shown to the user, with the key it sits under."""
    if isinstance(value, dict):
        for name, inner in value.items():
            if name in ("filter", "measure", "dim", "x", "keep") and key != "":
                continue  # the request's own filters and specs, echoed back
            yield from read(inner, name)
    elif isinstance(value, list):
        for inner in value:
            yield from read(inner, key)
    elif isinstance(value, str) and key in READ:
        yield key, value


@pytest.mark.parametrize("measure", MEASURES, ids=lambda measure: measure.get("name") or measure.get("agg") or measure["kind"])
@pytest.mark.parametrize("path", [[], PATH], ids=["all", "drilled"])
def test_nothing_the_user_reads_is_jargon_or_a_raw_number(book, measure, path):
    case, nid, _ = book
    out = explore.explore(case, {"node": nid, "measure": measure, "scope": None, "path": path, "time": None, "dims": None,
                                 "compare": None, "extra_measures": []})  # fmt: skip
    texts = list(read(out))
    assert len(texts) > 40
    for key, text in texts:
        assert not BANNED.search(text), (key, text)
        assert not ARTEFACTS.search(text), (key, text)
    for standout in out["standouts"]:
        assert standout["sentence"].endswith(".")
        assert standout["kind"] != "caution" or "unfinished" not in standout["sentence"]  # every day of this table is complete
    assert not any(point["partial"] for point in out["trend"]["points"])
    assert out["measure"]["words"][0].islower()


def test_errors_are_free_of_jargon_too(book):
    case, nid, _ = book
    wrong = [
        {"measure": {"kind": "agg", "agg": "p90", "col": "cost"}},
        {"measure": {"kind": "agg", "agg": "avg", "col": "region"}},
        {"measure": LATE, "dims": [{"col": "id"}]},
        {"measure": LATE, "time": {"col": "cost", "grain": None}},
        {"measure": LATE, "scope": {"col": "missing", "op": "=", "value": 1}},
        {"measure": {"kind": "wrong"}},
    ]
    for body in wrong:
        with pytest.raises(UserError) as error:
            explore.explore(case, {"node": nid, **body})
        text = error.value.sentence()
        assert not BANNED.search(text) and not ARTEFACTS.search(text), text
        assert text[0].isupper() or text[0] == '"'


@pytest.mark.parametrize(
    "value, percent, share, gap",
    [
        (0.4723, "47.2%", "47%", "+47.2 points"),
        (0.062, "6.2%", "6.2%", "+6.2 points"),
        (0.0004, "0.04%", "under 0.1%", "+0.04 points"),
        (1.0, "100%", "100%", "+100.0 points"),
        (0.0, "0%", "0%", "+0.0 points"),
        (-0.031, "-3.1%", "0%", "-3.1 points"),
        (12.5, "1,250%", "100%", "+1250.0 points"),
        (None, "no value", "no value", "no value"),
        (float("nan"), "no value", "no value", "no value"),
    ],
)
def test_percentages_shares_and_points(value, percent, share, gap):
    assert (fmt_percent(value), fmt_share(value), fmt_gap(value, "percent")) == (percent, share, gap)


@pytest.mark.parametrize(
    "value, number, money",
    [
        (1234567.8, "1,234,568", "$1,234,568"),
        (123.456, "123.5", "$123.46"),
        (12.0, "12", "$12"),
        (12.345, "12.35", "$12.35"),
        (0.01234, "0.0123", "$0.01"),
        (-1234.5, "-1,234", "-$1,234"),
        (0, "0", "$0"),
        (1e-12, "0", "$0.00"),
        (float("inf"), "no value", "no value"),
    ],
)
def test_numbers_and_money(value, number, money):
    assert (fmt_number(value), fmt_value(value, "currency")) == (number, money)
    assert fmt_value(value, "number") == number


def test_small_helpers():
    assert fmt_gap(-3.2, "number") == "-3.2" and fmt_gap(12.5, "currency") == "+$12.50" and fmt_gap(0.01, "percent") == "+1.0 point"
    assert fmt_count(22159) == "22,159" and fmt_count(None) == "0"
    assert fmt_times(0.47, 0.062) == "7.6" and fmt_times(0.3, 0.02) == "15" and fmt_times(0.05, 0.1) == "0.5"
    assert fmt_times(0.1, 0.0) is None and fmt_times(1.01, 1.0) is None and fmt_times(None, 1) is None and fmt_times(50, 0.01) is None


@pytest.mark.parametrize(
    "condition, label",
    [
        ({"col": "carrier", "op": "=", "value": "Kestrel Logistics"}, "Kestrel Logistics"),
        ({"col": "carrier", "op": "is_blank"}, "carrier is blank"),
        ({"col": "carrier", "op": "=", "value": None}, "carrier is blank"),
        ({"col": "carrier", "op": "in", "value": ["A", "B", None]}, "A, B, (blank)"),
        ({"col": "carrier", "op": "not_in", "value": ["A", "B"]}, "not A, B"),
        ({"col": "carrier", "op": "!=", "value": "A"}, "not A"),
        ({"col": "late", "op": "=", "value": True}, "late is Yes"),
        ({"col": "units", "op": "=", "value": 4}, "units is 4"),
        ({"col": "weight", "bins": [5, 10], "op": "=", "value": "5 to 10"}, "weight 5 to 10"),
        ({"col": "ship_date", "op": ">=", "value": "2026-03-09"}, "since Mar 9, 2026"),
        ({"col": "ship_date", "op": "<", "value": "2026-03-09"}, "before Mar 9, 2026"),
        ({"col": "ship_date", "op": "between", "value": ["2026-03-09", "2026-03-29"]}, "Mar 9, 2026 to Mar 29, 2026"),
        ({"col": "ship_date", "grain": "week", "op": "=", "value": "2026-03-09"}, "week of Mar 9, 2026"),
        ({"col": "ship_date", "grain": "month", "op": "=", "value": "2026-03-01"}, "Mar 2026"),
        ({"col": "ship_date", "grain": "dow", "op": "=", "value": "1 Mon"}, "1 Mon"),
        ({"col": "units", "op": ">=", "value": 5}, "units ≥ 5"),
        ({"col": "name", "op": "contains", "value": "ltd"}, 'name Contains "ltd"'),
        ({"not": {"col": "carrier", "op": "=", "value": "A"}}, 'NOT (carrier = "A")'),
        ({"sql": "a > b"}, "a > b"),
        ({"col": "ship_date", "grain": "fortnight", "op": "=", "value": "x"}, 'ship_date = "x"'),
    ],
)
def test_a_drill_condition_as_a_crumb(condition, label):
    assert condition_label(condition) == label
