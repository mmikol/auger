## 1. Top ideas, ranked

1. **[MVP] One measure shape, one scan.** Every measure is two per-row parts, `a` (top) and `b` (bottom); value = Σa/Σb. Six sums per group (n, Σa, Σb, Σa², Σab, Σb²) give value, gap, noise check, change bridge and sizing; "everything else" is total minus segment. One `GROUPING SETS` query returns it all.
2. **[MVP] "What stands out": at most 5 sentences**, ranked by conservative impact, de-duplicated, each with a noise label and a "why" popover.
3. **[MVP] Exact change bridge** (waterfall A→B): volume → blend → like-for-like, no leftover, new and gone segments handled.
4. **[MVP] Noise labels built on counts of wins** ("worse in 11 of 12 weeks"), so the Q&A answer is a sentence.
5. **[MVP] Like-for-like guard** on every headline gap: Holds / Mostly blend / Reverses.
6. **[MVP] Root-cause path:** greedy auto-drill, max 3 levels: "31% of late shipments come from 4% of shipments: XPO → Reno–Dallas → since 3 Mar".
7. **[MVP] Time verdict** on every trend: Steady rise/fall, Jump, One-off, No clear pattern. "What changed then?" opens the bridge pre-filled.
8. **[MVP] Size it:** benchmark choice, half-way/all-the-way range, annualization rules, assumptions auto-logged.
9. **[MVP] Measure guards:** rows that cannot be judged, unfinished periods, numbers repeated by a join, a few giant rows.
10. **[MVP, small] Hot-spot test + heatmap**, offered only when a combination beats both single cuts.
11. **[LATER]** median and worst-10% measures, same-weekday baselines, three-way cuts.

## 2. Spec

Test names are for the builder; the UI shows only the sentences in 2.11.

### 2.1 Measure model

| Measure | a per row | b per row | Breaks down as |
|---|---|---|---|
| Sum of x / count of rows | x / 1 | none | parts add up |
| Average of x | x | 1 if x filled | blend + like-for-like |
| Rate Σx/Σy | x | y | same |
| % of rows where c | 1 if c true | 1 if c can be judged | same |
| Weighted average | x·w | w | same |
| Distinct count | – | – | values only; "groups overlap" unless segment counts add to the total |

- Rows missing something the measure needs are left out and counted on the measure chip: "1,204 rows left out: delivery date blank".
- Good direction (lower/higher) guessed from the name (late, cost, damage → lower); one-click flip.
- A sum gets a hidden "per row" companion rate; its standouts read "12% of shipments, 31% of detention cost".
- Averaging a column that already holds percentages → warn, offer the weighted average.
- % measures above 80% are phrased by their complement ("3% missed vs 1%"); differences of percentages are always "points".

Uncertainty (SE²) of any value, r = Σa/Σb: `V = n/(n−1)·(Σa² − 2r·Σab + r²·Σb²)/(Σb)²` (about s²/n for an average, p(1−p)/n for a %). For a sum, `V = Σa²`. Gap SE = √(V_seg + V_rest).

### 2.2 Dimensions
- **As-is:** 2–50 distinct values. **Long list** (51–2,000): top 12 by volume + "All others".
- **ID-like, skipped** (kept for "worst 20" lists): distinct/rows > 0.5, > 2,000 values, or median < 3 rows per value.
- **Numbers** (never a or b): ≤ 8 distinct → categories; else up to 5 equal-count bands from `quantile_cont(x,[.2,.4,.6,.8])`, edges snapped to 1/2/2.5/5×10^k; own bands for 0 (if ≥ 5% of rows) and blank.
- **Dates:** grain auto-picked for 8–60 points; extra dimensions day-of-week (span ≥ 4 weeks) and month-of-year (≥ 13 months).
- **Twins:** #groups(d1,d2) = #values(d1) = #values(d2) → same thing, keep the text one. Equal only to #values(d1) → d1 sits inside d2 (lane inside region); store the hierarchy.
- **Restates the measure:** segments near 0% and 100% (dimension explains > 90% of the variation) → skipped: "this column already says who was late". Filled only on problem rows (blank on ≥ 95% of the others) → reason column: count problem rows by reason.
- Scan the 30 best-filled dimensions; pairs for the top 6 by spread.

### 2.3 One pass
```sql
CREATE OR REPLACE TEMP TABLE x AS   -- per (node, measure, drill filter)
SELECT coalesce(carrier,'(blank)') d1, coalesce(lane,'(blank)') d2, dist_band d3,
       date_trunc('week', ship_dt)::DATE t,
       CASE WHEN ship_dt >= DATE '2026-03-02' THEN 'B' ELSE 'A' END ab,
       (delivered > promised)::INT::DOUBLE a, 1.0::DOUBLE b
FROM node_7 WHERE delivered IS NOT NULL AND promised IS NOT NULL;

SELECT GROUPING(ab,t,d1,d2,d3) gid, ab, t, d1, d2, d3, count(*) n,
       sum(a) sa, sum(b) sb, sum(a*a) saa, sum(a*b) sab, sum(b*b) sbb
FROM x GROUP BY GROUPING SETS ((),(t),(ab),
  (d1),(d2),(d3),            -- segments
  (ab,d1),(ab,d2),(ab,d3),   -- A vs B
  (t,d1),(t,d2),(t,d3),      -- each segment's history
  (d1,d2),(d1,d3),(d2,d3));  -- overlap, like-for-like, hot spots
```
Measured on synthetic data (DuckDB 1.5.6, 4 threads, on the host, not in Docker): 54 sets over 12 dimensions of 3–40 values took 73 ms at 100k rows, 356 ms at 2M.

### 2.4 Standout score
Share w (of Σb; of rows for sums), gap g = r_seg − r_rest:
- `g_c = sign(g)·max(0, |g| − 2·SE)` (conservative gap)
- **`score = w·(1−w)·|g_c|`**, in the measure's own units, so it compares across dimensions: effect × volume, and tiny segments die on the SE term.
- Eligible: ≥ 30 rows each side (for %: ≥ 5 hits and ≥ 5 misses each side), |g| ≥ 10% of the overall value.
- Second sort "Biggest gap": |g_c| among segments with w ≥ 2%.
- Card order: `spread = √Σ w·max(0, (r_seg − R)² − V_seg)`; top 6 open.

De-duplication, greedy from the best score:
1. Twins never compete; a two-value dimension reports only its smaller side.
2. ≥ 80% of a candidate's rows inside a picked segment → re-score on the rows outside; under 30 rows or g_c = 0 → dropped, shown as a chip "mostly the same rows as XPO".
3. Prefer the narrowest segment keeping ≥ 80% of the wider one's excess, `(r_seg − r_rest)·Σb_seg`.
4. Max 2 per dimension; ≥ 3 same-direction segments merge into one sentence.
5. Order: data cautions, time verdict, segments, one bright spot. A standout "(blank)" goes to checks.
6. Nothing eligible → "No single cut explains much."

**Root-cause path:** repeat the scan inside the best segment; stop at depth 3, a label below Likely, under 100 rows, or a score under 25% of the previous step. Each node shows share of volume and share of the problem.

### 2.5 A vs B
Default B = latest complete run of periods, A = same length before it; unfinished edge periods trimmed and stated.

Sums: `c_s = N_sB − N_sA`; Σc_s = Δ.

Ratios (mix-vs-rate, shown as "blend" and "like-for-like"); w = segment's share of Σb on that side, R = overall value:
```
like_for_like_s = ½(w_sA + w_sB) · (r_sB − r_sA)
blend_s         = (w_sB − w_sA) · (½(r_sA + r_sB) − ½(R_A + R_B))
Σ like_for_like + Σ blend = R_B − R_A      (exact)
```
New segment: set r_sA := r_sB, so its whole effect is blend, tagged "new"; gone segments mirrored. Total with a rate behind it (cost = shipments × cost per shipment): `ΔN = R̄·ΔD [volume] + D̄·Σblend + D̄·Σlike_for_like` (R̄, D̄ = A/B midpoints). Rounded bars use largest-remainder so they add to the rounded total.

### 2.6 Like-for-like guard (Simpson check)
Bridge with A = rest, B = segment, over each of the top 5 other dimensions. L = Σ like-for-like, g = raw gap.
- **Holds** L/g ≥ 0.8 · **Partly blend** 0.5–0.8 · **Mostly blend** 0–0.5 · **Reverses** L/g < 0 and |L| ≥ 2·SE.
- **Hidden offset** (A vs B): total change within noise, but L and blend each ≥ 2·SE with opposite signs.
- Comparable share = Σ min(share_seg, share_rest) over cells; under 30% → "cannot compare like-for-like".

### 2.7 Time verdict
One table of pair comparisons sign(y_j − y_i) over complete periods feeds both tests:
- **Steady rise/fall** (Mann–Kendall): S = Σ_{i<j} sign; z = (S ∓ 1)/√(T(T−1)(2T+5)/18); slope = median of all pairwise slopes. ≥ 6 points.
- **Jump** (Pettitt): U_k = Σ_{i≤k<j} sign; split at max |U_k|, ≥ 4 points each side; p ≈ 2·exp(−6K²/(T³+T²)). ≥ 8 points.
- Solid p ≤ 0.001, Likely p ≤ 0.01. Short series cannot reach that, so for jumps: no overlap between before and after → Likely; plus a clear gap ≥ half the wider side's range → Solid.
- Both fire → keep the smaller total miss (two flat levels vs a straight line).
- **One-off:** |y_t − median of its 4 neighbours| ≥ 5 × usual wiggle, wiggle = 1.4826·median|d − median(d)|/√2 over period-to-period changes d; ≥ 12 points; neighbours from the same side of a jump.

Simulated on pure noise: the jump rule fires in ≤ 3% of series (about 7% with mild carry-over between periods) and catches a 4-wiggle jump ≥ 96% of the time from 8 points.

### 2.8 "Is it just noise?"
Two pieces of evidence; the label is the weaker.

| Comparison | Evidence 1: rows | Evidence 2: periods |
|---|---|---|
| Segment vs rest | z = \|g\|/SE, p = `math.erfc(z/√2)`, times m (segments scanned; 1 if the user picked it) | sign test (`math.comb`): same side in k of T′ periods (≥ 20 rows each side, T′ ≥ 6) |
| A vs B periods | same; sums use z = Δ/√(Σa²_A + Σa²_B) | Mann–Whitney on period values (exact up to 13 a side), finest grain with ≥ 30 rows per period |
| Under 5 periods a side | same | \|Δ\| ÷ usual one-period swing (median \|change\|, ≥ 8 periods overall) |

- **Solid:** p·m ≤ 0.01 and (sign-test p ≤ 0.05, or Mann–Whitney p ≤ 0.001).
- **Likely:** p·m ≤ 0.10 and (k/T′ ≥ 2/3, or Mann–Whitney p ≤ 0.01, or swing ratio ≥ 4, which never exceeds Likely).
- **Could be noise:** anything else. **Too few rows to say:** under 30 rows a side.
- No usable periods → evidence 1 alone; the popover says it could not be checked over time.

Evidence 2 does not re-prove evidence 1; it catches gaps that come from one or two bad periods, and rows that move together.

### 2.9 Size it
- `gain = (r_seg − r*)·Σb_seg`, in units of the top part. r* = the rest; or the level the best quarter of peer volume already achieves (peers ≥ 30 rows, ≥ 1% of volume); or a typed target.
- Guard not "Holds" → size on L; show the raw figure as overstated.
- Range: half-way to all the way. If the top part is not money, ask "cost of one {unit}" (logged as an assumption).
- Annual = gain × 365/days covered. Under 28 days: per-week only. 28–179 days: caveat "assumes the rest of the year looks like these N days". After a jump: size on the run-rate since the jump.

### 2.10 Two dimensions
Hot cell = ≥ 30 rows and Likely-or-better worse than both "same row elsewhere" and "same column elsewhere". If up to 3 hot cells hold ≥ 60% of a standout segment's excess, the combination sentence replaces the single-cut one and a heatmap is offered: both dimensions ≤ 12 values after folding, one diverging scale centred on the overall value, thin cells hatched, table twin.

### 2.11 Sentences
- Standout: "{Seg} runs {r} vs {r_rest} elsewhere ({x}×, +{g} points) on {w}% of {volume}. Without it the overall would be {r_rest}, not {R}."
- Sum: "{Seg} has {w}% of {rows} but {p}% of {measure}." Concentration: "{k} of {K} {dims} make up {p}% of {measure}."
- Change: "{Measure} went {A} → {B} ({Δ}). {Seg} accounts for {c} ({share}%); {Seg2} offset {c2}."
- Bridge: "Of the {Δ}: {v} is volume, {m} is work shifting toward higher-{measure} {dims}, {l} is {measure} changing on the same {dims}."
- Reverses: "Careful: overall {B} looks worse than {A}, but on the same {dim} it is better in {n} of {N}. The gap comes from {B} doing more {seg}."
- Mostly blend: "{Seg}'s gap shrinks from {g} to {L} on the same {dim}: where it operates, not how it performs." Holds: "Still {L} worse on the same {dim1}, {dim2}, {dim3}."
- Rise: "{Measure} has climbed about {slope} per {grain}, {total} over {T} {grain}s; later {grain}s were higher in {c} of {P} pairings."
- Jump: "{Measure} stepped up around {date}: typically {b} before, {a} since." One-off: "{date} was a one-off: {y} vs a usual {med}; back to normal after."
- Hot spot: "It is the combination: {s} on {t} runs {r_st}; {s} elsewhere {r1}; others on {t} {r2}."
- Ordered bands (≥ 4, strictly rising): "The longer the {column}, the higher the {measure}: {r1} ({band1}) to {rK} ({bandK})."
- Path: "{p}% of {problem} come from {q}% of {volume}: {s1} → {s2} → {s3}."
- Labels: "Solid: {n} rows vs {n_rest}; worse in {k} of {T} weeks." "Likely real: clear gap, but held in only {k} of {T} weeks." "Could be noise: with {n} rows, gaps this size appear by luck; likely range {lo} to {hi}."
- Size: "If {seg} matched {benchmark} ({r} → {r*}): about {gain} fewer {unit} in these {days} days, roughly {annual} a year ({$lo}–{$hi}). Assumes volume stays the same."

## 3. Pitfalls and mitigations
1. **A join repeats a number; sums inflate.** Join steps record rows-out ÷ rows-in per side; columns from a multiplied side are tagged "repeated", and summing one raises a blocking caution with the fix (one row per key first).
2. **Open shipments and unfinished periods fake a recent improvement.** Periods whose left-out share is > 10% and > 2× usual are drawn hollow and excluded from verdicts and from B.
3. **A unit mix-up or typo dominates.** Rows beyond Q3 + 10×IQR holding > 10% of a sum become the first caution: "7 rows hold 23% of cost".
4. **Rows move together** (order lines of one shipment). Key-repeat warning: "shipment_id repeats 3.2× on average; this counts lines, not shipments"; plus evidence 2.
5. **Hundreds of segments scanned produce lucky gaps.** ×m, conservative gap, minimum rows: in a synthetic test with one planted carrier × lane problem, the 3 affected segments ranked top and 0 of 65 pure-noise segments got a label.
6. **Huge values lose precision in Σa² − ….** Store `e = a − R·b`; sum e, e², e·b instead.
7. **Causal wording.** Templates say "runs higher on" and "comes from", never "because"; the user writes the cause.

## 4. Cut list
- Regression, decision trees, "key driver" ML: cannot be defended in Q&A; the greedy path covers it.
- p-values and intervals as headline numbers: labels with reasons instead.
- Forecasting, seasonal decomposition: no use in 90 minutes.
- Sampling for speed: totals must match in every view; the full scan is fast enough.
- Median and percentile breakdowns: parts do not add up; use "% of rows over X".
- Three-way combinations: tiny cells, noise.
- Correlation and scatter matrices: banded numbers as dimensions do that job.
- Bootstrap, exact small-sample tests, shrinkage models, false-discovery procedures: one normal path, minimum counts, ×m.
- Auto-removing outliers: flag, never drop.

Checked here in memory, no files written, using DuckDB 1.5.6 from `~/Documents/GitHub/crossdock/.venv`: SQL shape and timing, bridge identities including new and gone segments (exact to float precision), the SE formula (matches a bootstrap), the time rules. Not checked: the judgment thresholds (10% materiality, 80% overlap, 60% hot-cell share, restated-measure rule), anything inside Docker, real case files.