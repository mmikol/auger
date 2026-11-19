"""Explore re-checked by an independent pass (2026-11-17): planted effects it must find, noise it
must not call, and a regression for every defect that pass fixed.

The numbers here are worked out in plain Python from the rows of each generated table - no SQL,
nothing from ``app.stats`` and nothing from ``reference.py`` - so they stand on their own.

    planted effects    a real segment, a pure mix shift (like-for-like exactly 0), a reversal (every
                       segment better, the total worse), a spike, a step, a slow climb
    noise              12 columns of pure chance: nothing Solid, and little that is Likely
    defects fixed      a plain 5 | 3 step by week (stats #2), a one-off that luck alone explains,
                       Size it on a measure with no value / on a gap that could be noise / on a
                       like-for-like gap, two different values that read the same
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta

import pytest

from app import explore, explore_size, nodes, stats, steps
from app.case import Case
from app.errors import UserError
from app.explore_trend import one_off_stands
from app.explore_words import fmt_apart
from app.stats import Sums
from tests.helpers import add_table, rids
from tests.verification.explore.test_explore_practice import KESTREL, LATE_RATE, RENO, STEP

FIRST = date(2026, 1, 5)  # a Monday
SIZES = [3, 5, 8, 12, 20, 40, 4, 6, 10, 15, 25, 30]
HEADER = [f"d{i}" for i in range(1, 13)] + ["day", "late", "cost", "units"]
TYPES = {"day": "date", "late": "bool", "cost": "decimal", "units": "int"}
LATE = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}}
AVG = {"kind": "agg", "agg": "avg", "col": "cost"}
TOTAL = {"kind": "agg", "agg": "sum", "col": "cost"}
PER_UNIT = {"kind": "ratio", "num": {"agg": "sum", "col": "cost"}, "den": {"agg": "sum", "col": "units"}}
WEEKLY = {"col": "day", "grain": "week"}


def generate(n: int, seed: int, days: int = 84, chance=lambda row, day: 0.10) -> list[dict]:
    """Rows with 12 columns of 3 to 40 values, a day, a cost and units; `chance(row, day)` is the
    chance that a row is late."""
    rng = random.Random(seed)
    rows = []
    for _ in range(n):
        row = {f"d{i}": f"v{rng.randrange(size)}" for i, size in enumerate(SIZES, 1)}
        offset = rng.randrange(days)
        row.update(day=FIRST + timedelta(days=offset), cost=round(rng.lognormvariate(3, 0.6), 2), units=1 + rng.randrange(20))
        row["late"] = rng.random() < chance(row, offset)
        rows.append(row)
    return rows


def flat(seg: str, n: int, start: date, late_in_100: int, **more) -> list[dict]:
    """n rows of one d1 value over 28 days from `start`, exactly `late_in_100` of every 100 late."""
    base = {f"d{i}": "v0" for i in range(1, 13)}
    return [
        {**base, "d1": seg, "d2": f"r{i % 4}", "day": start + timedelta(days=i % 28), "late": (i * 37 % 100) < late_in_100,
         "cost": 10.0, "units": 1, **more}
        for i in range(n)
    ]  # fmt: skip


def cell_text(value) -> str | None:
    if value is None or isinstance(value, str):
        return value
    return ("true" if value else "false") if isinstance(value, bool) else value.isoformat() if isinstance(value, date) else str(value)


@pytest.fixture
def load(tmp_path_factory):
    """load(rows, header, types) -> (case, node id): a table of its own, closed after the test."""
    opened = []

    def make(rows: list[dict], header: list[str] = HEADER, types: dict = TYPES) -> tuple[Case, str]:
        case = Case.create(tmp_path_factory.mktemp("verify") / "cases" / f"c_verify{len(opened)}", "Verify")
        opened.append(case)
        return case, add_table(case, "rows", header, [[cell_text(row.get(name)) for name in header] for row in rows], types=types)

    yield make
    for case in opened:
        case.close()


def ask(case, nid, measure=LATE, **changes) -> dict:
    body = {"node": nid, "measure": measure, "scope": None, "path": [], "dims": None, "compare": None, "time": None, "extra_measures": []}
    return explore.explore(case, {**body, **changes})


def late_rate(rows: list[dict]) -> float:
    return sum(row["late"] for row in rows) / len(rows)


def claims(out: dict) -> list[tuple[str, str]]:
    """Everything in a response that is labelled Solid or Likely real: (where, label)."""
    found = [(f"standout {s['kind']}", s["noise"]["label"]) for s in out["standouts"] if s["noise"]]
    found += [("segment", seg["noise"]["label"]) for card in out["dims"] for seg in card["segments"]]
    found += [("pair", pair["noise"]["label"]) for pair in out["pairs"]]
    if out["trend"]:
        found.append(("trend", out["trend"]["verdict"]["label"]))
    return [(where, label) for where, label in found if label in ("solid", "likely")]


# ---------------------------------------------------------------- planted effects


def test_a_planted_segment_is_found_solid_and_its_numbers_are_the_rows(load):
    rows = generate(6000, 11, chance=lambda row, day: 0.25 if row["d3"] == "v2" else 0.10)
    case, nid = load(rows)
    out = ask(case, nid, time=WEEKLY)
    mine, others = [row for row in rows if row["d3"] == "v2"], [row for row in rows if row["d3"] != "v2"]
    told = [s for s in out["standouts"] if s["kind"] in ("segment", "hot_spot")]
    assert len(told) == 1 and told[0]["filter"] == {"col": "d3", "op": "=", "value": "v2"}
    assert told[0]["noise"]["label"] == "solid" and told[0]["guard"]["label"] == "holds"
    seg = next(seg for card in out["dims"] if card["label"] == "d3" for seg in card["segments"] if seg["key"] == "v2")
    assert (seg["n"], seg["a"]) == (len(mine), sum(row["late"] for row in mine))
    assert seg["value"] == pytest.approx(late_rate(mine)) and seg["rest_value"] == pytest.approx(late_rate(others))
    assert seg["gap"] == pytest.approx(late_rate(mine) - late_rate(others))
    assert seg["share"] == pytest.approx(len(mine) / len(rows))
    # nothing else is called real: 12 columns, about 200 segments, one planted
    assert {where for where, _ in claims(out)} == {"standout segment", "segment"}
    assert sum(where == "segment" for where, _ in claims(out)) == 1
    sized = explore_size.size(case, {"node": nid, "measure": LATE, "path": [told[0]["filter"]]})
    assert sized["gain"] == pytest.approx((late_rate(mine) - late_rate(others)) * len(mine))
    assert sized["noise"]["label"] == "solid" and "noise" not in sized["sentence"]


def test_a_pure_mix_shift_has_no_like_for_like_part(load):
    # S1 is late exactly 1 time in 10 and S2 exactly 4 in 10, before and after; only the volumes move
    later = FIRST + timedelta(days=28)
    rows = flat("S1", 900, FIRST, 10) + flat("S2", 100, FIRST, 40) + flat("S1", 500, later, 10) + flat("S2", 500, later, 40)
    case, nid = load(rows)
    out = ask(case, nid, compare={"kind": "split", "col": "day", "at": later.isoformat()}, dims=[{"col": "d1"}], time=WEEKLY)
    compare, bridge = out["compare"], out["dims"][0]["bridge"]
    assert (compare["a"]["value"], compare["b"]["value"]) == (pytest.approx(0.13), pytest.approx(0.25))
    assert bridge["like_for_like"] == pytest.approx(0.0, abs=1e-12) and bridge["mix"] == pytest.approx(0.12)
    assert bridge["like_for_like"] + bridge["mix"] == pytest.approx(compare["delta"], abs=1e-12)
    for seg in out["dims"][0]["segments"]:
        assert seg["cmp"]["like_for_like"] == pytest.approx(0.0, abs=1e-12) and seg["cmp"]["delta"] == pytest.approx(0.0, abs=1e-12)
    guard = compare["guard"]
    assert guard["label"] == "mostly_mix" and guard["like_for_like"] == pytest.approx(0.0, abs=1e-12)
    assert "+12.0 points → +0.0 points on the same d1 values" in guard["text"]
    assert not [s for s in out["standouts"] if s["kind"] == "segment"]  # no segment changed: none is named a driver


def test_a_reversal_is_said_so_wherever_the_gap_is_told(load):
    # every segment gets better (10% -> 6%, 50% -> 40%) while the total gets worse (14% -> 33.2%)
    later = FIRST + timedelta(days=28)
    rows = (flat("S1", 9000, FIRST, 10, d3="A") + flat("S2", 1000, FIRST, 50, d3="A")
            + flat("S1", 2000, later, 6, d3="B") + flat("S2", 8000, later, 40, d3="B"))  # fmt: skip
    case, nid = load(rows)
    dims = [{"col": "d1"}, {"col": "d2"}]
    like_for_like = 0.5 * (0.9 + 0.2) * (0.06 - 0.10) + 0.5 * (0.1 + 0.8) * (0.40 - 0.50)  # design 2.5, by hand
    asked = {
        "split": dict(compare={"kind": "split", "col": "day", "at": later.isoformat()}),
        "filters": dict(compare={"kind": "filters", "a": {"col": "d3", "op": "=", "value": "A"}, "b": {"col": "d3", "op": "=", "value": "B"}}),
        "rest": dict(path=[{"col": "d3", "op": "=", "value": "B"}], compare={"kind": "rest"}),
    }
    for kind, changes in asked.items():
        out = ask(case, nid, dims=dims, time=False, **changes)
        guard = out["compare"]["guard"]
        assert guard["label"] == "reverses", kind
        assert guard["gap"] == pytest.approx(0.332 - 0.14) and guard["like_for_like"] == pytest.approx(like_for_like)
        assert out["dims"][0]["bridge"]["like_for_like"] == pytest.approx(like_for_like)
        caution = out["standouts"][0]
        assert caution["kind"] == "caution" and caution["sentence"].startswith("Careful: ") and " overall but is " in caution["sentence"], kind
        assert "but is better in 2 of 2" in caution["sentence"] and "does more S2" in caution["sentence"]
    here = ask(case, nid, dims=dims, time=False, path=[{"col": "d3", "op": "=", "value": "B"}])["here"]
    assert here["guard"]["label"] == "reverses" and here["noise"]["label"] == "solid"
    # sized like-for-like there is nothing to gain, and the raw figure is marked as overstated
    sized = explore_size.size(case, {"node": nid, "measure": LATE, "path": [{"col": "d3", "op": "=", "value": "B"}], "dims": dims, "time": False})
    assert sized["gain"] == 0 and sized["overstated"] and sized["raw_gain"] == pytest.approx((0.332 - 0.14) * 10000)


SHAPES = {
    "spike": (lambda row, day: 0.45 if 35 <= day < 42 else 0.10, "one_off", "2026-02-09"),
    "step": (lambda row, day: 0.10 if day < 49 else 0.22, "jump", "2026-02-23"),
    "climb": (lambda row, day: 0.06 + 0.12 * day / 84, "rise", None),
    "flat": (lambda row, day: 0.10, "none", None),
}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_the_trend_verdict_names_what_was_planted(load, shape):
    chance, kind, at = SHAPES[shape]
    rows = generate(8000, 5, chance=chance)
    case, nid = load(rows)
    out = ask(case, nid, time=WEEKLY, dims=[{"col": "d1"}])
    verdict = out["trend"]["verdict"]
    assert (verdict["kind"], verdict["at"]) == (kind, at)
    assert verdict["label"] == {"one_off": "likely", "jump": "solid", "rise": "solid", "none": "noise"}[kind]
    for point in out["trend"]["points"]:  # every point is the rows of its week
        week = [row for row in rows if row["day"] - timedelta(days=row["day"].weekday()) == date.fromisoformat(point["t"])]
        assert point["n"] == len(week) and point["value"] == pytest.approx(late_rate(week))


def test_pure_noise_is_never_solid_and_rarely_likely(load):
    """12 columns of chance, 16 tables x 4 measures. Measured on 300 such tables (1,200 answers,
    244,200 segments): nothing Solid; a Likely segment in 2.4% of answers; a Likely trend verdict in
    1.9% of 6,000 answers on 1,500 tables (5.2% before a one-off had to stand on its rows and clear a second
    measure of the usual change)."""
    answers = with_claim = 0
    for seed in range(16):
        case, nid = load(generate(4000, 100 + seed))
        for measure in (LATE, AVG, TOTAL, PER_UNIT):
            found = claims(ask(case, nid, measure, time=WEEKLY))
            assert not [claim for claim in found if claim[1] == "solid"], (seed, measure, found)
            answers += 1
            with_claim += bool(found)
        case.close()
    assert with_claim <= 0.15 * answers, (with_claim, answers)


# ---------------------------------------------------------------- the 5 | 3 step by week (stats #2)


@pytest.mark.parametrize("path", [[], [KESTREL], [RENO], [KESTREL, RENO]], ids=["all", "kestrel", "reno", "both"])
def test_the_practice_case_steps_up_on_march_9_by_week_at_every_drill(practice, path):
    # five weeks before the step, three since: "no clear pattern" until the step with three periods
    # on one side was called (the automatic grain, days, found it all along)
    case, nid = practice
    body = {"node": nid, "measure": LATE_RATE, "path": path, "time": {"col": "ship_date", "grain": "week"}}
    out = explore.explore(case, body)
    verdict = out["trend"]["verdict"]
    assert (verdict["kind"], verdict["at"], verdict["periods"]) == ("jump", STEP, 8)
    assert verdict["label"] in ("likely", "solid") and verdict["after"] > 1.9 * verdict["before"]
    assert out["suggest"]["split_at"] == STEP
    sized = explore_size.size(case, {**body, "path": path or [KESTREL]})
    assert sized["since"] == STEP and sized["days"] == 21


# ---------------------------------------------------------------- a one-off must stand on its rows


def weeks_of(late: list[int], rows: int) -> list[Sums]:
    return [Sums.of(rows, hits, rows, hits, hits, rows) for hits in late]


def test_a_one_off_that_luck_explains_is_not_a_verdict(load):
    # eleven weeks at exactly 10%, one at 20%. With 40 rows a week that is 8 late instead of 4 - luck
    # gives as much in some week of twelve more often than not; with 400 rows a week it does not
    def rows_of(per_week: int) -> list[dict]:
        out = []
        for week in range(12):
            late = per_week // 5 if week == 6 else per_week // 10
            out += [{"d1": f"v{i % 3}", "day": FIRST + timedelta(days=7 * week + i % 7), "late": i < late, "cost": 1.0, "units": 1}
                    for i in range(per_week)]  # fmt: skip
        return out

    thin, thick = rows_of(40), rows_of(400)
    values = [0.2 if week == 6 else 0.1 for week in range(12)]
    plain = stats.time_verdict(values)
    assert (plain.kind, plain.at) == ("one_off", 6)  # the period-to-period rule alone calls it either way
    assert not one_off_stands(plain, weeks_of([8 if week == 6 else 4 for week in range(12)], 40), 0.10)
    assert one_off_stands(plain, weeks_of([80 if week == 6 else 40 for week in range(12)], 400), 0.10)
    header, types = ["d1", "day", "late", "cost", "units"], TYPES
    case, nid = load(thin, header, types)
    verdict = ask(case, nid, time=WEEKLY, dims=[{"col": "d1"}])["trend"]["verdict"]
    assert (verdict["kind"], verdict["label"], verdict["at"]) == ("none", "noise", None)
    assert verdict["sentence"] == "Late rate: no clear pattern over these 12 weeks."
    case, nid = load(thick, header, types)
    out = ask(case, nid, time=WEEKLY, dims=[{"col": "d1"}])
    verdict = out["trend"]["verdict"]
    assert (verdict["kind"], verdict["label"], verdict["at"]) == ("one_off", "likely", (FIRST + timedelta(days=42)).isoformat())
    assert [s["kind"] for s in out["standouts"]][0] == "time"
    # a total: one week of 12 with twice the rows stands; a week with 15% more of 40 rows does not
    counts = stats.time_verdict([40, 40, 41, 40, 40, 39, 80, 40, 40, 41, 40, 40])
    assert counts.kind == "one_off"
    assert one_off_stands(counts, [Sums.of(n, n, None, n, family="sum") for n in (40, 40, 41, 40, 40, 39, 80, 40, 40, 41, 40, 40)], 0.10)
    small = stats.time_verdict([40, 40, 40, 40, 40, 40, 46, 40, 40, 40, 40, 40])
    assert small.kind == "one_off"
    assert not one_off_stands(small, [Sums.of(n, n, None, n, family="sum") for n in (40, 40, 40, 40, 40, 40, 46, 40, 40, 40, 40, 40)], 0.10)


def test_one_offs_on_pure_noise_are_rare():
    # weekly late rates of 300 rows at 10%, 12 weeks. The period-to-period rule alone called a one-off in about
    # 1 series in 25 (3.5%) when it measured the usual change by its median only; measuring it a second time
    # (app/stats.py) leaves 1.6%, and the rows check 0.3%. Through Explore, 1,500 tables of chance x 4 measures:
    # a one-off in 3.7% of answers before both, 0.5% now; any trend verdict 5.2% before, 1.9% now
    rng = random.Random(12)
    alone = stood = 0
    for _ in range(1500):
        late = [sum(rng.random() < 0.10 for _ in range(300)) for _ in range(12)]
        verdict = stats.time_verdict([hits / 300 for hits in late])
        if verdict.kind == "one_off":
            alone += 1
            stood += one_off_stands(verdict, weeks_of(late, 300), 0.10)
    assert alone <= 38 and stood <= 15 and stood <= alone / 2, (alone, stood)


# ---------------------------------------------------------------- Size it


def test_size_refuses_a_measure_that_has_no_value_here(load):
    rows = generate(600, 3)
    for row in rows:
        if row["d1"] == "v0":
            row["units"] = 0  # nothing to divide by on these rows
    case, nid = load(rows)
    body = {"node": nid, "measure": PER_UNIT, "path": [{"col": "d1", "op": "=", "value": "v0"}], "dims": [{"col": "d2"}]}
    assert explore.explore(case, body)["here"]["value"] is None
    with pytest.raises(UserError) as refused:
        explore_size.size(case, body)
    assert "has no value on these rows" in refused.value.message and "no value vs" not in refused.value.message


def test_size_says_when_the_gap_could_be_noise_or_has_too_few_rows(load):
    rows = generate(4000, 9, chance=lambda row, day: 0.5 if row["d3"] == "v2" else 0.10)
    case, nid = load(rows)

    def size(path: list, **more) -> dict:
        return explore_size.size(case, {"node": nid, "measure": LATE, "path": path, "dims": [{"col": "d1"}, {"col": "d2"}], **more})

    def worse(column: str, least: int, most: int) -> str:
        """A value of a column with between `least` and `most` rows that runs above the rest."""
        counts: dict[str, list[dict]] = {}
        for row in rows:
            counts.setdefault(row[column], []).append(row)
        return next(value for value, found in sorted(counts.items())
                    if least <= len(found) <= most and late_rate(found) > late_rate([r for r in rows if r[column] != value]))  # fmt: skip

    real = size([{"col": "d3", "op": "=", "value": "v2"}])
    assert real["noise"]["label"] == "solid" and "But" not in real["sentence"]
    assert not [caveat for caveat in real["caveats"] if "luck" in caveat]

    value = worse("d6", 60, 200)  # one of 40 values of pure chance
    noisy = size([{"col": "d6", "op": "=", "value": value}])
    assert noisy["noise"]["label"] == "noise" and noisy["gain"] > 0
    assert noisy["sentence"].endswith(" The gap could be noise.")
    assert noisy["caveats"][-1].startswith("Could be noise:")

    few = [{"col": "d6", "op": "=", "value": value}, {"col": "d5", "op": "=", "value": worse("d5", 0, 10**6)}]
    here = [row for row in rows if row["d6"] == value and row["d5"] == few[1]["value"]]
    if len(here) < 30 and late_rate(here) > late_rate([row for row in rows if row not in here]):
        thin = size(few)
        assert thin["noise"]["label"] == "few"
        assert thin["sentence"].endswith("Too few rows to call the gap real.")
    # a typed target = no gap to everything else: nothing is said about it
    typed = size([{"col": "d6", "op": "=", "value": value}], benchmark={"target": 0.01})
    assert typed["noise"] is None and "But" not in typed["sentence"]


def test_size_on_a_like_for_like_gap_quotes_the_level_it_is_sized_from(load):
    # B runs 14% on S1 and 44% on S2, everything else 10% and 40%: 4 points worse like-for-like.
    # B also does more S2, so its raw gap is 16 points - mostly mix
    rows = flat("S1", 900, FIRST, 10, d3="A") + flat("S2", 100, FIRST, 40, d3="A") + flat("S1", 500, FIRST, 14, d3="B") + flat("S2", 500, FIRST, 44, d3="B")
    case, nid = load(rows)
    body = {"node": nid, "measure": LATE, "path": [{"col": "d3", "op": "=", "value": "B"}], "dims": [{"col": "d1"}], "time": False}
    sized = explore_size.size(case, body)
    assert sized["guard"]["label"] == "mostly_mix" and sized["guard"]["like_for_like"] == pytest.approx(0.04)
    assert (sized["level"], sized["target"], sized["level_used"]) == (pytest.approx(0.29), pytest.approx(0.13), pytest.approx(0.17))
    assert sized["gain"] == pytest.approx(0.04 * 1000) and sized["raw_gain"] == pytest.approx(0.16 * 1000) and sized["overstated"]
    # the sentence quotes 17% (the level 40 fewer late rows come from), not the raw 29%
    assert sized["sentence"].startswith("If B matched everything else (17.0% like-for-like → 13.0%): about 40 fewer rows where late = yes.")
    assert "29.0%" not in sized["sentence"] and "raw: (29.0% here − 13.0% everything else)" in sized["math"]
    # a gap that holds is quoted as it is
    held = explore_size.size(case, {**body, "path": [{"col": "d1", "op": "=", "value": "S2"}], "dims": [{"col": "d2"}]})
    assert held["guard"]["label"] == "holds" and "like-for-like" not in held["sentence"]
    # worse raw, better like-for-like: "already at or better" names the like-for-like level too
    better = flat("S1", 900, FIRST, 10, d3="A") + flat("S2", 100, FIRST, 40, d3="A") + flat("S1", 500, FIRST, 8, d3="B") + flat("S2", 500, FIRST, 30, d3="B")
    case, nid = load(better)
    none = explore_size.size(case, {**body, "node": nid})
    assert none["gain"] == 0 and none["raw_gain"] > 0
    assert none["sentence"].startswith("B is already at or better than everything else (") and " like-for-like vs 13.0%)" in none["sentence"]


# ---------------------------------------------------------------- two values side by side


def test_two_values_that_differ_never_read_the_same():
    assert fmt_apart(2.0001, 1.9966, "number") == ("2.000", "1.997")
    assert fmt_apart(0.12341, 0.12349, "percent") == ("12.341%", "12.349%")
    assert fmt_apart(-2.004, -2.001, "currency") == ("-$2.004", "-$2.001")
    # values that already read differently, or are the same, keep their usual form
    assert fmt_apart(0.066, 0.124, "percent") == ("6.6%", "12.4%")
    assert fmt_apart(2.0, 2.0, "number") == ("2", "2") and fmt_apart(None, 2, "number") == ("no value", "2")
    assert fmt_apart(1234.4, 1234.6, "currency") == ("$1,234", "$1,235")


def test_a_small_change_is_told_with_the_digits_that_show_it(load):
    # cost per unit 2.004 before, 2.001 after: "went 2 → 2 (-0.003)" said nothing
    later = FIRST + timedelta(days=28)
    rows = [{"d1": f"v{i % 3}", "day": (FIRST if i % 2 else later) + timedelta(days=i % 28), "late": False,
             "cost": 2.004 if i % 2 else 2.001, "units": 1} for i in range(600)]  # fmt: skip
    case, nid = load(rows, ["d1", "day", "late", "cost", "units"], TYPES)
    out = ask(case, nid, PER_UNIT, compare={"kind": "split", "col": "day", "at": later.isoformat()}, dims=[{"col": "d1"}])
    assert out["compare"]["delta"] == pytest.approx(-0.003)
    assert out["compare"]["sentence"].startswith("Total cost / Total units went 2.004 → 2.001 (-0.003).")
    assert "2 → 2" not in str(out["standouts"])
    assert not math.isnan(out["compare"]["a"]["value"])


# ---------------------------------------------------------------- a timeline with no dimensions (charts defect 1)


@pytest.mark.parametrize("grain", ["day", "week", "month"])
def test_a_timeline_with_no_dimensions_answers_the_trend(load, grain):
    # 500 days: the history of a segment runs by month, the trend by the grain asked - with no segment to
    # keep a history of, the scan asked the database about a column it had not grouped by
    rows = [{"d1": f"v{i % 3}", "day": date(2025, 1, 1) + timedelta(days=i % 500), "late": (i * 11) % 100 < 8, "cost": 1.0, "units": 1}
            for i in range(3000)]  # fmt: skip
    case, nid = load(rows, ["d1", "day", "late", "cost", "units"], TYPES)
    out = ask(case, nid, time={"col": "day", "grain": grain}, dims=[])
    assert out["dims"] == [] and out["here"]["n"] == 3000 and out["here"]["value"] == pytest.approx(late_rate(rows))
    start = {"day": lambda d: d, "week": lambda d: d - timedelta(days=d.weekday()), "month": lambda d: d.replace(day=1)}[grain]
    periods = sorted({start(row["day"]) for row in rows})
    points = out["trend"]["points"]
    assert [point["t"] for point in points] == [t.isoformat() for t in periods]
    for point, t in zip(points, periods):
        inside = [row for row in rows if start(row["day"]) == t]
        assert point["n"] == len(inside) and point["value"] == pytest.approx(late_rate(inside))
    with_dim = ask(case, nid, time={"col": "day", "grain": grain}, dims=[{"col": "d1"}])
    assert with_dim["trend"]["verdict"] == out["trend"]["verdict"]


# ---------------------------------------------------------------- what is counted is told whole


def test_a_count_of_rows_is_told_whole_and_its_working_keeps_the_decimals(load):
    # B: 60 late of 300 (20%); everything else 61 of 700 (8.71%): 300 x (0.2 - 61/700) = 33.857 late rows
    rows = flat("A", 700, FIRST, 0) + flat("B", 300, FIRST, 20)
    for row in rows[:61]:
        row["late"] = True
    case, nid = load(rows)
    body = {"node": nid, "measure": LATE, "path": [{"col": "d1", "op": "=", "value": "B"}], "dims": [{"col": "d2"}], "time": False}
    sized = explore_size.size(case, {**body, "unit_name": "late shipment"})
    assert sized["gain"] == pytest.approx(300 * (0.2 - 61 / 700)) and round(sized["gain"], 3) == 33.857
    assert sized["sentence"].startswith("If B matched everything else (20.0% → 8.7%): about 34 fewer late shipments.")
    assert "= 33.86 late shipments" in sized["math"] and "half-way: 16.93" in sized["math"]
    # under half a row there = no whole number to tell
    assert explore_size.size(case, {**body, "benchmark": {"target": 0.199}})["sentence"].split(": about ")[1].startswith("0.3 fewer")
    # an amount that is not counted keeps its decimals: cost per unit, sized in cost
    costly = [dict(row, cost=12.5 if row["d1"] == "B" else 10.25, units=3) for row in rows]
    case, nid = load(costly)
    sized = explore_size.size(case, {**body, "node": nid, "measure": {**PER_UNIT, "format": "number"}})
    assert sized["gain"] == pytest.approx(300 * 2.25) and ": about 675 less total cost" in sized["sentence"]
    sized = explore_size.size(case, {**body, "node": nid, "measure": {**PER_UNIT, "format": "number"}, "benchmark": {"target": 4.1655}})
    assert sized["gain"] == pytest.approx(900 * (12.5 / 3 - 4.1655)) and ": about 1.05 less total cost" in sized["sentence"]


# ---------------------------------------------------------------- remembered answers follow the data


def test_a_remembered_answer_is_never_told_for_a_table_that_has_changed(load):
    rows = [{"d1": f"v{i % 3}", "day": FIRST + timedelta(days=i % 28), "late": i % 10 == 0, "cost": 1.0, "units": 1} for i in range(300)]
    case, nid = load(rows, ["d1", "day", "late", "cost", "units"], TYPES)
    on_top = nodes.add_node(case, "sql", [nid], {"sql": "select * from rows"}, name="on top")
    ids = rids(case, nid)

    def late(node: str) -> tuple[float, bool]:
        out = explore.explore(case, {"node": node, "measure": LATE, "dims": [{"col": "d1"}]})
        return out["here"]["a"], out["cached"]

    def level() -> float:
        return explore_size.size(case, {"node": nid, "measure": LATE, "path": [{"col": "d1", "op": "=", "value": "v1"}], "dims": [{"col": "d1"}]})["level"]

    assert (late(nid), late(nid), late(on_top), level()) == ((30, False), (30, True), (30, False), 0.1)
    steps.apply_edits(case, nid, [{"rid": ids[1], "col": "late", "value": "true"}])  # a cell typed over, row 1 is in v1
    assert (late(nid), late(on_top), level()) == ((31, False), (31, False), 0.11)  # the table built on it follows too
    steps.apply_edits(case, nid, [{"rid": ids[4], "col": "late", "value": "true"}])  # the same step grows by a cell
    assert (late(nid), late(on_top), level()) == ((32, False), (32, False), 0.12)
    steps.apply_edits(case, nid, [{"rid": ids[4], "col": "late", "value": "false"}])  # typed back: the table of two edits ago
    assert (late(nid)[0], late(on_top)[0], level()) == (31, 31, 0.11)
    case.undo()
    assert (late(nid)[0], late(on_top)[0], level()) == (32, 32, 0.12)


# ---------------------------------------------------------------- a bump of several days is not a one-off


def test_a_bump_of_several_days_is_not_told_as_a_one_off_that_is_back_to_normal(load):
    # late rows of 400 a day: three days around 40% in a series around 10%. The period-to-period rule calls the
    # first of them a one-off that is back to normal after - the next day is at 30%
    late = [34, 41, 35, 46, 40, 36, 44, 167, 122, 162, 42, 37, 45, 46, 36, 36]
    plain = stats.time_verdict([hits / 400 for hits in late])
    assert (plain.kind, plain.at, plain.one_off.back_to_normal) == ("one_off", 7, True)
    assert not one_off_stands(plain, weeks_of(late, 400), 0.10)
    alone = [44 if day in (8, 9) else hits for day, hits in enumerate(late)]  # the same day on its own stands
    plain = stats.time_verdict([hits / 400 for hits in alone])
    assert (plain.kind, plain.at) == ("one_off", 7) and one_off_stands(plain, weeks_of(alone, 400), 0.10)
    for days, kind in ((1, "one_off"), (3, "none"), (5, "none"), (7, "none")):  # and through Explore, by day
        rows = generate(8400, 1, chance=lambda row, day: 0.45 if 35 <= day < 35 + days else 0.10)
        case, nid = load(rows)
        verdict = ask(case, nid, time={"col": "day", "grain": "day"}, dims=[{"col": "d1"}])["trend"]["verdict"]
        assert verdict["kind"] == kind, (days, verdict["sentence"])
        if kind == "one_off":
            assert verdict["at"] == (FIRST + timedelta(days=35)).isoformat() and " was a one-off: " in verdict["sentence"]
