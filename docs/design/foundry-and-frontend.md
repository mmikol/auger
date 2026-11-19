## 1. Top ideas, ranked

1. **[MVP] Steps live inside table nodes; the canvas shows only shape changes.** Pipeline Builder (PB) draws a node per transform; here a whole case is 6–15 nodes. Selecting a node shows an action bar: Clean · Join · Append · Summarize · Pivot · Explore.
2. **[MVP] Join sheet with a live match report on all rows:** matched/unmatched per side, repeating keys, result row count before applying, double-counting warning, near-miss rescue.
3. **[MVP] Every read keyed by node version; a broken node keeps its last good data.** No stale result can land; never an empty grid mid-interview.
4. **[MVP] Preview up to here, effect counts, on/off switch per step.** Switching off "Removed cancelled orders" and watching the answer move is the live reply to "What did you assume?".
5. **[MVP] One Keep/Remove gesture everywhere** (Contour): header mini chart, Column tab, cell right-click and Explore bars create a temporary view filter; one button records it as a step.
6. **[MVP] Suggested joins as dashed "ghost edges"** between tables sharing a key ("Order ID, 98% overlap"); a click opens the join sheet prefilled.
7. **[MVP] "Change all like this?"** after a hand edit: "417 other rows say 'RENO'. Change them too?" becomes one replace step.
8. **[MVP] Contour's path as breadcrumb chips with row counts; browser Back drills up.**
9. **[MVP] Ctrl/Cmd+K palette = PB's transform search,** fed by one server step catalog that also renders every step form.
10. **[MVP] Rows | Columns toggle** (PB's schema view): rename, convert, hide columns in bulk.
11. **[LATER]** Cross-tab card (Contour grid board), drag-reorder steps, time-zone picker, multi-cell paste.

## 2. Detailed spec

### 2.1 Borrow map

| Foundry pattern | Crossdock version |
|---|---|
| PB: select node → Join; first pick Left, second Right | Same; "pick the other table" mode: candidates pulse, tables built from this one are disabled ("would loop into itself"), Esc cancels |
| PB: transform boards, search, Apply | Steps as one-line sentences; the form shows "Will change 418 of 12,430 rows" + 5 before → after examples; Enter applies |
| PB: preview "up until the selected node" (500 rows, row count on request) | Exact data up to the selected node or step; counts always visible |
| PB: outputs, expectations, Errors tab | Star = "table Explore opens"; checks warn, never block; errors on the card as a sentence + Fix button |
| PB: color groups, legend | Fixed legend of 5 types (File, Join, Append, Summary, SQL), icon + color |
| Contour: boards in series, histogram Keep/Remove, Ctrl/Cmd multi-select, time range | Path chips: click = keep, Alt-click = remove, Ctrl/Cmd-click adds to the chip, drag on trend = date chip |
| Contour: table board, "Switch to pivoted data", expression board | "See the rows"; "Save as table" (creates a Summarize node); "Add calculated column" (a formula step on the node) |

**Not copied:** sampled previews; a node per transform; branches, proposals, deploy, schedules, checkpoints, parameters; custom color groups, folders, subgraphs; expectations that fail builds; nested expression boards and mandatory casts (one-line formulas; forgiving conversion that reports "37 values couldn't be read as numbers"); Contour's long vertical page, dashboards, macros; a full-screen join dialog that hides the data.

### 2.2 Canvas (edges in SVG, nodes in HTML)

- **Two layers, one transform** `translate(tx,ty) scale(k)`: `<svg>` edges under absolutely positioned HTML cards (ellipsis, inline rename, real focus; `foreignObject` misrenders under transforms in Safari).
- **Card** 184×56: icon, name, "12,430 rows · 14 columns", badges. States: ready; refreshing (old data stays); broken (red sentence + Fix); waiting ("Waiting on Orders").
- **Layout** (pure, ~70 lines): rank = 0 for files, else 1 + max(input rank); order within rank by 4 barycenter sweeps; x = 40 + rank·264, y = 40 + index·80. Saved positions win; a new node lands at max(input x) + 264, mean(input y), pushed down 80 until free. "Tidy" re-runs all. Positions sit outside recipe undo.
- **Edges:** `M x1,y1 C x1+d,y1 x2−d,y2 x2,y2`, d = max(40, |x2−x1|/2); join inputs dock at 1/3 (start table) and 2/3 height; a transparent 12px twin path takes clicks ("Order ID = Order ID · 96% of Orders matched"). Selecting a node tints its ancestors.
- **Pan/zoom:** wheel pans; Ctrl/Cmd+wheel (pinch) zooms about the cursor: k′ = clamp(k·e^(−0.01·deltaY), 0.3, 2), tx′ = mx − (mx − tx)·k′/k; `{passive:false}`.
- **Drag:** `setPointerCapture`; 4px click/drag threshold; write `style.transform` and edge `d` directly while dragging; commit on release; save debounced 500ms.
- **Keyboard:** roving tabindex; arrows go to the nearest node that way; Enter focuses the grid; J/A/S/E = Join, Append, Summarize, Explore; F2 renames; Delete confirms only if something depends on it. Each card's `aria-label` reads name, type, rows, warnings and what it feeds.
- **1280×720 rule** (screen share): canvas is a 240px strip collapsing to a 36px lineage breadcrumb ("Orders ▸ Orders + Shipments ▸ By lane"); right panel 320px (Checks | Steps | Column).

### 2.3 Join sheet (the grid below shows the live result)

Sentence: "Start from [Orders], add columns from [Shipments], where [Order ID] = [Order ID]". Four cards: "Keep every Orders row" (default) · "Only rows found in both" · "Everything from both" · "Orders rows with no match" (orphan finder). A Swap button replaces "right join". Added columns: checklist; clashing names become "Status (Shipments)".

Match report on all rows, debounced 250ms, from per-key counts L_k, R_k:
- "Orders: 100,000 rows · 96,400 matched (96.4%) · 3,600 did not [See them]"; same for Shipments; "312 rows have a blank Order ID".
- "Order ID is unique in Orders; in Shipments it repeats (up to 4 rows per ID)."
- Result rows: both = Σ L_k·R_k; every-Orders-row = that + unmatched Orders rows; everything = that + unmatched Shipments rows.
- If rows grow, red: "Result has 121,900 rows; Orders has 100,000. Orders amounts such as Revenue would be counted more than once. [Summarize Shipments to one row per Order ID first]".
- Near-miss: recount with keys lowercased, trimmed, spaces collapsed, leading zeros stripped; if it rescues ≥ 1% of unmatched rows: "2,114 more rows would match if capitals and extra spaces were ignored. [Match that way]".
- Key suggestion (also draws ghost edges after each upload): text or whole-number columns with ≥ 20 different values, ≥ 90% unique on one side; score = 0.5·name similarity + 0.5·share of the smaller side's values found in the other; prefill at ≥ 0.6.

Append sheet: one row per output column, one dropdown per input, matched on normalized names; gaps read "blank for rows from X"; always adds "Source table".

### 2.4 Steps (PB's transform path)

- Row: "3 · Replaced 'RENO', 'Reno, NV ' with 'Reno NV' in City" plus an effect chip ("418 cells", "−312 rows", "+1 column"), recounted at each refresh.
- Click = preview up to here. Banner: "Showing the data after step 3 of 7 · [Back to latest] · [Show rows this step removed]"; changed columns tinted. Each step compiles to one CTE, so this is a `SELECT` from CTE k; only the last is materialized.
- Switch = on/off, kept in the recipe. Consecutive hand edits merge into one step, "Edited 14 cells by hand".

### 2.5 Grid (AG Grid Community, infinite model)

1. `colId = field =` stable column id (`c7`), `headerName` = display name; never raw header text (dots, duplicates, renames). `maintainColumnOrder:true`; set `columnDefs` before refreshing rows. Width = clamp(8·max(name length, 95th-percentile value length) + 32, 80, 320) from the profile.
2. `getRowId` → `_rid`, unique in every node (join = left id + right id), or rows silently overwrite each other.
3. Unloaded rows have `data === undefined`: guard every getter, formatter, class rule.
4. `successCallback(rows, total)` with the true total; `cacheBlockSize:200`, `maxBlocksInCache:20`, `blockLoadDebounceMillis:80`.
5. After a step or undo: `refreshInfiniteCache()` (old rows stay until new ones land). New node, sort or view filter: new datasource object. Never `purgeInfiniteCache()`.
6. Editing: `readOnlyEdit:true` + `onCellEditRequest` → `node.updateData(...)` at once, POST, restore on failure (`setDataValue` only re-fires the request here). No refresh after a cell edit, so a sorted row stays put (a "Re-apply sort" chip appears). Editors are plain text; the server reads "1,234", "$5.00", "3/4/26" or answers "Couldn't read 'abc' as a number".
7. Display: numbers right-aligned, cached `Intl.NumberFormat`; ID-like numbers without thousands separators; dates sliced from ISO text, never `new Date('2026-03-01')` (Feb 28 in US time zones); blanks show a faint "blank"; leading/trailing spaces drawn as "·"; hand-edited cells get a corner mark.
8. Header (PB's View stats, always on): `headerComponentParams.innerHeaderComponent` keeps the grid's sort and keyboard handling; it draws type glyph, name, 2px "filled" bar, 64×14 inline-SVG mini chart (12 bins; top 5 + rest for text) from one `/profile` call per node version.
9. View filter chip: "Showing 312 of 12,430 · [Keep only these as a step] · [Remove these as a step] · [Clear]".
10. Columns view, per column: rename, convert type, filled %, different values, examples, hide.
11. Theme: `themeQuartz.withParams(...)`; dark via `data-ag-theme-mode` on `<body>`.

| Community lacks | Workaround |
|---|---|
| Pick-values filter | Column tab value list |
| Range select, fill, paste | "Change all like this"; "Set values where…" step |
| Right-click menu | Own popover on `onCellContextMenu`: Show only · Exclude · Change all · Copy |
| Status bar | Own footer: rows, Sum · Average · Min · Max of the selected column |
| Grouping, pivot, full export | Summarize/Pivot nodes; server-streamed CSV |

### 2.6 Explore path (Contour)

- Path bar: `Orders 100,000` ▸ `Region is West 31,204 (31%)` ▸ `Carrier is XPO or FedEx 4,870`. Click a chip to step back (later chips dim, not lost); × removes any chip (filters are AND, order-free); "is / is not" toggle.
- Each drill calls `history.pushState` with the state in the URL hash; a saved Finding = that state plus one sentence.
- Dimension cards are HTML, not ECharts: each segment a `<button>` row with a CSS-width bar. One request and one scan for all cards (`GROUP BY GROUPING SETS`).

### 2.7 Frontend architecture (no build)

```
index.html   import map: preact, preact/hooks, htm → /vendor (one Preact copy); AG Grid, ECharts as script globals
js/main.js   boot, hash routes, global keys
js/core/     html store api query format keys
js/data/     DataView Canvas layout NodeCard ActionBar GridPane datasource headerMini ColumnsView StepsPanel StepForm JoinSheet AppendSheet ChecksPanel ColumnTab
js/explore/  ExploreView PathBar DimCard Trend Compare SizeIt
js/charts/   specToOption EChart exportPng
js/deck/  js/shared/
```

**Store (~40 lines):** `createStore` → `get`, `set(patch|fn)`, `subscribe`; `useStore(selector)` re-renders when the selected value changes by `Object.is`, so selectors return stored references, never new objects. Slices: `ws` (server snapshot: rev, nodes with version, status, columns, steps, checks), `layout`, `ui`, `explore`, `pins`, `deck`, `notes`. Actions are plain functions: optimistic `set` → mutate → reconcile. Optimistic: selection, chips, cell edits, step switches, renames, a new node's card (appears at once as "refreshing"). Query results stay out of the store: `useQuery(key, fetcher)` gives abort, stale guard, keep-previous-data and a 100-entry LRU whose keys include the node version.

**API:**
- One mutation endpoint: `POST /ops {base_rev, op}` → `{rev, nodes:[changed summaries], log}`; undo/redo return the same shape; one FIFO queue; a `base_rev` mismatch (second tab) reloads the snapshot. It returns once the recipe validates (`DESCRIBE` on the compiled SQL yields the new columns without running it); the client polls `/status` every 300ms only while something is refreshing.
- Reads carry `v` and echo it; a response is applied only if `v` is current and its sequence number is the lane's latest.
- Lanes (`grid`, `profile`, `preview`, `join`, `explore`): one `AbortController` each, sent as `X-Lane`; the server keeps one DuckDB cursor per lane and calls `interrupt()` when a newer request arrives. Without that, aborting is cosmetic.
- Errors: `{error:{code,message,fix?,detail}}`; `message` is display-ready, shown beside the control; typed input is never lost; SQL sits behind "Details".
- JSON: NaN/Infinity → null; integers above 2^53 and decimals as strings; dates as ISO text.

**Timing:** feedback under 100ms for every click; progress bar after 150ms; "Still working… [Cancel]" after 2s; previous result stays at 60% opacity; typing debounced 250ms.

### 2.8 ECharts

- One `EChart` wrapper: init once, `setOption(opt,{notMerge:true})` (merging leaves ghost series), `ResizeObserver` → `resize()`, `dispose()` on unmount; parents need `min-width:0`; mount only when visible (hidden containers init at 0×0).
- Theme: v5 cannot re-theme a live chart (`setTheme` is v6); build colors from CSS tokens in `specToOption(spec, tokens)` and call `setOption` again.
- Drill: `init(el, null, {useCoarsePointer:true})` widens the click area of thin bars; each data item carries its raw key, never drill by label text ("(blank)" means empty, "Other" opens the rest); `off('click')` before re-binding.
- Slide image: a separate offscreen instance at the placeholder's size (e.g. 1180×520), light tokens, `animation:false`, after `document.fonts.ready`: `getDataURL({type:'png', pixelRatio:2, backgroundColor:'#fff'})`, then dispose. Never export the on-screen chart (dark, mid-animation, panel-sized).

### 2.9 Keyboard and accessibility

Ctrl/Cmd+K palette; Ctrl/Cmd+Z and Ctrl/Cmd+Shift+Z for recipe undo/redo (native undo inside inputs); Alt+1–4 views; Esc closes the top layer. Native `<dialog>.showModal()` for sheets and the `popover` attribute for menus (focus trap and Esc for free). `:focus-visible` 2px ring; targets ≥ 24px; text contrast ≥ 4.5:1 in both themes; type and status never by color alone. One `aria-live="polite"` status line doubles as visible confirmation: "Added step: removed extra spaces in City. 418 cells changed."

## 3. Pitfalls and mitigations

1. **A join inflates totals unnoticed.** Result row count and red double-count line before Apply; a "rows grew" badge stays on the card.
2. **An upstream change breaks downstream mid-interview.** Steps reference column ids, not names; broken nodes serve last good data under "Showing older data" with a one-click repair ("Use 'Ship Date' instead").
3. **Hand edits detach** when a title row is removed upstream. Row id = original file row number, fixed at import; a check reports "3 hand edits no longer apply".
4. **Two Preact copies** (htm's standalone bundle plus separate hooks) crash hooks. One import map, one copy.
5. **Stale JS after rebuilding the image.** Serve `/js` with `Cache-Control: no-cache`, `/vendor` immutable.
6. **Reload at minute 70.** Ops are saved server-side as made; view state lives in the URL hash; reload restores the same screen.
7. **`readOnlyEdit` is documented only for the client-side row model.** Test it under the infinite model on day one; fallback: normal editing plus `onCellValueChanged`, reverting on failure.

## 4. Cut list

- Free-form edge drawing and port re-wiring: actions create edges; inputs change in the join sheet.
- Minimap, edge animation, node grouping: 15 nodes need none.
- AG Grid's built-in filter popups: a second filter system; view-filter chips cover it.
- Range selection, fill handle, multi-cell paste: Enterprise territory; bulk changes belong in steps.
- ECharts in headers and dimension cards: dozens of instances for bars CSS draws faster.
- Graph libraries (dagre, elk, React Flow), state libraries, signals, a router: the 70-line layout and 40-line store suffice.
- SSE/WebSocket: polling while busy is simpler, with no reconnect logic.
- Syntax-highlighted SQL editor: a monospace textarea plus the error sentence.

Checked against public docs (2026-11-16): PB join, transform and preview pages; Contour board descriptions; AG Grid 36 (infinite model, read-only edit, header components, theming); ECharts API (`useCoarsePointer` 5.4+, `setTheme` 6.0+). From memory, unchecked: DuckDB per-cursor `interrupt()`, the Safari `foreignObject` issue.