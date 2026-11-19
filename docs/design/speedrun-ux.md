## 1. Top ideas, ranked

1. **[MVP] From drop to ready-to-explore in under 10 seconds, zero dialogs.** The whole window is the drop target (many files at once; pasted cells also become a table). Each sheet lands with header row found, harmless clean-ups applied (ones that cannot change a row count or a total), a "one row = …" sentence and dashed "suggested match-up" (join) lines. Explore is already filled in.
2. **[MVP] `P` then `Enter` puts a finding on a slide**, with a written headline (number included), scope subtitle and source line.
3. **[MVP] Several measures on one time axis, with "Running total" and "Gap" switches.** In your practice files total ordered equals total shipped (573,394), so the overall rate is 100% and says nothing. The story is in time: day 1 shipped 52,944 of 100,989 ordered, the running gap peaks at 95,979 units on Mar 23, and Memphis used 14% of its capacity. The baseline measures, as listed, cannot draw that.
4. **[MVP] Totals guard on every match-up**: found in both / only left / only right, rows before and after, and the total of every number column from both sides before and after. One click: "Add up first, then match".
5. **[MVP] Pins stay live; changed numbers are flagged**: "says 61%, now 58% [Update the sentence]".
6. **[MVP] Drill that never waits**; `R` shows the rows behind any number.
7. **[MVP] Nothing can be lost.** Every action is on disk before the screen confirms it; refresh or restart returns to the same screen; no "are you sure?", because everything can be undone.
8. **[MVP] Issue list worked by keyboard; each fix that changes a total writes its own assumption line** with what it moved ("Removed 212 cancelled rows, −3.1% of units"). Plus named assumed numbers (`cost per late unit = $12`) usable in formulas and listed on the assumptions slide.
9. **[MVP] Deck presentable from minute 0**: current `.pptx` saved to the case folder after every change; `E` in present mode opens the live Explore screen behind a chart.
10. **[MVP] Command palette** (`⌘K` / `Ctrl+K`) that understands plain words and jargon and finds columns, values and slides.
11. **[MVP] Coach line + phase clock**: one status line names the next best step. Never a popup.
12. **[MVP] Night-before self-check page and bundled practice case.** **[LATER]** rates across two tables with no match-up step.

## 2. Detailed spec

### 2.1 The 90 minutes (60 / 120 presets scale in proportion)

| Clock | Phase | You | App | Done when |
|---|---|---|---|---|
| 0–5 | Read | Type the ask in one sentence, 2–3 guesses | Notes drawer open; ask stays in the top bar | Ask written |
| 5–15 | Load & check | Drop everything; walk the issue list | "One row =" sentences, suggested match-ups, issues sorted by effect | Every red issue decided |
| 15–25 | Shape | Accept match-ups; set 1–2 measures | Totals guard; stars the analysis table | Totals agree with the files |
| 25–55 | Explore | Drill, compare, size; `P` what matters | "What stands out"; pins routed to slides | 3+ pins; answer sentence by 50:00 |
| 55–75 | Build | Rewrite five headlines; fill plan and risks | Slides pre-filled; appendix builds itself | Five headlines |
| 75–85 | Check | Clear the ready check; rehearse once | Flags changed numbers, open issues, empty titles | No flags |
| 85–90 | Buffer | Open present mode | File already saved | |

The clock starts at the first drop (click to shift or pause) and runs from a server-stored start time, so refresh cannot reset it. Nudges appear only in the coach line, one per phase: 15:00 "2 data issues still undecided: decide or leave them"; 40:00 "Nothing pinned yet. Press P on the most interesting thing so far"; 55:00 "Time to build. Write the answer sentence first (press 3)"; 75:00 "Stop adding. Clear the ready check."

### 2.2 State after the drop

- Under 0.3 s: tables appear on the graph marked "reading", first 1,000 rows in the grid. A slow or broken file never holds up the rest.
- Under 2 s for typical files: header row found; bottom "Total" rows flagged, not removed; harmless clean-ups (trim spaces, read "1,234" and "$5.00" as numbers, drop empty rows) applied as one undoable group. Everything else waits for a decision.
- Each table shows row count, issue badge and "One row = one region + sku + order_date · no repeats".
- Dashed match-up lines show the columns and share found, and pair same-meaning columns with different names (`order_date` ↔ `ship_date`).
- Largest table selected and starred as the analysis table (the one Explore reads); Issues tab open, sorted by share of totals affected; keyboard focus on the first issue.
- Explore pre-set: measure chips for row count and each number column's sum; time = the date column with the most distinct values; grain = day (≤60 days), week (≤18 months), else month.

### 2.3 Layout: three views, pinned charts as a tray

```
┌──────────────────────────────────────────────────────────────────────────┐
│ Ask: Why did launch orders ship late?   [1 Data] [2 Explore] [3 Deck]    │
│ ▓▓▓▓▓▓▓▓░░░░░░░░░ Explore · 12:40 left in this phase · 47:40 left overall│
│ Looking at: orders+shipments · DC = Reno NV [x] · 126 of 315 rows        │
├────────────┬───────────────────────────────────────────────┬─────────────┤
│ MEASURE    │ Units shipped 240,995     ▁▇▇▆▅▃▂▁ by day     │ PINNED (3)  │
│ ● Shipped  │ [+ Measure M] [Running total] [Gap]           │ ▫ ▫ ▫       │
│ ○ Ordered  │ [Compare C] [Size it S] [Pin P]               │             │
│            │ All › DC = Reno NV ›                          │             │
│ WHAT       ├───────────────┬───────────────┬───────────────┤             │
│ STANDS OUT │ Region ★      │ SKU           │ Weekday       │             │
│ 1. …  [P]  │ US West ███   │ SKU-128 ███   │ Fri ███       │             │
│            ├───────────────┴───────────────┴───────────────┤             │
│            │ ▸ Rows behind this number (126)            R  │             │
├────────────┴───────────────────────────────────────────────┴─────────────┤
│ Next: pin this (P) · Saved 10:42:07 · Cmd+Z undoes "Converted cartons"   │
└──────────────────────────────────────────────────────────────────────────┘
```

```
┌ TABLES (G folds this band) ────────────────┬ Issues 2 · Steps · Columns ─┐
│ [orders 315]────┬─▶[orders+shipments ★]    │ ▶ dc_capacity · uom         │
│ [shipments 315]─┘                          │ Columbus OH is in "cartons  │
│ [lanes 15] - - dc + region · 100% found    │ (10 units)", the rest in    │
│ [dc_capacity 63 !1]                        │ units. Converting adds      │
├────────────────────────────────────────────┤ 22,500 units/day (+56%).    │
│ dc_capacity · One row = one dc + date      │ [Convert to units  Enter]   │
│ grid: type to edit; a corner mark shows a  │ [Leave as is  Shift+Enter]  │
│ changed cell, hover shows old and new      │ [Show rows  R]              │
│                                            │ Done: 4 harmless clean-ups  │
└────────────────────────────────────────────┴─────────────────────────────┘
```

Deck: slide list left (Main "aim for 5" / Appendix), 16:9 editor centre, tray right, ready check on top. A slide = headline (counter turns amber past 110 characters), one chart or table or three bullets, a "so what" line, source footer; three fixed layouts. Plan and Risks are fixed forms (Action | Owner | By when | Expected effect). Ready check lists empty headlines, changed headline numbers, charts built on a table with an undecided issue, more than 5 main slides, and no assumptions listed.

### 2.4 How drill feels

- Click a bar (whole row is the target) to narrow to it. Cards recompute in place, bars animate 150 ms, the clicked card folds into a breadcrumb chip. The number, breadcrumb and Pin button never move.
- `Backspace`, the browser's Back button and clicking a crumb all go up (drill steps go into browser history, so Back never leaves the app).
- `X` = everything except this. `C` = this versus the rest (twin bars on every card, ranked drivers of the gap). `I` = how the number was worked out ("units shipped added up, Reno NV, Mar 20–Apr 9, 126 rows").
- Cards are ordered by how strongly the column separates good from bad (★ first); bars by impact (gap × volume). A rate bar has a tick at the overall value and reads "48% · 9.6k of 20.1k".
- Up to three same-unit measures share the time chart; "Running total" and "Gap" are switches on it. Different units get stacked small charts, never a second axis.
- Speed rules: one request returns the number, trend and every card (one scan, `GROUPING SETS`); results cached by (table version, measure, filter path); hovering a bar for 120 ms fetches its drill ahead. Under 120 ms: swap silently. Up to 1 s: old content stays at 60% opacity with a 2 px progress line on that panel only. Longer: the panel says "Still working… [Cancel]" and everything else stays usable. Newest click wins; older queries are interrupted. Budget: 100 ms at 100k rows, 700 ms at 2M.

### 2.5 Finding to slide in under 10 seconds

1. `P` on the headline number, a card, a compare, a size-it result, an insight sentence or the rows grid.
2. A strip opens under the breadcrumb; Explore stays live:
   `"Memphis TN used 14% of its capacity; the other two used 57%." → [1 Answer] [2 Driver ✓] [3 Size] [4 Plan] [5 Risks] [A Appendix] [T Tray only] ⏎`
   Default slide: compare → Driver, size-it → Size, first pin → Answer, otherwise Driver.
3. `Enter`. If that slide's chart slot is taken, a new slide is added after it: never overwrites, never asks.
4. The pin stores chart settings, measure, filter path, the numbers in the sentence, and a PNG drawn at that moment (redrawn when its data changes), so export is file assembly only.

Headline templates (always a claim with a number): group "{group} {measure} is {value}, {gap} {below|above} the rest ({rest})." · gap over time "{A} ran ahead of {B} by up to {peak} {unit} on {date}." · size "If {group} matched the rest: {delta} more {unit} (about {$})." Title = headline; subtitle = scope; footer = source files and the measure in words.

Present mode (`F`): `A` appendix list, `B` back to the last main slide, `E` opens the Explore state behind the chart ("Opened from slide 2 · B to go back"). Exploring there never alters the pin.

### 2.6 Keys and palette

Single keys work only outside text boxes and cells (`Esc` leaves a cell). Every key is printed on its button. Keys the browser owns (⌘T/W/N/R/L) are never used. `⌘S` answers "Already saved 10:42:07".

| Everywhere | Explore | Data | Deck |
|---|---|---|---|
| `1 2 3` views | arrows move, `Enter` drill | `Enter` apply fix | `F` present |
| `⌘K` palette | `Backspace` up, `0` all | `Shift+Enter` leave as is | `L` layout |
| `⌘Z` / `⇧⌘Z` undo, redo | `C` compare, `S` size it | `Space` peek at a table | `A` to appendix |
| `P` pin, `R` rows, `I` how worked out | `X` exclude, `M` measure | `G` fold graph | `E` Explore behind chart |
| `N` quick note, `/` search panel, `Esc`, `?` | `K` keep number in Notes | `⌘.` fixes for the selection | `B` back |

Undo follows the view: in Deck it undoes deck edits, elsewhere data actions; the coach line always names what `⌘Z` will undo. Going back to older data never touches slide text or notes.

Palette: at most 8 rows, grouped Do · Go to · Find value · Recent; an empty query lists actions for the current selection; each row shows its key. Synonyms: join/merge/vlookup → "Match up two tables"; union/append → "Stack tables"; pivot/group by → "Summarize by…"; unpivot/melt → "Turn columns into rows". Typing a value ("reno") finds it in the data; `Enter` drills Explore to it. "Back in time" lists saved points by clock time and plain label; restoring one is itself undoable.

### 2.7 When something goes wrong

Pattern: what happened · what is safe · what next (one or two buttons), inline where it happened, technical detail folded under "Details".

- Match-up (real practice-file numbers): "Matching shipments to dc_capacity on dc + date keeps 315 rows, but repeats each capacity number up to 6 times (once per region and SKU). Added up, capacity would read 6,678,000 instead of 1,323,000. [Add shipments up to one row per dc + date first] [Match anyway]"
- Broken step: "Showing the last working version (10:42). The newest change didn't work: 'units' has text in 3 rows. [Show rows] [Undo the change]". A table never goes blank.
- Lost connection: "Lost contact with the app. Everything up to 10:42:07 is saved. Trying again… If this lasts over 10 seconds, run `docker start crossdock`." Screens stay readable; editing pauses.

### 2.8 Never

- **Lose work.** Append-only action log, synced to disk before the screen confirms; the DuckDB file is a cache rebuilt from originals + log. Typed text saves 300 ms after the last keystroke. Removed tables go to a "Removed" tray.
- **Block or spin.** No modal dialogs, no full-screen loading state. `Esc` closes the top popover and keeps anything typed.

### 2.9 Empty states and first run

- Launch: case list, "Drop your spreadsheets anywhere to start a case. Nothing leaves this computer." and "Open the practice case". New cases are named by date and time.
- Tray: "Nothing pinned yet. Press P on anything worth showing." Deck: ghost prompts ("Answer: one sentence that answers the ask, with a number") that do not export. Explore is never empty (2.2).
- No tour: the coach line is the only guidance; `?` lists the keys.
- Self-check page ("Ready for the interview?"): folder writable, practice case loads, 1M-row query time, PowerPoint export works.

## 3. Pitfalls and mitigations

1. **Cleaning eats 40 minutes.** Issues sorted by effect with the size shown ("affects 0.3% of units"); leaving one is a single key; nudge at 15:00.
2. **Answering a different question than the one asked.** The ask stays in the top bar; the Answer slide's ghost prompt quotes it.
3. **A forgotten filter puts a wrong number on a slide.** "Looking at" bar on every view; scope printed on every chart.
4. **A match-up inflates totals without changing the row count** (capacity example above). The guard checks number columns from both sides; totals captured at load are re-checked after every shape step and shown on the edge ("totals kept" / "capacity ×5").
5. **Refresh, sleep, crash, second tab.** Log, exact-screen restore, server-side clock; a second tab opens read-only with "[Use this tab instead]".
6. **Export fails at minute 88.** Charts are drawn at pin time, the latest `.pptx` is always on disk, browser present mode is the fallback.
7. **Docker on a Mac.** Bind-mounted folders are noticeably slower than the container's own disk for database writes: keep originals, log and exports there, put the DuckDB cache on a named volume. A start script waits until the app answers, then opens the browser.

## 4. Cut list

- **Separate Charts view.** A pinned tray in Explore and Deck plus a small editor popover: one less context switch.
- **Hand-wired graph** (dragging connectors, minimap, zoom). Automatic left-to-right layout; actions create tables.
- **Free-form slides, deep chart editor.** Three fixed layouts; charts get title, sort, top-N, highlight one.
- **Pivot step.** Explore already does it. Keep "turn columns into rows".
- **SQL editor polish.** A bare text box is enough.
- **Server-side PDF.** Print present mode from the browser.
- **Tour, settings pages, theme picker.** Practice case and coach line; theme follows the system.
- **Confirm dialogs, stacked toasts.** Undo and the coach line replace them.
- **Typed-question / AI box.** Unverifiable under pressure.

Practice-file numbers computed read-only from the four CSVs in `~/Documents/GitHub/apple-supply-chain-case/data/`, counting Columbus OH cartons as 10 units.