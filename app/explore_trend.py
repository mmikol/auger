"""The trend of Explore (SPEC 8, design 2.7): the points of the timeline, which periods are
unfinished, and the verdict with its sentence. The maths is ``app/stats.py``; this module lines the
scan's periods up on the calendar and words the result.

The trend runs over the periods of the scope that the path's own date conditions reach. A period
those conditions cut in two is drawn unfinished ("partial") and kept out of the verdict, like a
period the data stops in or one whose outcomes are still to come.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, NamedTuple

from app import stats
from app.explore_measure import MeasureModel
from app.explore_scan import DAY_HI, DAY_LO, KEPT, ROWS, Scan
from app.explore_words import fmt_gap, fmt_value, period_label
from app.sqlutil import cell
from app.stats import Sums, TimeVerdict

_MONTHS = {"month": 1, "quarter": 3, "year": 12}


class TrendRules(NamedTuple):
    """Thresholds of the trend (set in ``app/explore.py``)."""

    hollow_share: float  # a period is unfinished when this share of its rows is left out ...
    hollow_times: float  # ... and that is this many times the usual share ...
    hollow_rows: int  # ... and at least this many rows (a handful can be luck), at the end of the timeline
    min_rows: float  # a rate over fewer rows than this in a period is not judged
    likely: float  # a one-off must also be this clear of luck on its rows, any judged period being the one


@dataclass
class Trend:
    """The timeline as the response and the standouts use it."""

    periods: list[date]  # every period from the first to the last the path's dates reach in the scope, in order
    here: list[Sums]  # the path rows of each period
    partial: list[bool]  # periods left out of the verdict: unfinished, or only partly inside the dates the path picks
    cut: list[bool]  # ... the latter: the path's own date conditions take only a part of the period
    verdict: TimeVerdict
    sentence: str
    body: dict  # the `trend` object of the response

    @property
    def split_at(self) -> date | None:
        """The first period of the new level when the verdict is a step."""
        return self.periods[self.verdict.at] if self.verdict.kind == "jump" and self.verdict.at is not None else None


def bucket(day: date, grain: str) -> date:
    """The first day of the period a day falls in (weeks start on Monday)."""
    if grain == "week":
        return day - timedelta(days=day.weekday())
    if grain == "month":
        return day.replace(day=1)
    if grain == "quarter":
        return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
    if grain == "year":
        return date(day.year, 1, 1)
    return day


def following(start: date, grain: str) -> date:
    """The first day of the period after the one starting on `start`."""
    if grain == "day":
        return start + timedelta(days=1)
    if grain == "week":
        return start + timedelta(days=7)
    index = start.year * 12 + start.month - 1 + _MONTHS[grain]
    return date(index // 12, index % 12 + 1, 1)


def calendar(first: date, last: date, grain: str) -> list[date]:
    """Every period from `first` to `last`, so a period without rows still has its place."""
    out, day = [], bucket(first, grain)
    while day <= last:
        out.append(day)
        day = following(day, grain)
    return out


def _edges_unfinished(periods: list[date], grain: str, days: dict[date, tuple[date, date]]) -> set[date]:
    """The first and the last period when the data covers less of them than of the periods in
    between: it starts later in the first, or stops earlier in the last, than in any other period."""
    known = [t for t in periods if t in days]
    if grain == "day" or len(known) < 3:
        return set()
    late = {t: (days[t][0] - t).days for t in known}
    early = {t: (following(t, grain) - timedelta(days=1) - days[t][1]).days for t in known}
    inner = known[1:-1]
    out = set()
    if late[known[0]] > max(late[t] for t in inner):
        out.add(known[0])
    if early[known[-1]] > max(early[t] for t in inner):
        out.add(known[-1])
    return out


def _change(value: Any, fmt: str) -> str:
    """The size of a change without its sign ("climbed about 0.4 points")."""
    return fmt_gap(abs(value), fmt)[1:] if isinstance(value, (int, float)) else fmt_gap(value, fmt)


def verdict_sentence(verdict: TimeVerdict, periods: list[date], measure: MeasureModel, grain: str) -> str:
    """The verdict in one plain sentence, from the sentence builders of stats."""
    name, fmt = measure.name, measure.format
    if verdict.kind == "jump":
        return stats.jump_sentence(
            name,
            period_label(grain, periods[verdict.at]),
            fmt_value(verdict.before, fmt),
            fmt_value(verdict.after, fmt),
            direction=verdict.direction,
        )
    if verdict.kind in ("rise", "fall"):
        return stats.trend_sentence(
            name,
            _change(verdict.slope, fmt),
            _change(verdict.total, fmt),
            verdict.points,
            verdict.higher,
            verdict.pairs,
            grain=grain,
            direction=verdict.direction,
        )
    if verdict.kind == "one_off":
        return stats.one_off_sentence(
            period_label(grain, periods[verdict.at]),
            fmt_value(verdict.value, fmt),
            fmt_value(verdict.usual, fmt),
            back_to_normal=verdict.one_off.back_to_normal,
        )
    if verdict.label == stats.FEW:
        return verdict.noise(grain).text
    return stats.no_pattern_sentence(name, verdict.points, grain=grain)


def one_off_stands(verdict: TimeVerdict, here: list[Sums], likely: float) -> bool:
    """A one-off is one period far from its neighbours for the usual period-to-period change, which
    a dozen periods measure loosely: on pure noise 1-2% of 12-week series still show one. So it must
    also stand on its rows (design 2.8, the label is the weaker of two pieces of evidence): the period
    against the other judged periods taken together - a rate against their rate, a total against
    their average total - with every judged period having had its chance to be the one. And it must
    stand alone: when the period before or after it is at least half as far, on the same side, from
    the middle value of the other periods, the series has a bump of several periods, which is neither
    "a one-off" nor "back to normal after"."""
    others = [here[i] for i in verdict.used if i != verdict.at]
    if not others:
        return False
    level = statistics.median(group.value() for group in others)
    reach = here[verdict.at].value() - level
    place = verdict.used.index(verdict.at)
    for i in verdict.used[max(0, place - 1) : place + 2]:
        if i != verdict.at and 2 * (here[i].value() - level) * reach >= reach * reach:
            return False
    change = stats.change_gap(Sums.total(others), here[verdict.at], per_a=len(others))
    chance = stats.chance_by_luck(change.z_luck)
    return chance is not None and chance * len(verdict.used) <= likely


def build_trend(scan: Scan, measure: MeasureModel, extra_names: list[str], rules: TrendRules) -> Trend | None:
    """The trend of the path rows over every period of the scope that the path's dates reach; None
    without a timeline. Which periods are unfinished is judged on the whole scope first; the trend
    then keeps the periods from the first to the last that hold rows on dates the path picks, so a
    drill to "since March 9" is not read as a step up from nothing on March 9."""
    time, depth = scan.plan.time, scan.plan.depth
    if time is None:
        return None
    seen = sorted({t for by_period in scan.periods.values() for t in by_period})
    periods = calendar(seen[0], seen[-1], time.grain) if seen else []
    rows_all, kept_all, reach, days = [], [], [], {}
    for t in periods:
        found = [by_period[t] for by_period in scan.periods.values() if t in by_period]
        rows_all.append(sum(row[ROWS] for row in found))
        kept_all.append(sum(row[KEPT] for row in found))
        reach.append(sum(scan.reach(row) for row in found))
        if found:
            days[t] = (min(row[DAY_LO] for row in found), max(row[DAY_HI] for row in found))
    left_out = [rows - kept for rows, kept in zip(rows_all, kept_all)]
    hollow = stats.hollow_periods(left_out, kept_all, share=rules.hollow_share, times=rules.hollow_times)
    cut_short = _edges_unfinished(periods, time.grain, days)
    partial = [t in cut_short for t in periods]
    for i in range(len(periods) - 1, -1, -1):  # outcomes still to come: only the latest periods, back from the last
        if not rows_all[i]:
            continue
        if not hollow[i] or left_out[i] < rules.hollow_rows:
            break
        partial[i] = True
    cut = [inside < rows for inside, rows in zip(reach, rows_all)]
    reached = [i for i, inside in enumerate(reach) if inside]
    kept = slice(reached[0], reached[-1] + 1) if reached else slice(0)
    periods, cut = periods[kept], cut[kept]
    partial = [flag or part for flag, part in zip(partial[kept], cut)]

    here = [scan.sums(scan.here_periods.get(t)) for t in periods]
    values = [group.value() for group in here]
    judged: dict[str, Any] = {"partial": partial}
    if measure.family == "rate":
        judged.update(rows=[group.n for group in here], min_rows=rules.min_rows)
    verdict = stats.time_verdict(values, **judged)
    if verdict.kind == "one_off" and not one_off_stands(verdict, here, rules.likely):
        verdict = stats.time_verdict(values, **judged, wiggles=math.inf)  # the same verdict with no one-off to find
    sentence = verdict_sentence(verdict, periods, measure, time.grain)

    points = [{"t": t.isoformat(), **scan.body(group), "partial": flag} for t, group, flag in zip(periods, here, partial)]
    extra = [
        {"name": name, "values": [cell(scan.extras[t][i]) if t in scan.extras else None for t in periods]}
        for i, name in enumerate(extra_names)
    ]
    at = verdict.at
    body = {
        "col": time.col,
        "grain": time.grain,
        "points": points,
        "extra": extra,
        "undated": int(scan.undated[depth][ROWS]) if depth in scan.undated else 0,
        "verdict": {
            **verdict.as_dict(),
            "at": periods[at].isoformat() if at is not None else None,
            "sentence": sentence,
            "noise": verdict.noise(time.grain).as_dict(),
        },
    }
    return Trend(periods, here, partial, cut, verdict, sentence, body)
