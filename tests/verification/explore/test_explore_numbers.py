"""Every number of an Explore response against an independent brute-force computation
(tests/verification/explore/reference.py) on generated data: measures of each family, blanks in
dimensions and in measure parts, with and without a scope and a drill path."""

from __future__ import annotations

import math
from datetime import date

import pytest

from app import explore
from tests.verification.explore import reference as ref

NORTH = {"col": "region", "op": "=", "value": "north"}
FLAGGED = {"col": "flag", "op": "=", "value": True}
DELIVERED = {"col": "status", "op": "=", "value": "Delivered"}
LATE = {"col": "late", "op": "=", "value": True}


def blank(text: str | None) -> bool:
    return text is None or not text.strip()


def _count(row):
    return 1.0, None


def _count_north(row):
    return (1.0 if row["region"] == "north" else 0.0), None


def _count_weight(row):
    return (0.0 if row["weight"] is None else 1.0), None


def _sum_cost(row):
    return None if row["cost"] is None else (row["cost"], None)


def _sum_units_flagged(row):
    if row["flag"] is not True:
        return 0.0, None
    return None if row["units"] is None else (float(row["units"]), None)


def _avg_cost(row):
    return None if row["cost"] is None else (row["cost"], 1.0)


def _avg_cost_flagged(row):
    return (row["cost"], 1.0) if row["flag"] is True and row["cost"] is not None else None


def _cost_per_unit(row):
    return None if row["cost"] is None or row["units"] is None else (row["cost"], float(row["units"]))


def _late_of_delivered(row):
    return (1.0 if row["late"] is True else 0.0, 1.0) if row["status"] == "Delivered" else None


def _late_share(row):
    return None if row["late"] is None else (1.0 if row["late"] else 0.0, 1.0)


def _dear_share(row):
    return None if row["cost"] is None else (1.0 if row["cost"] > 50 else 0.0, 1.0)


def _north_and_flagged(row):
    region, flag = (None if blank(row["region"]) else row["region"]), row["flag"]
    judged = (region is not None and flag is not None) or (region is not None and region != "north") or flag is False
    return (1.0 if region == "north" and flag is True else 0.0, 1.0) if judged else None


MEASURES = {
    "rows": ({"kind": "agg", "agg": "count"}, "sum", _count),
    "rows where": ({"kind": "agg", "agg": "count", "where": NORTH}, "sum", _count_north),
    "count of column": ({"kind": "agg", "agg": "count", "col": "weight"}, "sum", _count_weight),
    "total": ({"kind": "agg", "agg": "sum", "col": "cost"}, "sum", _sum_cost),
    "total where": ({"kind": "agg", "agg": "sum", "col": "units", "where": FLAGGED}, "sum", _sum_units_flagged),
    "average": ({"kind": "agg", "agg": "avg", "col": "cost"}, "rate", _avg_cost),
    "average where": ({"kind": "agg", "agg": "avg", "col": "cost", "where": FLAGGED}, "rate", _avg_cost_flagged),
    "ratio of totals": (
        {"kind": "ratio", "num": {"agg": "sum", "col": "cost"}, "den": {"agg": "sum", "col": "units"}},
        "rate",
        _cost_per_unit,
    ),
    "ratio of counts": (
        {"kind": "ratio", "num": {"agg": "count", "where": {"all": [DELIVERED, LATE]}}, "den": {"agg": "count", "where": DELIVERED}},
        "rate",
        _late_of_delivered,
    ),
    "share": ({"kind": "share", "where": LATE}, "rate", _late_share),
    "share of free condition": ({"kind": "share", "where": {"sql": "cost > 50"}}, "rate", _dear_share),
    "share of joined conditions": ({"kind": "share", "where": {"all": [NORTH, FLAGGED]}}, "rate", _north_and_flagged),
}
EDGES = [10, 20, 30]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DIMS = [{"col": "region"}, {"col": "tier"}, {"col": "flag"}, {"col": "size"}, {"col": "weight", "bins": EDGES}, {"col": "day", "grain": "dow"}]
KEYS = [
    lambda row: None if blank(row["region"]) else row["region"],
    lambda row: row["tier"],
    lambda row: row["flag"],
    lambda row: row["size"],
    lambda row: ref.band(row["weight"], EDGES),
    lambda row: f"{row['day'].isoweekday()} {WEEKDAYS[row['day'].weekday()]}",
]

SCOPE = {"col": "status", "op": "!=", "value": "Cancelled"}
PATH = [{"col": "tier", "op": "=", "value": "gold"}, {"col": "day", "op": ">=", "value": "2026-02-02"}]
PATH_TESTS = [lambda row: row["tier"] == "gold", lambda row: row["day"] >= date(2026, 2, 2)]
SETTINGS = {  # scope, path, the scope as a test, the path's steps as tests, the dates the path picks as a test
    "everything": (None, [], lambda row: True, [], lambda row: True),
    "scope and path": (SCOPE, PATH, lambda row: row["status"] != "Cancelled", PATH_TESTS, PATH_TESTS[1]),
}


def close(got, want) -> bool:
    if want is None or got is None:
        return got is None and want is None
    return got == pytest.approx(want, rel=1e-9, abs=1e-9)


def check_group(body: dict, pairs: list, family: str, what: str) -> None:
    assert body["n"] == len(pairs), what
    assert close(body["a"], math.fsum(a for a, _ in pairs)), what
    assert close(body["b"], None if family == "sum" else math.fsum(b for _, b in pairs)), what
    assert close(body["value"], ref.value(pairs, family)), what


@pytest.mark.parametrize("setting", SETTINGS)
@pytest.mark.parametrize("name", MEASURES)
def test_every_number_matches_brute_force(book, name, setting):
    case, nid, rows = book
    measure, family, parts = MEASURES[name]
    scope, path, in_scope, steps, in_dates = SETTINGS[setting]
    request = {"node": nid, "measure": measure, "scope": scope, "path": path, "dims": DIMS,
               "time": {"col": "day", "grain": "week"}, "compare": None, "extra_measures": []}  # fmt: skip
    out = explore.explore(case, request)

    scoped = [row for row in rows if in_scope(row)]
    here_rows = [row for row in scoped if all(step(row) for step in steps)]
    rest_rows = [row for row in scoped if not all(step(row) for step in steps)]
    here, rest = ref.kept(here_rows, parts), ref.kept(rest_rows, parts)
    percent = ref.is_percent(here)

    assert out["measure"]["family"] == family
    assert out["rows"] == {"scope": len(scoped), "here": len(here_rows)}
    check_group(out["here"], here, family, "here")
    assert out["here"]["left_out"]["rows"] == len(here_rows) - len(here)
    if path:
        check_group(out["here"]["rest"], rest, family, "everything else")
        whole = ref.gap(here, rest)
        evidence = out["here"]["noise"]["evidence"]
        assert (evidence["rows"], evidence["rows_rest"]) == (len(here), len(rest))
        assert close(evidence["z"], whole["z_luck"])
    else:
        assert out["here"]["rest"] is None and out["here"]["noise"] is None and out["path"] is None

    # the trend: every week of the scope that the path's dates reach, the path rows of each
    weeks = sorted({ref.week(row["day"]) for row in scoped if in_dates(row)})
    assert [point["t"] for point in out["trend"]["points"]] == [week.isoformat() for week in weeks]
    for point, week in zip(out["trend"]["points"], weeks):
        check_group(point, ref.kept([row for row in here_rows if ref.week(row["day"]) == week], parts), family, f"week {week}")
        assert point["partial"] is False

    # every segment of every dimension against the rest of the path rows
    by_label = {card["label"]: card for card in out["dims"]}
    labels = ["region", "tier", "flag", "size", "weight range", "weekday of day"]
    assert set(by_label) == set(labels)
    scanned = 0
    for label, key in zip(labels, KEYS):
        card = by_label[label]
        groups: dict = {}
        for row in here_rows:
            if parts(row) is not None:
                groups.setdefault(key(row), []).append(row)
        scanned += len(groups)
        assert card["values"] == len(groups) and card["other"] is None
        assert {segment["key"] for segment in card["segments"]} == set(groups)
        assert close(card["spread"], ref.spread([ref.kept(found, parts) for found in groups.values()], here))
    if path:  # the cut was one bar among those on screen: its gap must beat as many chances as a segment's
        assert out["here"]["noise"]["evidence"]["scanned"] == scanned
    for label, key in zip(labels, KEYS):
        for segment in by_label[label]["segments"]:
            what = f"{label} = {segment['key']}"
            seg_rows = [row for row in here_rows if key(row) == segment["key"]]
            seg = ref.kept(seg_rows, parts)
            others = ref.kept([row for row in here_rows if key(row) != segment["key"]], parts)
            want = ref.gap(seg, others)
            check_group(segment, seg, family, what)
            assert close(segment["share"], want["share"]), what
            assert close(segment["top_share"], want["top_share"]), what
            assert close(segment["impact"], want["impact"]), what
            assert close(segment["score"], want["score"]), what
            assert segment["eligible"] == ref.eligible(seg, others, want, percent), what
            if family == "sum":
                assert close(segment["rest_value"], ref.value(others, "sum")) and segment["gap"] is None, what
                figures = segment["per_row"]
            else:
                assert segment["per_row"] is None, what
                figures = segment
            assert close(figures["value"], want["value"]), what
            assert close(figures["rest_value"], want["rest_value"]), what
            assert close(figures["gap"], want["gap"]), what
            evidence = segment["noise"]["evidence"]
            assert (evidence["rows"], evidence["rows_rest"], evidence["scanned"]) == (len(seg), len(others), scanned), what
            assert close(evidence["z"], want["z_luck"]), what
            assert (segment["noise"]["label"] == "few") == (min(len(seg), len(others)) < 30), what
            clear = want["z_luck"] is not None and math.erfc(want["z_luck"] / math.sqrt(2)) * scanned <= 0.10
            if clear and min(len(seg), len(others)) >= 30:
                counted = ref.same_side(seg_rows, here_rows, parts, want["gap"], ref.week)
                if counted[1] < 2:  # one usable week is no check over time
                    counted = (None, None)
                assert (evidence["same_side"], evidence["periods"]) == counted, what
            else:
                assert evidence["same_side"] is None, what

    # the path: what is left after each step, as a share of the scope
    if path:
        everything = ref.per_row(ref.kept(scoped, parts))
        for level, step in enumerate(out["path"]["steps"], 1):
            left = ref.per_row(ref.kept([row for row in scoped if all(test(row) for test in steps[:level])], parts))
            assert step["filter"] == path[level - 1]
            assert close(step["share_of_volume"], math.fsum(b for _, b in left) / math.fsum(b for _, b in everything))
            hit_rate = family == "rate" and ref.is_percent(everything) and out["measure"]["better"] == "higher"
            if hit_rate:  # the problem of a hit rate is its misses
                problem = math.fsum(b - a for a, b in left) / math.fsum(b - a for a, b in everything)
            else:
                problem = math.fsum(a for a, _ in left) / math.fsum(a for a, _ in everything)
            assert close(step["share_of_problem"], problem)
