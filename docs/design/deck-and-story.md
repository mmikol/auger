## 1. Top ideas, ranked

1. **[MVP] "Make this a slide."** One button on any Explore insight, comparison or "size it" result fills a slide: templated headline, chart in slide form, key-number callout, three bullets (where / when / what it is not), source line, speaker notes.
2. **[MVP] Live numbers in sentences.** Each number the app inserts is a chip bound to its query. Fix data upstream and chips recompute, showing "numbers changed: 87% → 88%". If the direction or top driver flips, the slide is flagged "story changed", never silently rewritten. Typed numbers are marked "not checked".
3. **[MVP] One slide model, three outputs.** A slide is a list of boxes in inches; present mode, PPTX and print-to-PDF all read it.
4. **[MVP] Automatic slide form for charts** (2.5).
5. **[MVP] Q&A pack assembled automatically** (2.9), with a present-mode palette: `Q`, type "noise", Enter; `Backspace` returns to where you were.
6. **[MVP] "Is it just noise?" card:** four plain checks, a verdict, a sentence to say.
7. **[MVP] Ghost deck from minute 0.** The five slides exist at case creation as question prompts, marked empty / drafted / backed by data; a storyline strip shows only the headlines, read aloud as one argument.
8. **[MVP] Readout check** in plain words: headline lacks a number or reads like a label; too long; over three bullets; numbers changed; highlighted segment under 30 rows; no source; plan row missing owner, date or KPI.
9. **[MVP] Speaker notes written automatically; two-window presenter view.**
10. **[MVP] Unplug-proof presenting.** Present mode freezes the deck, holds everything in the tab, and writes a PPTX safety copy to the case folder.
11. **[MVP] Live answers in Q&A.** `D` swaps a chart for its table; `E` opens it in Explore with its filters.
12. **[LATER]** Dumbbell and percentile-bar charts, action library by driver type, alt text.

## 2. Spec

### 2.1 Skeleton (15 minutes, 1:30 spare)

| # | Slide | Layout | Must contain | Time |
|---|---|---|---|---|
| 1 | Answer | Big numbers | Tiles: the move (94% → 87%), driver's share, cost per year. Bullets: recommendation, verb first; "based on" line (rows, dates, main caveat) | 2:00 |
| 2 | Driver | Chart + bullets, or two charts (where, when) | Highlighted chart; callout = the gap; bullets Where / When / Not | 4:00 |
| 3 | Size | Big numbers | Gap, units, dollars; the sum written out; low–high range; what is left out | 2:30 |
| 4 | Plan + owners | Plan table | Rows pre-labelled Stop it now / Fix the cause / Keep it fixed; owner is a role; KPI pre-filled "current → rest-of-network level" | 3:00 |
| 5 | Risks + next steps | Two columns | ≤3 risks, each with "how I'd check"; ≤3 next steps; strip: biggest assumption and its effect on the size | 2:00 |

Appendix pages are lettered (A1…), so the audience counts five. Phase-timer nudges: minute 10, write five guess headlines; minute 60, stop exploring; minute 80, one spoken run-through.

### 2.2 Headlines

A full sentence with a verb and a number, two lines at most (100 characters at 28 pt, 120 at 24 pt, then a warning). One formatter for headlines, chart labels and notes: whole percentages unless under 10 or the gap is under 1 point; gaps between percentages are "7 points"; money to 2–3 figures ($1.2M); estimates take "about". The verb follows the sign (fell, rose). Default is "explains X% of"; "because" only once the user states a mechanism.

| Use | Template |
|---|---|
| Answer, action first | Fix {driver}: it explains {share} of the {metric} drop ({a} → {b}) and costs about {$} a year |
| Answer, diagnosis first | {Metric} fell from {a} to {b} since {when}, and {share} of the drop is {driver} |
| Concentration | {Driver} is {share} of {problem} but only {share} of {volume} |
| Timing | {Metric} for {driver} stepped down in {when}, {a} → {b}, and has stayed there {k} weeks |
| Change in a rate | Of the {Δ}-point drop, {x} points are worse performance at {driver}; {y} are a shift in where volume goes |
| Size | Bringing {driver} up to the rest of the network is worth about {$} a year ({N} fewer {events}) |
| Plan | Three actions recover about {$} a year; the first shows in {KPI} within {time} |
| Plan row | {verb + object} · {owner role} · {by date} · {KPI}: {now} → {target} |

Driver bullets: "Where: {driver} runs {r} vs {rest} elsewhere ({n} shipments)." "When: since {date}, {k} of {n} weeks are worse than the typical week before." "Not: {dim2} and {dim3} show gaps under {x} points."
Size math line: "{N} extra late shipments per quarter × {$} each × 4 = {$}"; extra = (driver rate − rest rate) × driver volume.

### 2.3 Geometry (inches: x, y, w, h)

Slide 13.333 × 7.5; side margins 0.6. Every slide: kicker (0.6, 0.20, 12.13, 0.22); headline (0.6, 0.45, 12.13, 1.05); hairline at y 1.58; body 1.80–6.60; source (0.6, 6.85, 11.2, 0.30); page number (12.13, 6.85, 0.6, 0.30), right-aligned. Where a layout names a strip, it is (0.6, 5.95, 12.13, 0.65).

| Layout | Boxes |
|---|---|
| Chart + bullets | chart (0.6, 1.80, 8.0, 4.80); callout (8.9, 1.80, 3.83, 1.50); bullets (8.9, 3.55, 3.83, 3.05): ≤3, ≤85 characters |
| Two charts | subheads (0.6 and 6.82, 1.80, 5.92, 0.35); charts (0.6 and 6.82, 2.20, 5.92, 3.55); strip = takeaway |
| Big numbers | tiles at x 0.6, 4.74, 8.88 (y 1.80, 3.84 × 2.10): label, number, basis; math line (0.6, 4.05, 12.13, 0.40); bullets (0.6, 4.60, 12.13, 2.00): ≤3, ≤2 lines |
| Table | table (0.6, 1.80, 12.13, 4.00): header 0.40, ≤8 one-line rows × 0.45, ≤6 columns; strip = takeaway |
| Plan | table (0.6, 1.80, 12.13, 4.00): header 0.40, 3 rows × 1.20 or 4 × 0.90; widths # 0.45, Action 4.90, Owner 2.10, When 1.50, KPI 3.18; strip = expected result |
| Risks + next steps | column heads (0.6 and 6.82, 1.80, 5.92, 0.40); items (same x, 2.30, 5.92, 3.45): ≤3 each, bold line + plain line; strip = biggest assumption |
| Appendix: checks, changes log | table (0.6, 1.80, 12.13, 4.80): ≤9 rows × 0.45, continuation pages. Checks columns: What I found, Where, Rows, What I did, Effect on the answer. Log columns: #, Table, Change in plain words, Rows changed |
| Appendix: assumptions | same box, ≤7 rows × 0.60: Assumption, Comes from (prompt / data / my estimate), Why reasonable, If wrong |

Every chart slot is 5:3, so one capture shape serves all layouts. An empty box is not drawn and nothing reflows.

### 2.4 Type and color

Arial only: on both macOS and Windows (Calibri, Aptos and Helvetica each lack one), digits of equal width.
Sizes (pt): headline 28 bold (floor 24); kicker 10 caps; subhead 14 bold; column head 16 bold; bullets 16 beside a chart, 18 full width; tile number 54 (44 past 8 characters); callout number 40; tile label 14, basis 12; tables 14, appendix 11–12; chart text ≥12; source and page number 10.
Color: ink #1A1A1A, gray text #5F6672, hairline #D9DCE1, strip and callout fill #F2F4F7, plus the chart tokens "muted" and "emphasis". Accent at most three times per slide: driver's mark, key number, the callout's 0.06 in left bar. No red/green, no second accent, white background.

### 2.5 A chart on a slide

Each pin stores an "on-slide look" with five controls: highlight, how many, labels, note, order.

- Render fresh, off screen; never capture the visible chart (animation leaves half-grown bars, dark theme leaks in). Container = slot inches × 96 px (768 × 461; half-width 568 × 341), light tokens, white background, `animation: false`, capture on `finished` with `getDataURL({pixelRatio: 3})`. Font px = pt × 1.333. The browser posts that PNG; present mode, PDF and PPTX all show it, and the server never draws charts.
- No title, legend, tooltip or toolbox. Lines are named at their end; the measure once, top-left ("On-time delivery, % of shipments").
- Bars horizontal, largest first (natural order for time and size bands). Top 7 + "Other (12 lanes)", last and gray; top 5 in half-width slots. The driver is always pulled out of Other.
- A value on every bar, then no value axis or gridlines. Lines: label first, last and change point; four lines at most; "rest of network" is a labelled dashed line.
- One note per chart, anchored to a data point, built from chips ("7 points below the rest").
- Under 30 rows: hollow, labelled "n = 12", never highlighted or named in a headline.
- An unfinished last period is dashed and excluded from trend claims.
- Source line from the pin's lineage: `Source: {table} ({file}) · {n} {row noun} · {first date}–{last date} · excludes {filters}`; the noun comes from a per-table "each row is one ___" setting.

### 2.6 Which chart

| Question | Chart | Rule |
|---|---|---|
| Where is it concentrated? | Ranked bars, driver highlighted [MVP] | Counts for "most of the problem is here", rates for "this one performs worse"; volume share in text, never a second axis |
| Do a few causes make most of it? | Same bars, first k in accent, bracket "3 of 14 = 78%" [MVP] | Cumulative share in words, no cumulative line |
| When did it start? | Trend with a marked step [MVP] | Driver vs everyone else; gray band = range before; vertical marker; before and after averages labelled |
| What moved a total ($, late count, detention hours)? | Waterfall [MVP] | Start, five largest contributors, "all others", end; totals dark gray, driver accent, rest muted, signed labels |
| What moved a rate (on-time %, cost per unit)? | Mix vs performance bridge [MVP, same renderer] | Bars named "shift in where volume goes" and "performance within each lane" |
| Carrier, lane, or the pairing? | Heatmap [MVP] | ≤8 × 8, number in every cell, one hue, cells under 30 rows blank; a stripe = one carrier everywhere, one hot cell = one pairing |
| Who changed between two periods? | Dumbbell [LATER] | Until then, ranked bars of the change |
| Typical shipment or a long tail? | Percentile bars [LATER] | Bar = middle half, tick = typical shipment, whiskers = 9 in 10, captioned so; averages hide lead-time tails |

### 2.7 PPTX

"(checked)" = run in memory against python-pptx 1.0.2 in `~/Documents/GitHub/crossdock/.venv`. The vendored ECharts (`~/Documents/GitHub/crossdock/app/static/vendor/echarts.min.js`) is 5.6.0.

- Slide size: `Presentation()` opens at 10 × 7.5; set 12192000 × 6858000 EMU, since `Inches(13.333)` gives 12191695 (checked). Use layout 6, "Blank", which yields no shapes (checked), and no placeholders: they keep 4:3 positions and theme fonts.
- Text boxes start with 0.1/0.05 in insets, wrap off and grow-to-fit on (checked). Set wrap on, auto-size none, insets 0, anchor top, and font name, size, color on every run. Skip `fit_text` (it needs the font file, absent in the container) and shrink-on-overflow (applied only when PowerPoint re-edits). Fit by budget: characters per line ≈ width × 72 ÷ (0.5 × pt; 0.55 bold), less 10%.
- Bullets: `marL`, `indent` and `a:buChar` in the paragraph XML; order stays valid when spacing is set afterwards (checked).
- Pictures: give `add_picture` only `width`; height follows the image (checked).
- Tables are native, so editable. The default style is banded and cells have no border setting (checked): turn banding off, fill and color every cell, draw one hairline under the header as a line shape. Cell budgets stop rows growing.
- Notes (`slide.notes_slide.notes_text_frame`): SAY (two sentences); NUMBERS (unrounded value, definition, rows, dates, filters); ASSUMPTIONS; IF ASKED (question → one-line answer → backup page).
- The default file's "last modified by" is "Steve Canny" (checked); set author, title and last-modified-by.
- Save to a temp name, reopen to verify, rename `{case}_{yyyymmdd_hhmm}.pptx`.
- Not checked: appearance in PowerPoint and Keynote. Keep one worst-case fixture deck (longest strings, full tables, every layout) and open it in both once.

### 2.8 Present mode

- Stage 1280 × 720 px (inches × 96), scaled by min(window w ÷ 1280, window h ÷ 720), centered on black.
- Keys: → ↓ Space PageDown Enter next; ← ↑ PageUp back (clickers send PageUp/PageDown); Home, End; digits + Enter jump; `G` grid; `Q` palette; `Backspace` return; `D` chart ↔ table; `E` Explore; `B` or `.` black; `F` full screen; `Esc` leaves full screen first, present mode second.
- Presenter window, opened by a click and synced over `BroadcastChannel`: current and next slide, notes, 15:00 countdown from the first advance, pace against each slide's budget ("+0:40"), amber at 2:00 left. Share only the slide window; it never shows time.
- PDF = browser print of the same stage (`@page` 13.333in × 7.5in). Third fallback; test it once in your browser.

### 2.9 Q&A pack (auto appendix; each page titled with its question)

**A1 Is it just noise?** Four checks on the driver finding:
1. Size against normal wobble: change ÷ how much the metric moved period to period beforehand (standard deviation, shown only as "normal wobble"). ≥3× "well outside normal", 2–3× "outside", under 2× "inside".
2. Consistency: "{k} of {n} weeks since are worse than the typical week before", with the coin-flip chance Σ C(n,i) ÷ 2ⁿ for i ≥ k, said as "about 1 in 100" (9 of 10).
3. Enough rows: under 30 "too few", 30–99 "thin". For rates, luck margin = ±1.96 × √(p(1−p)/n), said as "luck alone moves this about ±1 point; the gap is 7". Caption: shipments in one week share weather and trucks, so this margin is optimistic; check 2 is stronger.
4. Not one bad week: gap recomputed without the worst period; passes if 70% remains.

Verdict: "Looks real" (all four), "Probably real, thin data" (two or three), "Could be noise: say so" (fewer).

**A2 What did I assume?** Drafted whenever a judgment step is applied (cancelled rows excluded, cartons × 10, blanks treated as in transit, unmatched keys dropped) and for each "size it" input; numeric ones show the size at −20% and +20%.
**A3 What was wrong with the data, and what did I do?** Found, rows affected, treatment, effect on the headline number.
**A4 What else did I check?** Every dimension Explore scored, its largest gap, why it is not the story ("Region: largest gap 0.8 points, inside normal wobble").
**A5 How is each number defined?** Top and bottom of each rate, filters, dates, join match rates ("97% of shipments matched an invoice").
**A6 With more time.** Open questions from Notes, checks left as is, thin segments, the widest-range assumption, data to request.

## 3. Pitfalls and mitigations

1. **Headline says 87%, bar label says 86.6%.** One formatter; the readout check compares chips with labels.
2. **A unit trap found at minute 70 flips the story.** Live chips and the "story changed" flag.
3. **A three-shipment segment tops the ranking, or a partial last week looks like a collapse.** The 30-row floor; partial periods dashed and excluded.
4. **Text fits in the browser and spills in PowerPoint.** Budgets with 10% slack, fixed boxes, Arial both sides, the fixture deck.
5. **"Because Carrier X" gets challenged.** Default wording is "explains"; a risk line is added when the shift in volume is a quarter or more of the change.
6. **Four months scaled to a year.** Logged assumption and footnote "assumes no seasonal swing".
7. **Docker dies, or the popup is blocked, mid-readout.** Frozen in-tab deck, PPTX safety copy, single-window fallback.

## 4. Cut list

- Native PowerPoint charts: a second renderer that cannot do waterfall, highlight or notes faithfully. PNG plus the table in notes.
- Drag-and-drop slide editing, themes, masters, animations, per-slide colors: fixed layouts are the speed.
- LibreOffice in the container for PDF: hundreds of MB for a third fallback.
- Cumulative Pareto line, pies, stacked areas, lane maps, gauges.
- p-values and test names: the four checks say it in plain words.
- Rich text in bullets: plain text plus chips.
- Generated narrative paragraphs: templates are predictable and editable.