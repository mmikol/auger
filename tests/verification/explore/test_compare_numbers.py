"""Comparisons (SPEC 8, design 2.5): every number of `compare`, of every segment's `cmp` and of
every card's `bridge` against a brute-force computation row by row, and the identities of the
bridge - like-for-like + mix = the difference (plus volume for a total), nothing left over -
including segments that only one side has.
"""

from __future__ import annotations

import math
from datetime import date

import pytest

from app import explore
from app.errors import UserError
from tests.verification.explore import reference as ref
from tests.verification.explore.test_explore_numbers import DIMS, KEYS, MEASURES, PATH, PATH_TESTS, SCOPE, close

EAST_WEST = {"col": "region", "op": "in", "value": ["east", "west"]}
COMPARISONS = {
    # name: (scope, path, compare, rows of the scope and path, side A, side B)
    "rest": (SCOPE, PATH, {"kind": "rest"}, lambda row: row["status"] != "Cancelled",
             lambda row: not all(test(row) for test in PATH_TESTS), lambda row: all(test(row) for test in PATH_TESTS)),
    "split, a short week first": (None, [], {"kind": "split", "col": "day", "at": "2026-01-12"}, lambda row: True,
                                  lambda row: row["day"] < date(2026, 1, 12), lambda row: row["day"] >= date(2026, 1, 12)),
    "split inside a path": (SCOPE, PATH, {"kind": "split", "col": "day", "at": "2026-02-16"},
                            lambda row: row["status"] != "Cancelled" and all(test(row) for test in PATH_TESTS),
                            lambda row: row["day"] < date(2026, 2, 16), lambda row: row["day"] >= date(2026, 2, 16)),
    "split in two halves": (None, [], {"kind": "split", "col": "day", "at": "2026-02-09"}, lambda row: True,
                            lambda row: row["day"] < date(2026, 2, 9), lambda row: row["day"] >= date(2026, 2, 9)),
    "split on a number": (None, [], {"kind": "split", "col": "size", "at": 4}, lambda row: True,
                          lambda row: row["size"] < 4, lambda row: row["size"] >= 4),
    "two filters": (None, [], {"kind": "filters", "a": {"col": "tier", "op": "=", "value": "bronze"},
                               "b": {"col": "tier", "op": "!=", "value": "bronze"}, "a_label": "Bronze", "b_label": "The others"},
                    lambda row: True, lambda row: row["tier"] == "bronze", lambda row: row["tier"] != "bronze"),
    "filters that overlap": (None, [], {"kind": "filters", "a": {"col": "tier", "op": "=", "value": "gold"}, "b": EAST_WEST},
                             lambda row: True, lambda row: row["tier"] == "gold", lambda row: row["region"] in ("east", "west")),
}  # fmt: skip


def ask(book, measure, name, **changes):
    case, nid, _ = book
    scope, path, compare = COMPARISONS[name][:3]
    request = {"node": nid, "measure": measure, "scope": scope, "path": path, "dims": DIMS, "compare": compare,
               "time": {"col": "day", "grain": "week"}}  # fmt: skip
    return explore.explore(case, {**request, **changes})


def lengths(compare: dict, a_rows: list, b_rows: list, family: str) -> tuple[float, float, str | None]:
    """(what A's totals are divided by, B's, "week" | "day" | None): totals of two periods of
    different length are shown per week, per day when either is shorter than 14 days."""
    if family != "sum" or compare["kind"] != "split" or compare["col"] != "day":
        return 1.0, 1.0, None
    at = date.fromisoformat(compare["at"])
    days_a = (at - min(row["day"] for row in a_rows + b_rows)).days
    days_b = (max(row["day"] for row in a_rows + b_rows) - at).days + 1
    if days_a == days_b:
        return 1.0, 1.0, None
    per = "day" if min(days_a, days_b) < 14 else "week"
    unit = 1.0 if per == "day" else 7.0
    return days_a / unit, days_b / unit, per


def brute_bridge(a_pairs: dict, b_pairs: dict, family: str, per_a: float, per_b: float) -> tuple[dict, dict]:
    """(key -> the segment's cmp, the bridge), from the formulas of design 2.5. a_pairs / b_pairs map
    a segment to its kept rows' (a, b) on that side."""
    a_rows = {key: ref.per_row(pairs) for key, pairs in a_pairs.items()}
    b_rows = {key: ref.per_row(pairs) for key, pairs in b_pairs.items()}
    base_a = math.fsum(b for pairs in a_rows.values() for _, b in pairs)
    base_b = math.fsum(b for pairs in b_rows.values() for _, b in pairs)
    top_a = math.fsum(a for pairs in a_rows.values() for a, _ in pairs)
    top_b = math.fsum(a for pairs in b_rows.values() for a, _ in pairs)
    overall_a, overall_b = top_a / base_a, top_b / base_b
    middle = (overall_a + overall_b) / 2
    segments, like_total, mix_total = {}, 0.0, 0.0
    for key in list(a_rows) + [key for key in b_rows if key not in a_rows]:
        xs, ys = a_rows.get(key, []), b_rows.get(key, [])
        na, da = math.fsum(a for a, _ in xs), math.fsum(b for _, b in xs)
        nb, db = math.fsum(a for a, _ in ys), math.fsum(b for _, b in ys)
        wa, wb = da / base_a, db / base_b
        ra, rb = (na / da if da else None), (nb / db if db else None)
        tag = "new" if ra is None else "gone" if rb is None else None
        left, right = (rb if ra is None else ra), (ra if rb is None else rb)
        like = (wa + wb) / 2 * (right - left)
        mix = (wb - wa) * ((left + right) / 2 - middle)
        like_total, mix_total = like_total + like, mix_total + mix
        if family == "sum":
            segments[key] = {"a_value": na / per_a, "b_value": nb / per_b, "a_share": wa, "b_share": wb, "delta": nb / per_b - na / per_a,
                             "like_for_like": None, "mix": None, "contribution": nb / per_b - na / per_a, "tag": tag}  # fmt: skip
        else:
            segments[key] = {"a_value": ra, "b_value": rb, "a_share": wa, "b_share": wb, "delta": None if tag else rb - ra,
                             "like_for_like": like, "mix": mix, "contribution": like + mix, "tag": tag}  # fmt: skip
    if family == "sum":
        volume_a, volume_b = base_a / per_a, base_b / per_b
        mid = (volume_a + volume_b) / 2
        bridge = {"delta": top_b / per_b - top_a / per_a, "like_for_like": mid * like_total, "mix": mid * mix_total,
                  "volume": middle * (volume_b - volume_a)}  # fmt: skip
    else:
        bridge = {"delta": overall_b - overall_a, "like_for_like": like_total, "mix": mix_total, "volume": None}
    return segments, bridge


def grouped(rows: list, parts, key) -> dict:
    out: dict = {}
    for row in rows:
        found = parts(row)
        if found is not None:
            out.setdefault(key(row), []).append(found)
    return out


@pytest.mark.parametrize("name", COMPARISONS)
@pytest.mark.parametrize("measure_name", MEASURES)
def test_every_number_of_a_comparison_matches_brute_force(book, measure_name, name):
    measure, family, parts = MEASURES[measure_name]
    _, _, compare, inside, is_a, is_b = COMPARISONS[name]
    rows = [row for row in book[2] if inside(row)] if compare["kind"] != "rest" else [row for row in book[2] if inside(row)]
    a_rows = [row for row in rows if is_a(row) and parts(row) is not None]
    b_rows = [row for row in rows if is_b(row) and parts(row) is not None]
    out = ask(book, measure, name)
    told = out["compare"]
    per_a, per_b, per = lengths(compare, a_rows, b_rows, family)
    assert told["per"] == per and told["kind"] == compare["kind"]
    assert told["both"] == sum(1 for row in a_rows if is_b(row))

    for side, side_rows, divide in (("a", a_rows, per_a), ("b", b_rows, per_b)):
        pairs = ref.kept(side_rows, parts)
        body = told[side]
        assert body["n"] == len(pairs), side
        assert close(body["a"], math.fsum(a for a, _ in pairs)), side
        assert close(body["b"], None if family == "sum" else math.fsum(b for _, b in pairs)), side
        assert close(body["value"], ref.value(pairs, family) / (divide if family == "sum" else 1.0)), side
    assert close(told["delta"], told["b"]["value"] - told["a"]["value"])
    assert told["noise"]["label"] in ("solid", "likely", "noise", "few") and told["noise"]["text"]
    assert told["sentence"]

    assert len(out["dims"]) == len(DIMS)
    for card in out["dims"]:
        key = KEYS[DIMS.index(card["dim"])]
        segments, bridge = brute_bridge(grouped(a_rows, parts, key), grouped(b_rows, parts, key), family, per_a, per_b)
        got = {segment["key"]: segment["cmp"] for segment in card["segments"] if segment["cmp"] is not None}
        assert set(got) == set(segments), card["label"]
        for segment_key, want in segments.items():
            for field, number in want.items():
                found = got[segment_key][field]
                assert found == number if field == "tag" else close(found, number), (card["label"], segment_key, field)
        for field, number in bridge.items():
            assert close(card["bridge"][field], number), (card["label"], field)
        # the identities: nothing is left over, and every card bridges the same difference
        assert close(card["bridge"]["delta"], told["delta"]), card["label"]
        assert close(sum(cmp["contribution"] for cmp in got.values()), told["delta"]), card["label"]
        if family == "sum":
            assert close(bridge["volume"] + bridge["mix"] + bridge["like_for_like"], told["delta"]), card["label"]
            assert close(sum(card["bridge"][part] for part in ("volume", "mix", "like_for_like")), told["delta"]), card["label"]
        else:
            assert close(card["bridge"]["like_for_like"] + card["bridge"]["mix"], told["delta"]), card["label"]
            assert close(sum(cmp["like_for_like"] for cmp in got.values()), card["bridge"]["like_for_like"]), card["label"]
            assert close(sum(cmp["mix"] for cmp in got.values()), card["bridge"]["mix"]), card["label"]


def test_segments_only_one_side_has_are_new_or_gone_and_the_bridge_still_adds_up(book):
    """North and south before, south and east after: north is gone, east is new, and all of their
    effect is mix (they have no like-for-like change)."""
    measure, family, parts = MEASURES["ratio of counts"]
    compare = {"kind": "filters", "a": {"col": "region", "op": "in", "value": ["north", "south"]},
               "b": {"col": "region", "op": "in", "value": ["south", "east"]}}  # fmt: skip
    case, nid, rows = book
    out = explore.explore(case, {"node": nid, "measure": measure, "dims": [{"col": "region"}, {"col": "tier"}], "compare": compare})
    region = next(card for card in out["dims"] if card["dim"] == {"col": "region"})
    cmp = {segment["key"]: segment["cmp"] for segment in region["segments"]}
    assert (cmp["north"]["tag"], cmp["south"]["tag"], cmp["east"]["tag"]) == ("gone", None, "new")
    assert cmp["west"] is None  # on neither side
    assert cmp["north"]["like_for_like"] == 0 and cmp["east"]["like_for_like"] == 0
    assert (cmp["north"]["b_value"], cmp["north"]["delta"], cmp["east"]["a_value"]) == (None, None, None)
    assert (cmp["north"]["b_share"], cmp["east"]["a_share"]) == (0, 0)
    told = out["compare"]
    a_rows = [row for row in rows if row["region"] in ("north", "south")]
    b_rows = [row for row in rows if row["region"] in ("south", "east")]
    assert close(told["delta"], ref.value(ref.kept(b_rows, parts), family) - ref.value(ref.kept(a_rows, parts), family))
    assert told["both"] == len(ref.kept([row for row in rows if row["region"] == "south"], parts))
    for card in out["dims"]:
        parts_of = [segment["cmp"] for segment in card["segments"] if segment["cmp"] is not None]
        assert close(sum(part["like_for_like"] for part in parts_of) + sum(part["mix"] for part in parts_of), told["delta"])
        assert close(card["bridge"]["like_for_like"] + card["bridge"]["mix"], card["bridge"]["delta"])
        assert close(card["bridge"]["delta"], told["delta"])


def test_against_the_rest_a_segment_the_path_leaves_out_keeps_its_line(book):
    """This against everything else on the column of the path itself: the path's value is only
    here ("new"), every other value only elsewhere ("gone") - each gets a line, with no rows here."""
    measure = MEASURES["average"][0]
    case, nid, _ = book
    path = [{"col": "region", "op": "=", "value": "north"}]
    out = explore.explore(case, {"node": nid, "measure": measure, "path": path, "dims": [{"col": "region"}, {"col": "tier"}],
                                 "compare": {"kind": "rest"}})  # fmt: skip
    region = next(card for card in out["dims"] if card["dim"] == {"col": "region"})
    tags = {segment["key"]: (segment["n"], segment["cmp"]["tag"]) for segment in region["segments"]}
    assert tags["north"][1] == "new" and tags["north"][0] > 0
    assert {key: tag for key, tag in tags.items() if key != "north"} == {key: (0, "gone") for key in ("south", "east", "west", 'O\'Brien "Q"', None)}
    assert close(sum(segment["cmp"]["contribution"] for segment in region["segments"]), out["compare"]["delta"])
    assert close(out["compare"]["delta"], out["here"]["value"] - out["here"]["rest"]["value"])
    assert out["compare"]["a"]["label"] == "everything else" and out["compare"]["b"]["label"] == "north"
    assert out["compare"]["noise"] == out["here"]["noise"] and out["compare"]["guard"] == out["here"]["guard"]


def test_the_folded_tail_of_a_long_list_carries_the_rest_of_the_bridge(case):
    """A column with more values than a card lists: the tail's cmp is the sum of the folded
    segments' parts, so the lines of the card still add up to the difference."""
    from tests.helpers import add_table

    rows = [[f"c{i % 70:02d}", "after" if i % 3 else "before", str((i * 7 + i % 70) % 11)] for i in range(4200)]
    nid = add_table(case, "t", ["customer", "phase", "amount"], rows, types={"amount": "int"})
    compare = {"kind": "filters", "a": {"col": "phase", "op": "=", "value": "before"}, "b": {"col": "phase", "op": "=", "value": "after"}}
    for measure in ({"kind": "agg", "agg": "avg", "col": "amount"}, {"kind": "agg", "agg": "sum", "col": "amount"}):
        out = explore.explore(case, {"node": nid, "measure": measure, "dims": [{"col": "customer"}], "compare": compare})
        card = out["dims"][0]
        assert card["values"] == 70 and len(card["segments"]) == 12 and card["other"]["values"] == 58
        lines = [segment["cmp"] for segment in card["segments"]] + [card["other"]["cmp"]]
        assert close(sum(line["contribution"] for line in lines), out["compare"]["delta"])
        assert close(sum(line["a_share"] for line in lines), 1.0) and close(sum(line["b_share"] for line in lines), 1.0)
        if measure["agg"] == "avg":
            assert close(sum(line["like_for_like"] for line in lines), card["bridge"]["like_for_like"])
            assert close(sum(line["mix"] for line in lines), card["bridge"]["mix"])
            assert close(card["bridge"]["like_for_like"] + card["bridge"]["mix"], out["compare"]["delta"])


def test_against_the_rest_many_values_only_elsewhere_fold_into_one_line(case):
    """Five customers on the path, 65 others only elsewhere: the card does not grow 65 empty lines;
    they share the folded line, and the lines still add up to the difference."""
    from tests.helpers import add_table

    rows = [[f"c{i % 70:02d}", str((i * 7 + i % 70) % 11)] for i in range(4200)]
    nid = add_table(case, "t", ["customer", "amount"], rows, types={"amount": "int"})
    path = [{"col": "customer", "op": "in", "value": [f"c{i:02d}" for i in range(5)]}]
    out = explore.explore(case, {"node": nid, "measure": {"kind": "agg", "agg": "avg", "col": "amount"}, "path": path,
                                 "dims": [{"col": "customer"}], "compare": {"kind": "rest"}})  # fmt: skip
    card = out["dims"][0]
    assert [segment["cmp"]["tag"] for segment in card["segments"]] == ["new"] * 5
    other = card["other"]
    assert (other["label"], other["values"], other["n"], other["cmp"]["tag"]) == ("All others", 65, 0, "gone")
    assert other["filter"] == {"col": "customer", "op": "not_in", "value": [f"c{i:02d}" for i in range(5)]}
    lines = [segment["cmp"] for segment in card["segments"]] + [other["cmp"]]
    assert close(sum(line["contribution"] for line in lines), out["compare"]["delta"])
    assert close(other["cmp"]["a_share"], 1.0) and close(other["cmp"]["a_value"], out["here"]["rest"]["value"])


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"compare": {"kind": "rest"}}, "There is nothing else to compare with yet."),
        ({"compare": {"kind": "split", "col": "nope", "at": 1}}, 'The column "nope" no longer exists in orders.'),
        ({"compare": {"kind": "split", "col": "region", "at": "m"}},
         '"region" is neither a date nor a number, so rows cannot be split before and after a value of it.'),
        ({"compare": {"kind": "split", "col": "day", "at": None}}, 'Pick the value of "day" to split at.'),
        ({"compare": {"kind": "split", "at": "2026-02-01"}}, "Pick the column to split on."),
        ({"compare": {"kind": "split", "col": "day", "at": "2030-01-01"}},
         "There are no rows since Jan 1, 2030 that Rows can be worked out on, so there is nothing to compare."),
        ({"compare": {"kind": "split", "col": "day", "at": "2020-01-01"}},
         "There are no rows before Jan 1, 2020 that Rows can be worked out on, so there is nothing to compare."),
        ({"compare": {"kind": "filters", "a": {"col": "tier", "op": "=", "value": "gold"}}}, "A comparison needs two sides."),
        ({"compare": {"kind": "sideways"}}, "That kind of comparison is not known."),
        ({"compare": {"kind": "filters", "a": {"col": "tier", "op": "=", "value": "gold"}, "b": {"col": "x", "op": "=", "value": 1}}},
         'The column "x" no longer exists in orders.'),
    ],
)  # fmt: skip
def test_a_comparison_that_cannot_be_made_says_why(book, changes, message):
    case, nid, _ = book
    with pytest.raises(UserError) as caught:
        explore.explore(case, {"node": nid, "measure": {"kind": "agg", "agg": "count"}, **changes})
    assert caught.value.message == message


def test_a_split_at_a_time_of_day_counts_that_day_on_both_sides(case):
    """3,000 rows over 40 days of a date-and-time column. Split at noon of day 11: the first side
    covers 11 days (the last one in part), not 10 - and split one hour in, it covers 1 day, not 0
    (which used to leave the two totals unscaled: 4 against 8,996)."""
    from datetime import datetime, timedelta

    from tests.helpers import add_table

    start = datetime(2026, 1, 5)
    stamps = [start + timedelta(hours=(i * 7) % (24 * 40)) for i in range(3000)]
    rows = [[stamp.isoformat(sep=" "), str(1 + i % 5), "ab"[i % 2]] for i, stamp in enumerate(stamps)]
    nid = add_table(case, "t", ["ts", "amount", "g"], rows, types={"ts": "datetime", "amount": "int"})
    total = {"kind": "agg", "agg": "sum", "col": "amount"}
    for at, days_a in (("2026-01-15 12:00:00", 11), ("2026-01-15", 10), ("2026-01-05 01:00:00", 1)):
        out = explore.explore(case, {"node": nid, "measure": total, "compare": {"kind": "split", "col": "ts", "at": at}})
        told, cut = out["compare"], datetime.fromisoformat(at)
        before = sum(1 + i % 5 for i, stamp in enumerate(stamps) if stamp < cut)
        since = sum(1 + i % 5 for i, stamp in enumerate(stamps) if stamp >= cut)
        days_b = 40 - (cut.date() - start.date()).days
        assert (told["a"]["days"], told["b"]["days"], told["per"]) == (days_a, days_b, "day"), at
        assert (told["a"]["a"], told["b"]["a"]) == (before, since), at
        assert close(told["a"]["value"], before / days_a) and close(told["b"]["value"], since / days_b), at
        assert close(told["delta"], since / days_b - before / days_a), at
    # 4 rows before against 2,996 since: too thin to name a driver
    assert told["noise"]["label"] == "few" and [standout["kind"] for standout in out["standouts"]] == ["change", "change"]
    assert told["sentence"] == "Total amount went 4 → 224.9 per day (+220.9)."


def test_the_response_of_a_comparison_has_the_shape_of_the_spec(book):
    import orjson

    from app.sqlutil import json_response

    def post(request: dict) -> dict:  # the answer as it travels: through the JSON of a response
        return orjson.loads(json_response(explore.explore(case, request, "explore")).body)

    case, nid, _ = book
    body = {"node": nid, "measure": MEASURES["ratio of counts"][0], "dims": DIMS, "time": {"col": "day", "grain": "week"},
            "compare": {"kind": "split", "col": "day", "at": "2026-02-09"}}  # fmt: skip
    out = post(body)
    assert set(out["compare"]) == {"kind", "a", "b", "delta", "relative", "noise", "guard", "sentence", "per", "both"}
    assert set(out["compare"]["a"]) == set(out["compare"]["b"]) == {"label", "value", "n", "a", "b", "days"}
    assert set(out["compare"]["noise"]) == {"label", "text", "evidence"}
    card = out["dims"][0]
    assert set(card["bridge"]) == {"delta", "like_for_like", "mix", "volume"}
    assert set(card["segments"][0]["cmp"]) == {"a_value", "b_value", "a_share", "b_share", "delta", "like_for_like", "mix", "contribution", "tag"}
    assert out["pairs"] == []  # not worked out again in a comparison
    kinds = [standout["kind"] for standout in out["standouts"]]
    assert kinds[:2] == ["change", "change"] and set(kinds) <= {"caution", "change", "segment", "bright_spot"}
    first, second = out["standouts"][:2]
    assert first["sentence"] == out["compare"]["sentence"] and first["noise"] == out["compare"]["noise"]
    assert first["chart"]["type"] == "dumbbell" and second["chart"]["type"] == "bridge"
    assert first["chart"]["compare"] == second["chart"]["compare"] == body["compare"]
    again = post(body)
    assert again["cached"] is True and again["compare"] == out["compare"]
    totals = post({**body, "measure": MEASURES["total"][0]})
    assert [standout["chart"]["type"] for standout in totals["standouts"][:2]] == ["waterfall", "bridge"]
    assert totals["compare"]["guard"] is None and totals["dims"][0]["bridge"]["volume"] is not None
