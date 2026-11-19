# Auger: the design as built

Auger was called Crossdock until 2026-11-18 (SPEC 43: what the rename changed, and the old names that are still
read: `CROSSDOCK_*` settings, the `X-Crossdock` header, `crossdock.*` keys in the browser, the launcher `./crossdock`,
the container `crossdock`, which `./auger up` replaces). In the code a table is
still a `node` of a `case` (an EDA on screen), and the Flow graph's nodes are still `board`s of a `path`.

For whoever maintains this next. It is a map, not the contract: `docs/SPEC.md` stays the
detailed contract (later sections win: 23 to 25 the frame, Flow, Map and nodes; 27 to 42 the clean-up
wave, 42 says which covers what; 43 to 51 wave 16: the rename, the settings file, the Metric view, generated
code, Branch, other scripts, code pages, Monaco, memory; 21 code; 22 every operation; 16 reads at a step), `docs/SETTINGS.md`
every `AUGER_*` setting, `docs/API_ADDITIONS.md` lists the routes added after it,
`docs/METHODS.md` explains the calculations of the retired Explore modules (kept in `app/`, no longer
used by the page, see section 4) and of the operations, and `docs/design/` holds the five design reviews
the spec came from. When this file and the spec
disagree, check the code and fix whichever is wrong.

## 1. Shape

```
browser: Preact + htm, AG Grid, ECharts, Monaco (all vendored, no build step)
   |  HTTP / JSON on 127.0.0.1:8321, header X-Auger: 1
FastAPI, one process (uvicorn), in one container, as an ordinary user
   |
/data/cases/<case id>/          (the folder ./data on the Mac, mounted into the container)
   case.json      name, created, updated
   recipe.json    THE RECIPE: tables and their steps (small, undoable)
   history.json   undo / redo snapshots of the recipe
   files.json     the list of uploaded files
   files/         the uploads, never modified
   docs/*.json    notes, charts, deck, ui (autosaved, not undoable)
   db.duckdb      a cache: raw sheets and built tables (can be deleted and rebuilt)
/data/trash/<case id>/          a deleted EDA, whole, until Restore or AUGER_TRASH_DAYS (app/trash.py)
```

One user, one machine, no accounts, no network. The single idea everything else follows from:
**the uploaded files never change, and everything the user does is the recipe.** A table is a
pure function of the recipe and the files, so undo is "go back to an older recipe" and the
database file is disposable.

What the user sees is one screen per EDA (`#/c/<case>/t/<table>`): the tables on the left, the open
table's pipeline in the middle as one of two views of the same graph - **Flow** (each step a node,
its form, chart or view in an editor beside the graph, or inline in Vertical) and **Map** (each step an
editable pandas or SQL cell), each laid out Horizontal or Vertical - and the dock below (Table | Code),
showing the rows as they leave the selected node, or its code. The pipeline is the table's list of steps
plus the tables it reads and the tables made from it; the only layout the recipe keeps is where nodes
were dragged in Horizontal (`nodes[nid].positions`, outside the table's hash) and the names given to
steps (`step.name`). Filters made from the data (chips) live in the browser tab until Save as step.

## 2. Recipe, engine, cache

- **Recipe** (`app/case.py`, `app/nodes.py`, `app/steps.py`). A case is a graph of tables. A
  source table reads one sheet of one file; a derived table (join, stack, summary, pivot,
  unpivot, SQL) reads other tables. Each table carries an ordered list of steps (filter, change
  values, set types, formula, hand edits and so on; the list users pick from is
  `app/catalog.py`). A step can be switched off, edited or removed. Steps the app added itself
  (type detection) are marked `auto` and are otherwise ordinary.
- **View steps** (SPEC 16.1). A display board (chart, histogram, pivot table, stats, table) is a
  step of op `view` with `{"type", "title", "spec", "height"}`. It has no SQL and is left out of
  every hash and plan: adding, changing, moving or deleting one builds nothing, and the rows "at"
  a view are the rows of the step before it. A change of `height` alone is saved without an undo
  step. A rename of a column above a view moves the names inside its spec (`catalog.moved_view`).
- **Reads at a step** (SPEC 16.3). Every read a board needs takes `at` (a step id, `"start"`, or
  absent for the end of the path) and goes through `engine.ensure_at`: rows, columns, values,
  profile, `POST charts/data`, and `app/api/boards.py` (`pivot`, `stats`, `histogram`, in
  `rows.pivot_at`, `rows.stats_at`, `charts.histogram`). Nothing is saved by a read. A selection
  in a display board becomes one ordinary `filter` step right below it (SPEC 16.5).
- **A table made from a step** (SPEC 16.4). An input of a derived table may be `{"table", "at"}`:
  the table keeps `"at": [step id | null per input]` and its hash holds the input cut off after
  that step, so it rebuilds only for changes up to there. This is "Continue with this table" of
  a pivot board and Join / Summarize / Stack added in the middle of a path.
- **Engine** (`app/engine.py`). Every table has a content hash: engine version, kind, settings,
  its enabled steps, the hashes of its inputs, and for a source the file's checksum. The built
  table is stored as `x.m_<first 16 hex of the hash>`. Same hash means it is already built, which
  is why undo, redo and switching a step off and on are instant. A table whose step fails is
  built up to the last step that works and says which step stopped it. `ensure_at` gives the
  table as it was after any step, cached the same way. Bump `ENGINE_VERSION` (now 4) whenever
  the SQL a step produces changes meaning; every cached table then rebuilds once.
- **Cache** (`db.duckdb`). Schema `x` holds raw sheets (`x.raw_<file>_<sheet>`, every cell as
  text) and built tables; schema `main` holds one view per table under the name the user gave
  it, which is what the SQL sheet reads. Old built tables are dropped least recently used.
  Raw tables are re-read from `files/` when missing. A cache that is damaged is detected
  (`sqlutil.damaged`), thrown away and rebuilt; the request that found it is refused once (503).
- **Row identity.** Every built table has two hidden columns: `__rid` (the row's identity,
  stable across recipe changes) and `__ord` (display order). Hand edits and deleted rows are
  keyed by `__rid`, so they survive changes to earlier steps; an edit whose row is gone simply
  does not apply and is counted.
- **Saving a change** (`app/case.py`). A change with an undo step touches two files. The history
  is written first and names the change it belongs to; if the app is stopped between the two
  files, the change is finished when the case is next opened. Files are written to a temporary
  name, synced and renamed. Disk full or a read-only folder answers 507 and changes nothing.
  The review wave killed the app about 960 times at write boundaries to hold this.

## 3. Requests: the lock, lanes and X-Rev

- **One lock per case.** All database work for a case runs under that case's lock, each call on
  its own cursor. Long reads have a time limit (`sqlutil.time_limit`).
- **Lanes** (`grid`, `profile`, `preview`, `join`, `explore`). A read sends `X-Lane`. A newer
  request on a lane stops the older one still running on it, before waiting for the lock; the
  older one ends with `errors.Cancelled`, answered as a quiet 499 that the page ignores. "Newer"
  is decided when the request arrives. The rule every router follows: **enter the lane first
  (`with case.db(lane) as cur:`), call the engine inside it.** The other way round waits for the
  lock and stops nothing (see the docstring of `app/api/__init__.py`).
- **X-Rev.** `case.rev` grows with every saved change to the recipe, the files or the name. A
  changing request says which revision it has seen; if the case has moved on (a second window),
  it is refused with 409 and nothing changes, and the page loads the newest state instead.
  Saving a document never moves the revision and is never refused.
- **Who may call.** `app/main.py` accepts only local hosts and requires the `X-Auger`
  header on API calls, so a page on another site cannot drive the app. Errors are turned into
  plain sentences there (`UserError`, database errors through `sqlutil.db_error`).
- **Free SQL** (the SQL sheet, formulas, typed conditions) is one SELECT, checked by walking
  the parsed statement; it cannot read files or anything outside the case's views
  (`sqlutil._collect_reads`, `tests/qa/test_free_sql_safety.py`).

## 4. Backend modules (`app/`)

| Area | Modules |
|---|---|
| Cases and storage | `config`, `cases` (list, create, zip in and out, delete to the trash), `case` (folder, lock, recipe, history, documents, lanes, rev), `trash` (deleted EDAs in `DATA_DIR/trash`: list, restore, delete for good, emptied after AUGER_TRASH_DAYS; SPEC 38) |
| Several at once | `crud` (tables, steps, named values, saved formulas, saved steps and checks deleted or duplicated several at once as ONE undo step; formula and saved-steps rename); routes in `api/crud` (SPEC 38) |
| Tables | `nodes` (the kinds of table), `steps` (each step as SQL and as a sentence), `engine`, `catalog`, `filters`, `sqlutil`, `errors` |
| Operations | `ops_base` (shared: columns by name or by type, new names), `ops_window` (along the rows, within groups), `ops_values` (on the row itself), `ops_text` (extract, encode, similarity, number as text, tidy names), `ops_dates` (date add / text / difference, time zone), `ops_math` (math, unit conversion, random, if / else cases), `ops_tables` and `ops_reshape` (summaries, pivot, JSON, split into rows), `ops_combine` (join pairs with an operator, lookup, sequence, blank, branch, typed rows), `measures` + `dims` (what a number and a group can be; `naming` keeps the old names of the aggregation columns of tables saved before SPEC 31). Each registers its ops with `steps` or its kinds with `nodes`, and has its entry in `catalog`; `docs/SPEC.md` 22.1 is printed from the catalog by `tools/spec_ops.py` |
| Around operations | `user_checks` (checks a user sets on a table), `values` (named values, filled in before a step is compiled and hashed), `functions` (saved formulas as macros of the case database; the function list), `copies` (copied and saved steps); routes in `api/tools` |
| Code | `codegen` (Python for every step and kind, `script.py`; dispatches by `lang`), `codegen_pandas` + `codegen_pandas_more / _values / _dates / _text / _rows / _cast / _units` (every step as plain pandas, SPEC 33), `codegen_formula` + `codegen_formula_kit` (a typed DuckDB formula translated to pandas through DuckDB's parser and types, SPEC 36.1), `codegen_pandas_tables` (every kind of table as pandas, 36.2), `codegen_pandas_script` + `pyread` (a file's table read without DuckDB, and `script.py` as pure pandas, 36.3-36.4), `pyrun` + `pyworker` + `pyframes` (the step and table `python`, run in a worker process), `codetables` (a form table changed into code and reset), `codegen_sql` + `codegen_sql_script` + `sqlstep` (every node as DuckDB SQL, the SQL step, script.sql; SPEC 35), `sqlplain` (the engine's SQL made plain: no hidden or internal name), `sqlcarry` (a user's SQL step: `input` with the table's own columns, identities and order kept around it), `sqlbundle` (script.sql with Parquet copies in a .zip; SPEC 35.8), `codegen_tidy` (a pandas cell is the operation first, its helpers after it, each once; script.py's shared helpers in one block; SPEC 46), `editor_words` (the words the code editors complete and colour, read from Python, pandas and DuckDB; SPEC 50); routes in `api/code`, `api/editor` (SPEC 21, 24.4) |
| Getting files in | `readers` (text, Excel, Numbers, JSON and Parquet into raw tables), `infer` + `typeparse` (types, dates, numbers), `ingest` (uploads, pasted cells), `code_pages` (the encoding of a text file that is not UTF-8, from its bytes; SPEC 49), `header_repeats` (rows that repeat the header inside the data; SPEC 49), `declared` (the types a Parquet, JSON or workbook file declares, which win over the name rule; SPEC 30), `scripts` (digits and number marks of every script read as plain ones; SPEC 48), `locale_words` + `units` (every word list and unit table, extended by AUGER_WORDS / AUGER_UNITS) |
| Settings | `config` (every setting and limit), `setting_names` (AUGER_* first, then the names from before the rename; SPEC 43), `settings_table` (every setting with its source, for `./auger settings`, GET /api/settings and Settings; SPEC 44), `memory` (tables DuckDB has just made are written to disk past AUGER_UNWRITTEN_MB; SPEC 51) |
| Looking at a table | `rows` (pages, sort, filter, search, values), `profile` (column summaries), `joins` (suggestions, preview, build), `exports` (csv, xlsx) |
| Views in the pipeline | `steps` (the step `view`), `rows` (`pivot_at`, `stats_at`), `charts` ("plain charts" and `histogram`), `api/boards`, `metrics` + `metrics_code` (the Metric view: its spec, one query for every card, its pandas and SQL; route in `api/metrics`, SPEC 45) |
| Branch | `branches` + `api/branches` (a table of the kind `branch` that reads another as it leaves one of its nodes; steps deleted with the tables read at them as one undo step; SPEC 47) |
| Retired, not called by the page | The routes of `api/explore`, `api/deck` and `api/checks`, the pins of `api/charts`, the documents `notes`, `charts` and `deck`; behind them `explore` and `explore_*`, `deck`, `pptx_export`, the Issues list of `checks`, the noise judgements of `stats`. The analysis (Explore) and the deck were taken off the screen (the app does no analysis of its own); these modules, their routes and their tests are still there and still pass. Deleting them is the user's call. Shared pieces stay in use (`measures` and `dims` by the charts, `checks` by `rows`), so take care when removing any of it |
| Health | `selfcheck` (`GET /api/selfcheck`, `./auger check`, `python -m tools.selfcheck`): the database, the folder, then a round trip on a small table made in code (neutral names, numbers known by heart): a file, a step, undo, a pivot table and a chart read at a step, a CSV file, and a filter changed in Python and reset to its form; then the time (10 lines). The app ships no data |
| HTTP | `main` (app, guards, error wording, static files), `api/*` (thin routers, one per area) |

Routers stay thin: read the request, call a module, answer with JSON. Every changing call on a
case answers the whole state object, which the page swaps in.

## 5. Documents

`notes`, `charts`, `deck` and `ui` are JSON documents under `docs/`, saved whole with
`PUT /api/cases/<id>/docs/<name>`. They are not part of the recipe: not undoable, exempt from
X-Rev. The pages use only `ui`, for the table a case opens on. The rest of what survives a reload
is elsewhere: the open table in the address, a view's settings in its view step, and in the
browser's own storage the pane sizes (`js/ui/splitter.js`), the view (Map or Flow) and the unsaved
code of Map cells (`auger.map.drafts.<EDA id>`). `notes`, `charts` and `deck` belong to the
retired modules the page no longer uses. The deck
that was never saved is answered as the five-slide skeleton without writing anything. `POST
.../pin` writes a chart into `charts` and places it on a slide or in the tray. Each frontend
module owns its own top-level keys of a document; two writers of one key overwrite each other.

## 6. Frontend (`app/static/`)

No build step: plain ES modules, served with `Cache-Control: no-cache`. Libraries live in
`vendor/` and are imported only through `js/lib.js`.

- `js/store.js` is the only state and the only code that calls changing endpoints. `mutate`
  sends requests one at a time, in order, with X-Rev, applies the returned state and shows the
  toast with Undo. `patchDoc` saves a document 300 ms after the last change. `catchUp` (called
  when the window is shown again) takes the newest state and documents, so a second window does
  not overwrite the first.
- `js/api.js` is the only place that sends requests. `js/query.js` (`useQuery`) handles reads:
  stops the replaced request, ignores late answers, keeps the previous data on screen.
- The route is the hash: `#/` (the cases) and `#/c/<case>/t/<table>` (the workspace; older
  addresses with `/data`, `/explore` or `/deck` open it too). A reload returns to the same place.
- `views/data` is the screen of an EDA. `index.js` is the frame (tables, the bar with the Map | Flow
  switch, the view, the preview below; every divider is a `PaneHandle` of `ui/splitter.js`).
  `views.js` registers the two views; `flow-layout.js` (pure) turns a table into a graph (`pipeline`)
  and places it (`place`); `graph.js` draws any placed graph (pan by native scroll, zoom, fit).
  - Flow: `flow.js` (nodes, the `+` on links, keys), `editor.js` (the panel beside the graph), the add
    menu (`add-menu.js`, entries from `operations.js` and the catalog), the form of a step
    (`step-form.js`, generic over the catalog's field kinds) and of Join / Group by / Union
    (`table-form.js`, the join's Venn row in `venn.js` / `venn-logic.js`), `node-words.js` (what a
    node says, the tables tree, palette commands; pure), `node-commands.js`, `step-reads.js` (no read
    about a step that is gone).
  - Views inside the pipeline register in `boards.js` (`registerBoard(type, {label, start, summary,
    Body})`): `views/chart/board.js`, `board-histogram.js`, `board-pivot.js`, `board-stats.js`,
    `board-table.js`, `board-checks.js`, `board-note.js`, `board-metric.js` (cards; pure rules in
    `metric-logic.js`); `board-logic.js` holds their pure rules. A
    view's read is keyed by `flow`, which changes only when the rows flowing into it change.
  - Map: `map.js` (the cells), `code-editor.js` (Monaco, the editor of VS Code: see "Code editors" below),
    `code-logic.js` (pure), `code-store.js` (drafts in this browser, dry runs), `code-actions.js`
    (save, reset, Python and SQL steps from the add menu), `code-trial.js` (a run in the table below),
    `code-flow.js` (Reset to form / Open in Map in Flow), `code-lang.js` (pure: the "pandas | SQL"
    switch, a cell's language and badge, SQL colouring, drafts per language; SPEC 24.6).
  - `preview.js` is the grid at the selected node (`state.js`: `board` = step id, `start` or null for
    End; `view` = map | flow).
  - Free positions and names (SPEC 39): `arrange-logic.js` (pure: saved places merged with `place`, new nodes
    beside their neighbours), `arrange.js` (the places per table and view, Auto arrange), the drag in `graph.js`
    (Horizontal only), `node-names.js` (a step's own name, rename box, F2, the node's menu); the layout per
    view in `layout.js`. Backend `app/arrange.py` + `app/api/arrange.py` (places and names in the recipe, out
    of the hash; the names in script.py / script.sql).
  - The bottom dock (SPEC 40): `dock.js` (the tabs Table | Code; Table is `preview.js`, Code the selected
    node's code in the whole dock with the Map cell's editor, drafts and routes), `dock-store.js` (the tab,
    kept in this browser; Open code; Escape back to the graph), `dock-logic.js` (pure), `css/dock.css`.
  - Filtering from the data (SPEC 32): `filter-logic.js` (pure: picks to Filter params, a node's where
    read back), `column-filter.js` (the header's column filter, Keep / Remove of picked bars and cells),
    `grid-filters.js` beside `grid.js` (the filter button, picked bars and cells); every pick ends in a
    preview filter chip (SPEC 37): `chip-logic.js` (pure: chips, their words, where they apply, the
    Filter step they make), `preview-filters.js` (the chips of a table in this browser tab, the bar
    under the preview's head, Save as step: the one way a chip becomes a Filter step).
  - Layout (SPEC 34): `layout.js` (the Horizontal / Vertical switch, kept in this browser; the chips of
    the tables read and made; `useRoom`), `layout-logic.js` (pure: column widths, a view's height, a
    card's expected height), `flow-column.js` (Flow in Vertical: a column of cards, views inline, forms
    inline; it registers the Flow view as `flow.js` or itself, as the layout says); Map's column is in
    `map.js`; `place(graph, {dir: 'down'})` and `pipeline(..., {chips: true})` in `flow-layout.js`;
    `view-picks.js` is the one place that says what a pick inside a view does (editor and column).
- Forms of the newer options: `form-logic.js` (pure: join pairs and operators, the extra keys of a
  calculation, case when, typed rows, JSON paths), drawn by `step-form.js`, `table-form.js` and
  the sheets (`sheet-join.js`, `sheet-summarize.js`, `sheet-stack.js`, `sheet-pivot.js`,
  `sheet-kind.js`). The add menu cuts the long groups (`menuGroups`: Text, Dates).
- Tools of the bar: `path-tools.js` (menu, dialogs, keys), `values.js`, `functions.js`
  (`FormulaBox`, the function list), `clipboard.js` (pick, copy, paste nodes), `tools-actions.js`
  (the changing calls), `tools-logic.js` (pure).
- Several at once (SPEC 38): `crud-logic.js` (pure: ticks, Shift runs, select all, sort, search, counts),
  `ui/bulk.js` (the bar of ticked rows, the select-all box, the one question, `useTicks`, `listKeys`),
  `eda-actions.js` + `views/home-list.js` (the start page and the trash), `views/data/table-ticks.js`
  (the list of tables), `node-ticks.js` (picked nodes of the graph), `tool-ticks.js` (values, saved
  formulas, saved steps, checks); `css/crud.css`.
- Shared: `grid.js` (AG Grid wrapper), `canvas.js` (the graph of tables in the tables pane), `charts/`,
  `ui/` (the kit, `ui/brand.js` the name and mark), `palette.js`, `shortcuts.js`.
- Look: `css/tokens.css` (the teal accent, not a blue), `look.css`, `flow.css`, `map.css`, `nodes.css`.
- Code editors (SPEC 50, agent editor): every place code is shown or typed is `views/data/code-editor.js`,
  Monaco (the editor of VS Code) behind the props the Map cell's editor always had. `code-monaco.js` loads it
  on first use (its AMD build: `vendor/monaco/vs/loader.js`, then `vs/editor/editor.main`), registers the
  languages `auger-pandas`, `auger-sql`, `auger-formula` (grammars `code-grammar.js`, keywords from GET
  `/api/editor/words`, `app/editor_words.py`), completion and hover (`code-complete.js`, `code-columns.js`) and
  the theme made from the app's colours (`code-theme.js`). Cells become editors as they come into sight, while
  the page is idle; formula boxes when clicked. `code-plain.js` (the former textarea editor) is used only when
  Monaco's files cannot be loaded. `css/editor.css`.
  - Vendored: **monaco-editor 0.57.0** (MIT, published 2026-09-24), from the npm registry,
    `https://registry.npmjs.org/monaco-editor/-/monaco-editor-0.57.0.tgz` (sha1
    `9889fb51ddc27fe90e6da0e96c237c852adc4654`, sha512 `5BkI9KGoqrNvBGUe15/QlZq3OooZ8WLg1AxTpaqHRCP3HNpzPPZKE2EDz8M7c+VRmCeUw1Brp4cx/PWm3kI/5A==`),
    downloaded once on 2026-11-18. Only part of its `min/vs` is kept (27 files, 5.7 MB): the editor, its CSS (the
    icon font is inside it), its worker, and the languages python, sql, json and plaintext; the TypeScript, CSS
    and HTML services, the other languages and the translations are left out. `tools/vendor_monaco.py <the
    unpacked package/>` makes that folder again from a newer release (it follows the AMD modules from
    `vs/editor/editor.main`); licence and notices in `vendor/licenses/monaco-*`. The Dockerfile copies it with
    `app/`. Its AMD build is deprecated upstream (still shipped in 0.57); a release without it would need the ESM
    build and a bundling step.
- Words on screen are short labels and formal data terms, no sentences of analysis;
  `tests/qa/test_plain_words.py` bans filler, analysis jargon and "case" for an EDA, and
  `tests/qa/test_identity.py` bans board, path and the names of another vendor's products in every
  user-facing string (the Python and JS texts, the catalog, the launchers, what the running app says).

## 7. Container

`Dockerfile` (python:3.12-slim, wheels only - pandas, pyarrow, numbers-parser among them - and the app,
nothing else: no data of any kind), `compose.yaml` (one service, port published on 127.0.0.1 only, the data
folder mounted at `/data`, run as the Mac's own user), `auger` (the launcher; `crossdock` runs it, under the name before
the rename). The image needs no network at
run time: no DuckDB extension is installed or loaded, and the page loads nothing from outside.
`up` rebuilds when it can and otherwise starts the image built before.

## 8. Tests

```
tests/qa/             safety of free SQL, plain words, identity words, offline, tidiness, SPEC routes, self-check,
                      the name before the rename (test_no_old_name.py: only where its allow list says why)
tests/verification/   each part against its description, one folder per area:
    core  ops  boards  ingest  ingest_api  rows_api  profile  checks  joins  combine_api  stats
    explore  charts_api  deck  deck_api
    parity      the operations wave: every newer option against numbers worked out in plain Python
                (test_combine_*, test_reshape_*, test_rowscols_*, test_calc_*, test_beyond_*), and
                test_close_docs.py (SPEC 22.1 is what the catalog says)
    code        the Python step and table, generated code against the engine
    js/         the page's pure logic (node --test)
    ui/         headless Chromium against a local server: test_journey.py (the definition of done:
                the practice EDA from files to an answer in Flow - Venn join, Group by, pivot, Keep,
                chart - then Map - a cell edited, run, saved, reset in Flow - the CSV and the
                downloaded script compared; against truth.json, every wait timed), test_flows.py
                (undo / redo, reload, restart, two windows, dark, palette, Map and Flow on one
                selection, a made-up EDA, 40 nodes), test_catalog_flow.py (every catalog entry once
                through the graph), test_map.py, test_venn.py, and one file per part of the screen;
                steps.py holds the shared actions
    container/  journey.py (the same nodes over HTTP, the script run and compared), run against a
                local server, against ./auger up, and inside a container with no network; the
                browser journey against a container. The image under test is auger:test, never
                the launcher's
    launcher/   both launchers with a fake docker and curl on PATH: old setting names, the container of the
                old name replaced by up, removed by down, named by status (never the real Docker)
tests/validation/     does it find the right answer: the practice fixture and a cost case against
                      figures worked out in plain Python, pure noise, speed (speed.py, by hand);
                      generality/ (29 made-up datasets of other domains, languages and shapes through every
                      stage) and generality_blind/ (36 more, written without reading the app; known gaps in
                      known.py as strict xfails); GENERALITY_SLOW=1 adds the 2-million-row run and
                      makes the blind battery's thin set 10 million rows
```

`tests/fixtures/late_deliveries/` is the practice EDA, a test fixture only (the app ships no data);
`truth.json` is its answer key, `tests/fixtures/practice.py` makes the EDA through the HTTP API
(`make_practice`, `make_practice_case`, `make_practice_live`), and the generators in `tests/fixtures/` make
the other cases. `tests/qa/test_no_practice.py` keeps the fixture's names out of `app/` and the image. Browser and container tests skip with the reason
when Chromium or Docker cannot be reached (for example in a sandboxed shell). `tools/shot.py`
opens the app in headless Chromium for a screenshot or a scripted flow.

## 9. Known hazards

- **DuckDB 1.5.6 can hang for good** on one statement that glues several aggregates with
  UNION ALL when some of them use GROUP BY GROUPING SETS, at about 2 million rows. It does not
  react to an interrupt, so the time limit and the lanes cannot stop it and the case lock is
  never released. Explore therefore sends such statements one by one (`app/explore_scan.py`).
  Do not build one wide answer by UNION ALL of aggregates anywhere. If it ever happens, the
  way out is `./auger down` and `up`; nothing confirmed is lost.
- **`strptime` with `%Y` accepts two-digit years.** Every date parse checks the year is
  between 1900 and 2100 and otherwise tries the next format.
- **Binding parameters is slow here** (about 50 microseconds a value). Bulk paths write
  literals through `sqlutil.lit`.
- **Excel files are held in memory while read** (python-calamine): a sheet of 1 million rows
  takes 5 to 10 seconds and about 1 GB. Writing 1 million rows as Excel takes about 40 seconds.
  python-calamine holds a sheet's whole used range: one stray cell in column XFD of a 3,000-row sheet
  took 1.6 GB while read, outside every setting (.build/defects-memory.md 2).
- **Tables DuckDB has just made stay in memory** until they are written to the database file, and
  cannot be pushed out; on thousands of columns that is several times what DuckDB counts.
  `app/memory.py` writes them out past AUGER_UNWRITTEN_MB. Aggregates with one `FILTER (...)` per
  column or value grow with the square of the inputs: write `agg(CASE WHEN ... THEN x END)` (SPEC 51).
- **The data folder is shared into Docker's virtual machine.** A folder removed and made again
  within a moment can be invisible to Docker for a short while (seen once in the container
  tests, which therefore keep `test-results/`). Keep the data folder off network and synced drives.
- **history.json is rewritten whole on every step** (capped at 100 snapshots and 20 MB).
- What a user can notice of the open items is listed in the README under "What is not verified".
