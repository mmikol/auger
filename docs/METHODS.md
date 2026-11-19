# How the numbers are worked out

> **Sections 1 to 12 are retired (2026-11-18).** They describe the Explore view, which the page no longer shows: Auger
> does no analysis of its own. The modules (`app/explore*.py`, `app/stats.py`) and their tests are still in the
> repository and still pass, so the sections stay as the record of what they do. **Section 13** (operations) is current.

Every rule the Explore view applied, in plain words, with the function that implements it and a
small worked example from the practice case (now the test fixture `tests/fixtures/late_deliveries`, cleaned as its
`truth.json` describes: 24,016 shipments, 23,493 delivered, 2,056 of them late = 8.75%).
The thresholds are named constants at the top of `app/explore.py`; the arithmetic is
`app/stats.py`. If a rule here and the code ever disagree, the code is what runs - fix this page.

Words used throughout:

- **Scope**: the rows that count at all ("status is Delivered"). **Path**: the drill inside the
  scope ("Kestrel Logistics → Reno NV"). **Here** = scope and path. **Everything else** = the
  rows of the scope that are off the path.
- **Segment**: the rows with one value of a column (one carrier, one weight range, one week).
- **Uncertainty** of a number: how far it would typically move if the same process ran again
  on as many rows. Twice the uncertainty either side is the "likely range".

## 1. One shape for every measure (retired: Explore)

*`explore_measure.measure_model`, `stats.Sums`*

Every measure is two numbers per row: a **top part** and a **bottom part**. Its value for any
group of rows is the sum of the tops divided by the sum of the bottoms.

| Measure | top part of a row | bottom part of a row |
|---|---|---|
| Count of rows / total of x | 1 / x | none (the value is just the sum) |
| Average of x | x | 1 |
| Total x divided by total y | x | y |
| % of rows where a condition holds | 1 if it holds, else 0 | 1 |

A row on which a part cannot be worked out (a blank amount, a comparison with a blank cell) is
**left out and counted**, with the reason: "523 rows left out: delivered_date > promised_date
cannot be worked out (a value it needs is blank)". A blank is never treated as zero or as "no".

Measures whose parts do not add up across segments (median, percentiles, lowest, highest, number
of different values) are refused, with the advice to use "% of rows where" instead.

Whether lower or higher is better is guessed from the measure's name (late, cost, damage, delay,
return, error ... are better when lower) unless the measure says so itself.

*Example.* "% of delivered shipments that were late": top = 1 on a delivered shipment that
arrived after its promised date, bottom = 1 on every delivered shipment. Here: 2,056 / 23,493 =
8.75%. The 523 shipments not delivered yet are left out.

## 2. A segment against everything else

*`stats.segment_vs_rest`, `explore_cards.build_cards`*

Each segment of each column is compared with **all the other rows here** (not with the average,
which contains the segment itself):

- **gap** = the segment's value minus the value of everything else;
- **share** = the segment's share of the volume (of the bottom part; of rows for a total);
- **impact** = gap × the segment's volume: how many units of the top part the gap is worth;
- **score** = share × (1 − share) × the cautious gap, where the cautious gap is the gap pulled
  toward zero by twice its uncertainty. A large gap on few rows scores low; so does a tiny gap on
  many rows. Scores are in the measure's own units, so they compare across columns.

A segment can be reported only when it has at least 30 rows on each side (for a % also at least
5 hits and 5 misses on each side) and its gap is at least 10% of the overall value.

Cards are ordered by how strongly their column separates the measure (`stats.dimension_spread`:
the volume-weighted distance of the segments from the overall value, beyond what luck gives).

For a total ("total freight cost") the comparison is made on its per-row average, and the
sentence reads "Kestrel has 18% of rows but 24% of total freight cost".

*Example.* Kestrel Logistics: 853 late of 4,180 = 20.4%; everything else 1,203 of 19,313 = 6.2%;
gap +14.2 points on 17.8% of delivered shipments; impact 0.142 × 4,180 = 593 late shipments.
The gap's likely range is +12.9 to +15.5 points, so the score is 0.178 × 0.822 × 0.129 = 0.019.

## 3. "Is it just noise?" - Solid / Likely real / Could be noise / Too few rows

*`stats.noise_label`, `stats.segment_noise`, `stats.change_noise`, `explore_cards.noise_of`*

Two separate pieces of evidence; the label is the **weaker** of the two.

**Evidence 1 - the rows.** How many uncertainties wide is the gap, and what is the chance that
luck alone produces a gap that wide? That chance is multiplied by the number of segments that
were scanned (45 on the practice case), because the more segments are looked at, the more lucky
gaps turn up. A cut the user picked themselves counts once. The uncertainty is taken the more
cautious of two ways (each side's own spread, or the overall spread on both sides), so a small
segment that came out low by luck does not vouch for itself (`stats.luck_z`).

**Evidence 2 - over time.** Does the gap show up period after period, or does it come from one
or two bad weeks?

- A segment against everything else: in how many periods (with at least 20 rows on each side)
  did the segment sit on the same side as overall? (`stats.same_side_periods`)
- A against B over time: every period of A is paired with every period of B, at the finest of
  day / week / month whose periods all hold at least 30 rows; the count is in how many pairings B
  came out higher (`stats.mann_whitney`). With fewer than 5 periods a side, the change is set
  against the usual period-to-period swing instead, which can never give more than "Likely real".

| Label | Rule |
|---|---|
| **Solid** | chance × segments scanned ≤ 1%, **and** over time: same side so often that luck would manage it at most 5% of the time (pairings: at most 0.1%) |
| **Likely real** | chance × segments scanned ≤ 10%, **and** over time: same side in at least two thirds of the periods (pairings: at most 1%; or the change is at least 4 usual swings) |
| **Could be noise** | anything else; the sentence gives the likely range |
| **Too few rows to say** | under 30 rows on either side |

The label next to the headline number - the rows on the path against everything else - counts
the same chances: the segments on screen. A cut is usually picked because its bar stood out, so
it is judged like the segment it was before the click, and the two labels agree.

With fewer than 6 usable periods the over-time check cannot decide; the rows decide, except that
a segment on the gap's side in under two thirds of them is held at "Likely real". Without a date
column the label rests on the rows alone and says so.

*Examples.* Kestrel: "Solid: 4,180 rows vs 19,313; worse in 7 of 8 weeks." Kestrel out of Reno
since March 9: "Solid: 1,334 rows vs 22,159; worse in 3 of 3 weeks." Reno inside Kestrel over
the whole period is "Could be noise: clear gap overall, but worse in only 5 of 8 weeks" - true:
the problem only exists in the last three weeks, which is what the trend then shows.

## 4. What stands out

*`explore_standouts.candidates`, `pick`, `build_standouts`, `cautions`*

At most five sentences, in this order: data cautions, the trend's verdict, segments on the worse
side by score, one bright spot (the best segment on the better side).

A segment is a candidate when it can be reported (section 2) and its gap survives evidence 1
with every scanned segment counted. Then, from the best score down:

1. A column with two values reports only its smaller side. Three or more segments of a column
   that point the same way become one sentence ("north and south together").
2. When most (80%) of a candidate's rows are inside a segment already picked - or it contains
   most of that segment, or it points the other way - it is judged again **with that segment's
   rows set aside on both sides**. If nothing is left it gets no sentence, only a chip on its bar
   ("mostly the same rows as Kestrel Logistics"). If something is left, the sentence says so:
   "Express (Kestrel Logistics and Reno NV aside) runs 3.9% vs 7.3% elsewhere".
3. A narrower segment that keeps 80% of a wider one's excess is told instead of the wider one.
4. Blank segments are never standouts (they belong to the data checks).
5. Nothing left: "No single cut explains much."

Cautions (at most two): a join that repeats rows; a few giant rows holding over 10% of a total
(beyond the upper quartile + 10 × the distance between the lower and the upper quartile); unfinished periods; an average of a column
that already holds percentages; 5% or more of the rows left out of the measure.

Other sentences: "k of K values make up 80% of the total" for a total concentrated in a few
values (`concentrationstandout`); "the higher the range, the higher the measure" when a value
moves strictly one way across four or more ordered ranges (`bands_standouts`).

## 5. A jump, a rise, a one-off

*`stats.time_verdict`, `explore_trend.build_trend`*

The trend is judged on complete periods only. A period is **unfinished** - drawn hollow and left
out - when the data stops part-way through it (first or last period), when the path's own date
conditions cut it in two, or, at the end of the timeline, when over 10% of its rows cannot be
judged yet and that is more than twice the usual share (`stats.hollow_periods`). For a rate,
periods with under 20 rows are not judged.

Every period is compared with every later one ("was the later one higher?"). That one table of
pairings feeds both checks:

- **Steady rise / fall** (6+ periods): later periods are higher (or lower) far more often than
  luck would give; the slope quoted is the middle one of all period-to-period slopes.
- **Jump** (8+ periods, 4+ on each side): the split where "before" and "after" differ most. It
  is Solid / Likely when luck would give such a split at most 0.1% / 1% of the time. Short series
  cannot reach that, so: every period since above every period before → Likely; and with a clear
  gap between the two levels (at least half the wider side's range) → Solid. The step is dated
  where two flat levels fit best, and the sentence quotes the typical (middle) value on each side.
  A step with only 3 periods on one side (5 | 3 in 8 weeks), which the 4-a-side check cannot see,
  is Likely - never Solid - when at that dating no period since overlaps a period before and the
  gap between the two levels is at least the wider side's whole range.
- When both fire, the one that misses the data by less wins (two flat levels against a straight line).
- **One-off** (12+ periods): one period at least 5 usual wiggles away from its four neighbours.
  The usual wiggle is the typical period-to-period change, measured twice: by the middle change
  (which a spike cannot move) and by the average change away from the flagged periods, raised a
  little when few periods measure it (by 1.5 / the number of changes used). The period must clear
  5 of the larger one. In Explore it must also stand on its rows: against the other judged periods
  taken together, luck must give such a period at most 10% of the time, every period having had its
  chance to be the one - and stand alone: when the period before or after it is at least half as
  far, on the same side, from the middle value of the other periods, it is a bump of several
  periods and gets no verdict (`explore_trend.one_off_stands`). Three or more such periods are a
  spiky series, not a one-off.
- Otherwise: "no clear pattern".

*How often this is wrong on chance alone.* 1,500 tables of pure chance (4,000 rows, 12 weeks, four
measures each): a trend verdict was claimed in 1.9% of 6,000 answers - a step in 1.1%, a one-off in
0.5%, a rise or fall in 0.4% - and in 1.3% over 26 weeks. Before the second measure and the rows
check the one-off alone was claimed in 3.7%.

*Example.* By day: "stepped up around Mar 9, 2026: typically 6.5% before, 13.3% since" - Solid:
days since were higher than days before in 639 of 665 pairings. By week there are only 8 points
(5 before, 3 since): every week since is above every week before with a clear gap, so the same
step is found, labelled Likely real. The step's date is offered as the split for a comparison.

## 6. Comparing A with B

*`explore_compare.plan_sides`, `from_rest`, `from_tables`, `compare_body`; `stats.change_gap`, `stats.bridge`*

Three comparisons, all inside the scope:

| Comparison | A | B |
|---|---|---|
| This against the rest | everything else (scope, off the path) | here |
| Before and after | rows here with the column below the split value | rows here at or above it |
| Two filters | rows here that filter A picks | rows here that filter B picks |

A row with a blank in the split column is on neither side. A row that both filters pick counts
on both sides, and the response says how many such rows there are.

**The difference** is B minus A. Its noise label is section 3's: for this-against-the-rest the
label of the path itself; otherwise evidence 1 on the two sides plus the pairing of their periods.

**Totals over periods of different length** would compare 5 weeks with 3. So when a total is
split on a date and the two sides cover a different number of days, both are shown **per week**
(per day when either side is shorter than 14 days), and the response says so. A side's days run
from the first day with rows to the day before the split, and from the split to the last day
with rows (a split at a time of day counts that day on both sides). Rates need no such scaling. Periods are not trimmed: unfinished periods are flagged
by the trend, not dropped from a side.

*Example.* Split on ship_date at 2026-03-09: 971 late of 14,770 = 6.6% before, 1,085 of 8,723 =
12.4% since: +5.9 points. "Solid: 8,723 rows vs 14,770; worse in 643 of 735 day-to-day
pairings." Total freight cost over the same split is shown per week (35 days against 21).

### The bridge: mix and like-for-like

*`stats.bridge`; in the response: `cmp` on every segment, `bridge` on every card*

A rate can change for two reasons, and for every column the difference is split **exactly** into
the two - nothing is left over:

- **like-for-like**: the same segments performing differently;
- **mix**: volume shifting between segments that run at different levels.

For each segment, with w = its share of the volume on a side, r = its value on a side and
R = the overall value on a side:

```
like-for-like = average of its two shares × (r in B − r in A)
mix           = (share in B − share in A) × (average of its two values − average of R in A and R in B)
contribution  = like-for-like + mix
```

Added over the segments of a column, like-for-like + mix = R in B − R in A.
A segment that exists only in B is tagged **new** (only in A: **gone**); it has no like-for-like
change, so all of its effect is mix. A folded "All others" line carries the sum of its segments.

For a **total**, the same split is made on its per-row average and a third part is added:
**volume** = the average of the two per-row levels × the change in the number of rows. Then
volume + mix + like-for-like = the change of the total, and each segment's contribution is
simply its own total in B minus in A.

*Example (carrier, before / after March 9).* Kestrel: share 14.5% → 23.4%, late rate 7.8% → 33.6%.
Like-for-like = ½(0.145 + 0.234) × (0.336 − 0.078) = +4.88 points. Mix = (0.234 − 0.145) ×
(½(0.078 + 0.336) − ½(0.066 + 0.124)) = +1.00 point. Contribution +5.88 points. All five
carriers together: like-for-like +4.50, mix +1.36, total +5.86 points = 12.44% − 6.57%.
By origin instead: like-for-like +5.95, mix −0.08 - the same +5.86.

### Drivers

*`explore_compare.find_drivers`, `compare_standouts`*

A segment is named as a driver of the difference when (a) it has 30+ rows on its sides, (b) its
contribution is at least 10% of the difference, (c) its own change is clear of luck with every
scanned segment counted, and (d) it accounts for at least 1.5 times as much of the difference
as it holds of the volume - where every segment moved alike, the biggest one is not a driver.
No driver is named when either side of the comparison has under 30 rows.
At most three are named, at most two per column; one segment that pulls the other way is told as
a bright spot. A share above 100% is not printed (other segments offset it).

*Example.* "Kestrel Logistics: 33.6% since Mar 9, 2026 vs 7.8% before Mar 9, 2026 (+25.8
points), on 23% of delivered shipments vs 14%. It accounts for +5.9 points of the +5.9 points
overall." and Reno NV likewise (+6.2 points): the driver is Kestrel out of Reno. Inside Kestrel:
"went 7.8% → 33.6% (+25.8 points). Reno NV accounts for +22.6 points (88%)."

## 7. The like-for-like guard: Holds / Partly mix / Mostly mix / Reverses

*`stats.like_for_like_guard`, `stats.combine_guards`; `explore_compare.guard_body`, `guard_positions`*

A segment can look bad only because of **where** its volume sits (a carrier that mostly serves
the hard lanes). The guard is the bridge of section 6 with A = everything else and B = the
segment, over another column: L = the like-for-like part = the gap that is left when the segment
is compared with everything else on the same values of that column.

| Label | Rule (g = the raw gap) |
|---|---|
| **Holds** | L is at least 80% of g |
| **Partly mix** | 50% to 80% |
| **Mostly mix** | 0 to 50% (or L has the other sign but is within its own noise) |
| **Reverses** | L has the other sign and is at least twice the uncertainty away from zero |
| **Cannot compare** | under 30% of the two sides' volume sits on the same values |

The check runs over up to five other columns - the ones that separate the measure most, columns
with more than 50 values or that restate the measure aside - and the **worst** label wins. When
one side has values the other lacks, L is taken on the values both have.

**Two moves that cancel out** (`stats.hidden_offset`): when a difference is within its noise but
its like-for-like part and its mix part are each at least twice the uncertainty and pull in
opposite directions, the guard says so instead, and a comparison leads with it as a caution:
"Late rate looks flat overall, but two moves cancel out: ...".

Where it is shown: on the headline number (`here.guard`: the path against everything else), on
every segment standout, and on a comparison (`compare.guard`: A against B; not for totals, whose
bridge already shows volume, mix and like-for-like). A count of rows has no gap to guard.

*Example.* Kestrel against everything else: +14.2 points raw, +10.8 points on the same origins
(76%): "Partly mix" - Kestrel ships more out of Reno, where its problem sits. On the same weeks,
weekdays and cost ranges the gap holds. Kestrel → Reno NV against everything else: Holds
("Still 20.2 points worse on the same week of ship_date, weekday of ship_date, ...").

## 8. Hot spots: it is the combination

*`stats.hot_cells`, `stats.combination`; `explore_pairs.read_pairs`, `pairs_body`, `combination_standout`*

For every pair of the six most telling columns, each cell (one value of each) is compared with
"the same row elsewhere" and "the same column elsewhere". A cell is **hot** when it has 30+
rows and is worse than both, each clear of luck with every cell of the table counted (chance ×
cells ≤ 10%). A carrier that is bad everywhere is a stripe, not a hot spot: its cells are no
worse than the same carrier elsewhere. A column with more than 12 values keeps its 11 largest;
the others fold into one cell that is part of every "elsewhere" but is never reported.

Each pair with a hot cell comes with a heatmap. When up to three hot cells hold at least 60% of
what sets a standout segment apart (its excess over everything else), the combination is told
**instead of** the segment - once, even if both of its sides stood out.

*Example.* "It is the combination: Kestrel Logistics on Reno NV runs 31.5%; Kestrel Logistics
elsewhere 7.6%; others on Reno NV 6.0%. This combination holds 95% of what sets Kestrel
Logistics apart." (2,239 shipments). That replaces both "Kestrel runs 20.4% ..." and "Reno NV
runs ...".

## 9. The path: share of volume, share of the problem

*`explore._path`*

After each step of the drill: what share of the scope's volume is left, and what share of the
problem (of the top part; for a "higher is better" %, of the misses).

*Example.* "31% of late shipments come from 5.7% of delivered shipments: Kestrel Logistics →
Reno NV → since Mar 9, 2026" (630 of 2,056 late; 1,334 of 23,493 delivered).

## 10. Size it

*`explore_size.size`; `stats.size_it`, `stats.best_quarter_level`*

**gain = (level here − benchmark) × volume here**, in units of the top part (late shipments,
dollars). The range runs from half-way (half the gain) to all the way.

The benchmark is one of:

- **everything else**: the value of the rest of the scope;
- **the best quarter of peers**: the peers are the other values of the last column the path
  names (for Kestrel → Reno NV: Kestrel out of the other origins); those with 30+ rows and 1%+ of
  the peers' volume are lined up best first, and the benchmark is the level reached once a
  quarter of their volume is counted;
- **a typed target**.

Rules:

- **Same dates.** Date conditions on the path apply to the benchmark as well: "Kestrel → Reno NV
  → since Mar 9" is sized against everything else since March 9.
- **After a step.** When the trend of the rows on the path shows a Solid or Likely step and the
  path has no date condition of its own, the rows since the step are sized (the run-rate), and
  a caveat says so. `"since_jump": false` sizes the whole period.
- **Mix.** When the guard of section 7 does not hold, the gain is sized on the like-for-like gap
  L instead of the raw gap, and the raw figure is reported as overstated.
- **Per week and per year.** days = the days the scope covers inside the dates picked.
  Per week = gain × 7 / days. Per year = gain × 365 / days, and only from 28 days of data;
  from 28 to 179 days with the caveat "assumes the rest of the year looks like these N days".
- **Money.** gain × the cost of one unit, when one is typed (logged as an assumption). A total
  that is already money needs none.
- Nothing is gained when here is already at or better than the benchmark. A measure with no
  value here (nothing to divide by) is not sized at all.
- **Could be luck.** A gain sized against everything else on a gap labelled "Could be noise" or
  "Too few rows to say" is worked out all the same, and the sentence and a caveat say so.
- **Whole things.** When the top part counts rows (late shipments), the sentence tells the gain
  whole - "about 548 fewer late shipments", never "547.9" (under half a row it keeps its
  decimals). The response's numbers and the "math" line keep the decimals, so the working
  multiplies out. Sized like-for-like, the sentence quotes the like-for-like level it starts from.
- Every sizing assumes the volume stays the same; the "math" line shows the multiplication.
- **Measured against what.** The sentence and the "math" line name the benchmark together with
  its dates: "everything else since Mar 9, 2026", never a bare "everything else" when dates were
  picked or a step was found.
- **Open problems in Data.** While the Data view lists copies of rows, a repeated key, several
  spellings of a value in a column the path or the measure reads, or two units in the amount
  added up - found, not fixed, not dismissed - the sentence ends "Not final: N open problems in
  Data change this figure." and each one is a caveat. Only problems already found are read (the
  Data view finds them when the table is opened); sizing never runs the checks itself.

*Example.* Kestrel → Reno NV: the step on March 9 is found, so the 1,334 delivered shipments
since then are sized against everything else since then (6.2%; the guard holds):
(47.2% − 6.2%) × 1,334 = 547.9 late shipments in 21 days; × 7 ÷ 21 = 182.6 a week; × $12.50 =
$2,283 a week ($2,282.73), half-way $1,141. No yearly figure: 21 days is under 28. The sentence
reads "about 548 fewer late shipments in these 21 days, roughly 183 a week ($1,141–$2,283)".

*The same sizing on the table as it arrives* (36 copies of rows, 18 shipment ids kept twice,
three spellings of Kestrel Logistics) gives a different figure, and both are arithmetically right
for their rows: (47.4% − 6.7%) × 1,237 = 503.5 late shipments, $2,098 a week. The 97 Kestrel →
Reno NV shipments under the other spellings are missing from the segment and sit in "everything
else", which makes the segment smaller and the benchmark worse. The figure to defend is the one
on the cleaned table (547.9, $2,282.73 a week); the other one carries "Not final: 4 open problems
in Data change this figure." until the offered fixes are taken.

## 11. The thresholds, in one place

All in `app/explore.py` (several are the constants of `app/stats.py`).

| What | Value | Name |
|---|---|---|
| Rows on each side before a gap is judged | 30 | `MIN_ROWS` |
| Hits and misses on each side (%) | 5 | `MIN_HITS` |
| Smallest gap worth telling | 10% of the overall value | `MATERIAL_GAP` |
| Cautious gap | gap − 2 uncertainties | `CAUTION` |
| Solid / Likely: chance × segments scanned | 1% / 10% | `SOLID_CHANCE`, `LIKELY_CHANCE` |
| Over time: same side by luck at most | 5%, from 6 periods of 20+ rows a side | `SIGN_CHANCE`, `SIGN_MIN_PERIODS`, `SIGN_MIN_ROWS` |
| Period pairings: rows a period needs | 30 | `PAIRING_MIN_ROWS` |
| Sentences shown / cautions / per column | 5 / 2 / 2 | `MAX_STANDOUTS`, `MAX_CAUTIONS`, `MAX_PER_DIM` |
| "Mostly the same rows", "keeps the excess" | 80% / 80% | `OVERLAP_SHARE`, `EXCESS_KEPT` |
| Giant rows | beyond the upper quartile + 10 × the quartile distance, holding 10%+ | `GIANT_FENCE`, `GIANT_SHARE` |
| Unfinished period | 10%+ left out, 2× usual, 10+ rows | `HOLLOW_SHARE`, `HOLLOW_TIMES`, `HOLLOW_ROWS` |
| Trend: periods for a rise / a step / a one-off; rows a period of a rate needs | 6 / 8 / 12; 20 | `stats.TREND_MIN_POINTS`, `JUMP_MIN_POINTS`, `ONE_OFF_MIN_POINTS`, `TREND_MIN_ROWS` |
| Step and rise: luck at most (Solid / Likely) | 0.1% / 1% | `stats.TIME_SOLID`, `TIME_LIKELY` |
| One-off | 5 usual wiggles (the larger of two measures, the second raised by 1.5 / changes used); on its rows, chance × periods ≤ 10%; at most 2 | `stats.ONE_OFF_WIGGLES`, `ONE_OFF_SHORT`, `LIKELY_CHANCE`, `stats.ONE_OFF_MAX` |
| Guard: columns checked / values a column may have | 5 / 50 | `GUARD_DIMS`, `GUARD_MAX_VALUES` |
| Guard labels | 80% / 50% / 30% comparable | `stats.GUARD_HOLDS`, `GUARD_PARTLY`, `GUARD_MIN_COMPARABLE` |
| Drivers: named / per column / share of difference / times its volume share | 3 / 2 / 10% / 1.5 | `DRIVERS`, `DRIVERS_PER_DIM`, `MATERIAL_GAP`, `DRIVER_LIFT` |
| Totals per day instead of per week | a side under 14 days | `PER_DAY_UNDER` |
| Hot spots: columns paired / values kept / pairs told | 6 / 12 / 3 | `PAIR_DIMS`, `PAIR_MAX_VALUES`, `MAX_PAIRS` |
| Hot cell / cells standing in for a segment | 30 rows / up to 3 holding 60% | `HOT_MIN_ROWS`, `HOT_MAX_CELLS`, `HOT_MIN_SHARE` |
| Size it: peers / best share / yearly from / caveat under | 30 rows and 1% / 25% / 28 days / 180 days | `stats.PEER_MIN_ROWS`, `PEER_MIN_SHARE`, `BEST_QUARTER`, `YEAR_MIN_DAYS`, `YEAR_CAVEAT_DAYS` |

## 12. Where this differs from the design document

`docs/design/root-cause-analytics.md` is the plan; these are the places where the code does
something else, each for a reason found while building and testing.

- Evidence 1 uses the more cautious of two uncertainties (section 3); the design used each
  side's own. With the design's, pure-noise tables regularly produced a "Solid" small segment.
- Under 6 usable periods the over-time check does not decide (the design had no rule).
- The guard's L is taken on the values both sides have, and "Reverses" also asks L to be clear
  of its own uncertainty.
- The step of a jump is dated where two flat levels fit best; the test itself is the design's.
  A step with 3 periods on one side is called Likely on a gap of the wider side's whole range
  (the design's 4-a-side check missed the practice case's own step by week).
- A one-off must clear a second measure of the usual wiggle, stand on its rows and stand alone
  (section 5). The design's rule alone called a one-off on 3.7% of pure-chance tables at 12
  weeks, and called the first day of a bump of several days "a one-off, back to normal after".
- Size it tells counted things whole, and says when the gap it sizes could be luck. It names the
  benchmark with its dates and says "Not final" while problems found in Data are open.
- The path against everything else is given as many chances as there are segments on screen (the
  design gave it one, "since the user picked this cut"). On 40 tables with nothing in them
  (30,000 rows, 12 columns), drilling into the widest bar of the first card read "Likely real" or
  "Solid" 28 times with one chance, once with the segments counted.
- A driver must account for 1.5 times its share of volume (the design had no such rule; without
  it the largest segment is always "the driver" of a change that happened everywhere).
- A comparison does not trim unfinished periods off its sides; the trend flags them.
- Sizing compares over the same dates (the path's date conditions, or the rows since a step,
  apply to the benchmark too).
- In a comparison the pairs of section 8 are not worked out again (they do not depend on it).

## 13. Operations: how the calculated columns and tables get their numbers

These are worked out only when the user adds the step or the table (`docs/SPEC.md` 15); nothing
here is offered or judged by the app. Code: `app/ops_window.py`, `app/ops_values.py`,
`app/ops_tables.py`; each is checked against the same sum written in plain Python in
`tests/verification/ops/`.

- **Blank cells** give a blank result and count towards no total, average, rank or spread.
  Blank text and an empty cell are the same. "Within groups" treats blank as one group.
- **Percentages** are 0 to 100. A % of a total of 0 is blank.
- **Spread** is the sample one (divide by n - 1). **Quarter points** are interpolated, the usual
  spreadsheet way.
- **Running %** (`running`, `fn: "pct"`): the running total divided by the group's whole total.
- **Running lowest / highest** (`fn: "min"` / `"max"`): the smallest or largest value so far, blanks skipped.
- **Rank**: equal values share a rank; "share" then skips (1, 1, 3), "dense" does not (1, 1, 2),
  "row" numbers every row, the earlier one first.
- **Scale**: 0 to 1 is (value - lowest) / (highest - lowest); "spreads" is (value - average) /
  spread. Both are blank when every value of the group is the same.
- **Flag unusual**: "far from average" is more than `k` spreads from the average (3 unless
  typed); "outside the usual range" is below the lower quarter point or above the upper one by
  more than 1.5 times the distance between them (`ops_window.FENCE`). A group too small or too
  even to have a spread flags nothing.
- **Bands**: equal width cuts lowest-to-highest into N equal parts (the highest value falls in
  the last); equal count deals the rows, in order of value, into N bands of the same size, so
  equal values can land in neighbouring bands; typed edges give "under the first", "from a to
  b", "from the last".
- **Rounding** works on the number as written (2.675 to two places is 2.68), halves away from
  zero. **Whole months** between two dates count a month once its day of the month is reached.
- **Sample**: rows are shuffled by their identity and the seed, so the same seed keeps the
  same rows whatever else changes; a % keeps that share of each group, rounded to whole rows.
- **Pivot totals** are worked out from the rows themselves (an average of everything, not an
  average of averages). Only totals and counts can be shown as a %.
- **Relationships** (`relate`): for every pair of number columns, the straight-line (Pearson)
  strength over the rows where both cells are filled, from -1 (one falls as the other rises)
  through 0 (no straight-line link) to 1, with that number of rows beside it. A column that
  never changes has no strength (blank). At most 30 columns (435 pairs), strongest first. It
  is a description of the rows, not a claim that one column causes the other.
- **Describe**: per column the filled and blank cells, the different values, lowest, highest
  and most common (ties: the smaller value); for numbers also the average and the quarter
  points.
- **Count values**: rows per value (or combination of values), most common first, ties in order
  of value; `% of rows` is of all rows, `running %` adds up down the table to 100.

