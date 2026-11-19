# Auger build spec

The contract every builder works from. Read the parts that concern your files; do not
change another module's contract without saying so in your report. Later sections win over
earlier ones where they differ; sections 23 to 25 describe the frame, and 27 to 42 (the clean-up wave) change it
(42 lists which section covers what); 43 to 51 are wave 16 (52 lists them).

Auger (called Crossdock until 2026-11-18; section 43 says what the rename changed and which old names are still read) is a local, single-user, offline web app in one Docker container:
drop files in, apply operations as a pipeline - point and click in **Flow**, as pandas or SQL in **Map**, the
same graph either way - and look at the rows as charts, pivot tables and the table always docked at the
bottom. It does no analysis of its own: no suggestions, no findings, no explanatory sentences. The owner
uses it in timed case interviews, so **nothing may lose work, block, or surprise**. On screen a user's
project is an **EDA**; in the code and the API it is still a `case`.

## 0. Ground rules for builders

- Repo: the folder that holds this file's `docs/`. Python is `.venv/bin/python`
  (3.12). Never install anything outside `.venv`; never `pip install --user`, never brew.
  New Python dependencies are not allowed without asking. The set in `requirements.in`:
  fastapi, uvicorn, duckdb 1.5.6, python-calamine, python-pptx, python-multipart, xlsxwriter,
  orjson, and since 2026-11-17 pandas and pyarrow (Python cells, SPEC 21) and numbers-parser
  (Apple Numbers files); tests: pytest, httpx, playwright. (The earlier rule "the set is final,
  no pandas, no numpy, no pyarrow" is retired.)
- Node for syntax checks and JS unit tests is the copy bundled with Playwright:
  `NODE=.venv/lib/python3.12/site-packages/playwright/driver/node` (v26). Check every JS
  file you write with `$NODE --check file.js`. There is no npm; no build step exists or
  may be added. Frontend code is plain ES modules served as static files.
- The machine is shared with the owner: keep test runs small, cap DuckDB at 2 threads in
  tests (`AUGER_THREADS=2`), never leave a server or browser process running, never
  run anything expected to take more than a few minutes.
- Commands run in a sandbox. Local servers on 127.0.0.1 work inside it. **Chromium cannot
  start inside the sandbox** (it is blocked from a macOS system service), so the browser
  tests are the one thing that must be run with the sandbox disabled:
  `PLAYWRIGHT_BROWSERS_PATH=~/.claude-env/cache/ms-playwright .venv/bin/python -m pytest tests/verification/ui -q`
  (and `tools/shot.py`). If that is refused, do not work around it: finish with the API
  tests and `node --check`, and say so in your report.
- Tests live in `tests/qa/` (house rules), `tests/verification/<layer>/` (behaviour vs this
  spec) and `tests/validation/` (planted cases: the fixture `tests/fixtures/late_deliveries/truth.json`
  and generated ones). Every module ships with verification tests. The app ships no data (27).
  Tests use temporary data directories and never touch `./data`.
- Words the user sees are short. Operations, options and aggregations use the formal data term
  (22.4: Group by, Deduplicate, Fill nulls, Mean, Left join ...); everything else is plain English
  with no filler, no analysis and no explanatory sentences. No "board", "path", "case" (it is an
  EDA) or another product's names on screen (`tests/qa/test_plain_words.py`, `test_identity.py`).
  An error says what happened and what to do next.
- Write only the files you own (listed in your task). Shared files are changed by their
  owner; if you need a change in one, make the smallest possible edit and report it.
- No git commits. No new top-level docs.

## 1. Architecture

```
browser (Preact + htm, AG Grid, ECharts; all vendored)  --HTTP/JSON-->  FastAPI (one process)
                                                                         |
                               per case folder:  DATA_DIR/cases/<case_id>/
                                 case.json      name, created, updated
                                 recipe.json    THE RECIPE: nodes + steps (small, undoable)
                                 history.json   undo/redo snapshots of the recipe
                                 files.json     uploaded files registry
                                 files/         original uploads, never modified
                                 docs/*.json    notes, charts, deck, ui (not undoable; autosaved)
                                 db.duckdb      cache: raw tables + materialized tables (rebuildable)
```

**Raw data is immutable; everything the user does is the recipe.** A case is a graph of
table **nodes** (as in Foundry's Pipeline Builder). A *source* node reads one sheet of one
uploaded file. A *derived* node (join, append, group, pivot, unpivot, sql) reads other
nodes. Every node carries an ordered list of **steps** (clean-up operations). A node's
table is a pure function of the recipe and the raw files, so undo/redo is "restore an
older recipe", and the DuckDB file can be deleted and rebuilt at any time.

### 1.1 Identifiers

Case ids `c_<8 lowercase alnum>`. Inside a case: nodes `n1, n2, ...`, steps `s1, ...`,
files `f1, ...`, charts `ch1, ...`, slides `sl1, ...` - one counter per kind kept in the
document that owns them, never reused.

### 1.2 The recipe (`recipe.json`)

```json
{"schema": 1, "seq": {"node": 5, "step": 12},
 "nodes": {
   "n1": {"id": "n1", "name": "shipments", "kind": "source", "inputs": [],
          "params": {"file_id": "f1", "sheet": 0, "header_row": 1, "first_row": 2, "last_row": null,
                     "columns": ["shipment_id", "order_id", "..."]},
          "steps": [{"id": "s1", "op": "set_types", "params": {}, "auto": true, "enabled": true}],
          "pos": null, "note": ""},
   "n4": {"id": "n4", "name": "shipments_carriers", "kind": "join", "inputs": ["n1", "n2"],
          "params": {"how": "left", "on": [{"left": "carrier", "right": "Carrier Name"}], "take": null},
          "steps": [], "pos": null, "note": ""}}}
```

- Node names are unique ignoring case, 1-60 characters, shown to the user and used as the
  table name in SQL. Column names are unique ignoring case within a node, never start with
  `__`, never empty.
- `pos` is `null` (auto layout) or `{"x":..,"y":..}` after the user drags a node.
- A step with `enabled: false` is skipped. `auto: true` marks steps the app added itself
  (type detection); they are still ordinary, editable, removable steps.

### 1.3 Hidden columns

Every materialized table has two hidden columns, never shown or exported:

- `__rid` VARCHAR - the row's identity, stable across recipe changes. Source: the row number
  in the raw table as text (`"17"`). Join: `left.__rid || '-' || coalesce(right.__rid, '')`
  (right-only rows of a full join: `'-' || right.__rid`). Append: `<input index>:<__rid>`.
  Group and pivot: `md5` of the key values (blank-safe). Unpivot: `<__rid>:<column name>`.
  SQL node: row number as text. SQL step: the identity of the row it comes from, else "+n" (35.8).
- `__ord` BIGINT - the display order. Source: raw row number. Derived: row number in a
  deterministic order (join: left order then right order; group/pivot: key order;
  append: input order then row order). A `sort` step rewrites `__ord`.

Steps keep both (filters only remove rows). Cell edits and row deletes are keyed by
`__rid`, so they survive changes to earlier steps and to upstream nodes; an edit whose row
no longer exists simply does not apply (counted and reported, never an error).

### 1.4 DuckDB layout

One DuckDB file per case, opened once per process, configured with
`autoinstall_known_extensions=false`, `autoload_known_extensions=false`,
`threads=AUGER_THREADS`, `memory_limit=AUGER_MEMORY`, `temp_directory=<case>/tmp`,
`preserve_insertion_order=true`, `ieee_floating_point_ops=false` (a division by zero gives a
blank, never infinity; one bad value never turns a sum into NaN), `TimeZone='UTC'`. No extension is ever installed or loaded (no internet).

- schema `x` (internal): `x.raw_<file id>_<sheet index>` - one raw sheet, columns `c1..cN`
  all VARCHAR plus `__rid BIGINT` (1-based row order in the file), no header interpretation;
  `x.m_<hash>` - a materialized node table (visible columns + `__rid`, `__ord`), stored in
  `__ord` order so the default page order is the table's physical order.
- schema `main` (user-facing): one **view per node, named with the node's name**, selecting
  the visible columns of its current `x.m_<hash>` table in `__ord` order. The SQL console
  and `sql` nodes read these views (`select * from shipments`).
- A node's hash = sha1 of (engine version, kind, params, enabled steps as op+params, the
  hashes of its inputs, and for a source the file's sha256 + sheet). Table name
  `m_<first 16 hex>`. Unchanged hash = cache hit, so undo/redo is instant. Old tables are
  dropped least-recently-used once more than 60 exist and they are not referenced by the
  current recipe.
- All database access for a case happens under that case's `threading.RLock`, each call
  on its own cursor (`con.cursor()`). Long user-triggered queries (SQL console, explore)
  run with a watchdog that calls `cursor.interrupt()` after 30 s and reports "That took too
  long. Narrow it down with a filter first."
- Identifiers are always double-quoted with `"` doubled (`sqlutil.qi`); values always go
  through `sqlutil.lit` or query parameters. Never build SQL by pasting user text, except
  the three deliberate free-SQL places: `formula.expr`, `update.set[].expr`, `{"sql": ...}`
  conditions, and the `sql` node / console (single SELECT statement only, checked with
  `duckdb.extract_statements`).
- Known trap: `strptime` with `%Y` accepts two-digit years ("3/15/26" becomes year 26).
  Every date parse validates `year BETWEEN 1900 AND 2100` and falls through to the next
  format otherwise.

### 1.5 Value types

DuckDB types map to six **families** used everywhere in the API and UI:
`text` (VARCHAR), `int` (all integer types), `decimal` (DOUBLE, FLOAT, DECIMAL),
`bool`, `date` (DATE), `datetime` (TIMESTAMP*), plus `other`. UI names: Text, Whole number,
Decimal, Yes/No, Date, Date & time.

JSON encoding of cell values: text as string; int as number, or as string when
|v| > 2^53-1; decimal as number (NaN/Infinity become null); bool as true/false; date as
`"YYYY-MM-DD"`; datetime as `"YYYY-MM-DD HH:MM:SS"`; blank as `null`.

A **blank** is NULL, or for text an empty / whitespace-only string. "Is blank" always means
both.

## 2. Shared vocabularies (used by steps, rows, explore, charts)

### 2.1 Filter model (`app/filters.py`: `compile_filter(model, columns) -> str | None`)

```
Filter := null | {"all": [Filter...]} | {"any": [Filter...]} | {"not": Filter} | Cond | {"sql": "<boolean DuckDB expression>"}
Cond   := {"col": name, "op": Op, "value": any, "grain"?: Grain, "bins"?: [edge...]}
Op     := "=" | "!=" | ">" | ">=" | "<" | "<=" | "between" | "in" | "not_in"
        | "contains" | "not_contains" | "starts_with" | "ends_with" | "matches"
        | "is_blank" | "not_blank"
```

- `between` takes `[lo, hi]`, inclusive. `in` / `not_in` take a list; a `null` in the list
  matches blanks. Text comparisons `contains / starts_with / ends_with` ignore case;
  `=` and `in` are exact. `matches` is a regular expression.
- Values are coerced to the column's family (a date column compares as a date). A value
  that cannot be coerced is a `UserError` naming the column and the expected kind.
- With `grain` (dates) or `bins` (numbers) the condition applies to the derived value of
  2.2, e.g. `{"col":"ship_date","grain":"week","op":"=","value":"2026-03-09"}`.
- An unknown column is a `UserError` ("The column "x" no longer exists in <table>.").

### 2.2 Dimension (`app/dims.py`: `dim_sql(dim, columns) -> (expr, family)`, `dim_label`)

`Dim := {"col": name, "grain"?: "day"|"week"|"month"|"quarter"|"year"|"dow"|"hour", "bins"?: [edge...]}`

- `week` = the Monday starting the week (`date_trunc('week', ...)`), returned as a date.
  `dow` = `"1 Mon" ... "7 Sun"` text so it sorts. `hour` = 0-23.
- `bins` with edges `[e0, e1, ..., ek]` gives labels `"< e0"`, `"e0 to e1"`, ..., `">= ek"`,
  ordered. Edges are produced by the server (profile quantiles rounded to clean numbers).
- A blank dimension value is its own segment, labelled `(blank)`.
- More grains (15.5): `datehour`, `minute`, `second`.

### 2.3 Measure (`app/measures.py`: `measure_sql(measure, columns) -> MeasureSql`)

```
AggPart := {"agg": "sum"|"avg"|"median"|"min"|"max"|"count"|"count_distinct"|"p90", "col"?: name, "where"?: Filter}
Measure := {"kind": "agg", ...AggPart, "name"?: str, "format"?: Fmt}
         | {"kind": "ratio", "num": AggPart, "den": AggPart, "name"?: str, "format"?: Fmt}
         | {"kind": "share", "where": Filter, "name"?: str}        # % of rows where ...  (= count where / count)
Fmt := "number" | "percent" | "currency" | "auto"
```

- `count` needs no `col` (rows). `where` on a part becomes `agg(...) FILTER (WHERE ...)`.
- A measure is **additive** when it is `sum` or `count` (parts add up to the total).
  `ratio` and `share` are **rates** (a numerator and a denominator, both additive when
  their aggs are sum/count). Everything else is **level** (avg, median, min, max, p90,
  count_distinct): segments are compared with the overall level, never added.
- `MeasureSql` exposes the SQL for value, numerator, denominator (rates) and `n` (row count),
  so breakdowns always return `value, n, num, den`. Division by zero gives blank.
- Default `name`: "Total units", "Average freight_cost", "Rows", "Late rate" etc.
- More aggs, some with a key of their own on the AggPart (15.5): `stddev`, `var`, `first`, `last`, `mode`, `list`,
  `list_distinct`, `pct`, `product`, `wavg`, `at_max`, `at_min`, `corr`, `slope`.

## 3. Backend modules (who owns what)

```
app/config.py      settings from env: DATA_DIR, THREADS, MEMORY, MAX_UPLOAD_MB, PORT
app/errors.py      UserError(message, hint=None, code="bad_request", status=400), NotFound
app/sqlutil.py     qi, lit, family(), RID/ORD constants, unique_name, json encoding of values
app/filters.py     filter model -> SQL
app/dims.py        dimension -> SQL + labels
app/measures.py    measure -> SQL parts
app/case.py        Case: folder, lock, connection, recipe load/save, commit(), undo/redo, docs
app/cases.py       registry: list/create/rename/delete/duplicate/export zip/import zip
app/nodes.py       per-kind: validate params, base SQL, default name, describe
app/steps.py       step registry: validate, compile, describe
app/engine.py      hashing, materialize, ensure, per-node status, views, cache eviction
app/ingest.py      file -> raw tables; header/footer detection; paste; re-read
app/infer.py       type detection for a source node -> a set_types step
app/rows.py        page of rows with sort/filter/search; distinct values; cell-edit parsing
app/profile.py     per-column profile, table summary, quantile bins
app/checks.py      trap detectors with one-click fixes
app/joins.py       key suggestions + join diagnostics
app/explore.py     breakdowns, trend, compare, insights, sizing
app/stats.py       plain-math significance helpers
app/charts.py      chart spec -> data
app/deck.py        deck document, auto appendix, PPTX export
app/exports.py     CSV / XLSX export of a node
app/api/*.py       routers (thin: parse, call module, return); app/main.py wires them
```

### 3.1 `errors`, responses

Every failure the user can cause is a `UserError`; the API returns
`{"error": {"message": "...", "hint": "...", "code": "..."}}` with 400 (or 404/409).
Anything else is a 500 with `{"error": {"message": "Something went wrong on our side. Your
work is safe.", "code": "internal", "ref": "<8 chars>"}}` and the traceback logged with that
ref. Successful responses are JSON objects, encoded with `orjson` through
`sqlutil.json_response`.

Security for a no-login localhost app: reject any request whose `Host` header is not
`localhost`, `127.0.0.1` or `[::1]` (any port) with 403; every request that is not GET/HEAD
must carry the header `X-Auger: 1` (403 otherwise). No CORS headers are ever sent.

### 3.2 `case.Case`

```python
class Case:
    id: str; dir: Path; lock: threading.RLock
    recipe: dict                      # current recipe (treat as read-only outside commit)
    def cursor(self): ...             # new DuckDB cursor
    def query(self, sql, params=None) -> tuple[list[str], list[tuple]]   # under lock
    def commit(self, label: str, mutate: Callable[[dict], Any]) -> Any:
        """Deep-copy the recipe, run mutate(copy), validate the graph (names, cycles, inputs
        exist), save atomically, push the previous recipe on the undo stack, clear redo.
        Returns mutate's return value. A mutate that raises changes nothing."""
    def undo(self) -> str | None; def redo(self) -> str | None      # returns the label undone/redone
    def history_info(self) -> {"can_undo", "undo_label", "can_redo", "redo_label"}
    def next_id(self, recipe, kind) -> str      # "node" | "step"
    def get_doc(self, name) -> dict; def put_doc(self, name, data) -> None   # notes, charts, deck, ui
    def log(self) -> list[{"ts","label"}]       # every committed action, oldest first (the change history)
```

JSON files are written atomically (temp file in the same folder, fsync, `os.replace`).
History keeps the last 100 recipe snapshots (and at most ~20 MB). `cases.get(case_id)`
returns the open `Case` (opened lazily, cached); a missing or unreadable `db.duckdb` is
recreated empty - raw tables are then re-read from `files/` on demand (`ingest.ensure_raw`).

### 3.3 `engine`

```python
def node_status(case, nid) -> dict        # ensure + describe one node
def ensure(case, nid) -> str              # materialize if needed; returns the x.m_<hash> table name; raises UserError if the node is broken
def columns(case, nid) -> list[dict]      # [{"name","type","family"}] visible columns of the materialized node
def statuses(case, budget_s=None) -> dict[nid, status]
```

`status` = `{"status": "ok"|"error"|"blocked"|"pending", "rows": int|None, "columns": [...]|None,
"hash": str, "error": {"message","step_id"|None}|None, "skipped_steps": [step ids]}`.

- Building a node: base SQL from `nodes` (reads input tables `x.m_*` or the raw table), then
  one CTE per enabled step. If a step fails to bind (checked with `DESCRIBE` per prefix,
  which costs nothing) or fails while running, the node is built **up to the last good
  step**; status is `error` with the failing `step_id` and a plain message, and the
  following steps are listed in `skipped_steps`. A node whose input is in `error` is still
  built from that input's partial table; a node whose input cannot be built at all is
  `blocked`.
- `statuses(case, budget_s)` ensures nodes in dependency order and stops starting new
  builds once `budget_s` is used up; the rest are reported as `pending`. Mutating API calls
  use a budget of 0.4 s; `GET /state?wait=1` uses none (the client calls it when anything
  is pending).
- After each build the `main` view for the node is (re)created; views of deleted or renamed
  nodes are dropped.

### 3.4 `nodes` - kinds and params

| kind | inputs | params |
|---|---|---|
| `source` | - | `file_id`, `sheet` (index), `header_row` (1-based raw row holding the names, or `null` = no header), `first_row`, `last_row` (`null` = to the end), `columns` (display names, one per raw column kept, `null` entries drop a raw column) |
| `join` | left, right | `how`: `left`\|`inner`\|`full`\|`left_only` (rows of the left with no match), `on`: `[{"left","right"}]` (1+ pairs), `ignore_case`: bool (match keys trimmed + case-insensitively), `take`: list of right columns to bring in or `null` (all). Right columns whose name clashes get the suffix ` (<right name>)`. Key columns of the right side are not repeated unless `how = full`. |
| `append` | 2+ | `by`: `name`\|`position`; adds a text column `source_table` with the input's name |
| `group` | one | `by`: `[Dim...]` (0+; each output column named after the column, with `_week` etc. for grains), `aggs`: `[{"name", ...AggPart}]` (1+) |
| `pivot` | one | `rows`: `[Dim...]`, `columns`: Dim, `value`: AggPart; at most 60 distinct column values (else UserError asking to filter first) |
| `unpivot` | one | `columns`: [names to stack], `names_to`, `values_to` (values cast to a common type, else text) |
| `sql` | derived from the query | `sql`: one SELECT over node names; `inputs` are found with `get_table_names` and stored |

Default names: join `<left>_<right>`, append `<first>_all`, group `<input>_by_<dim>`,
pivot `<input>_pivot`, unpivot `<input>_long`, sql `sql_1`; made unique with `_2`, `_3`.

More kinds (`describe`, `relate`, `count_values`, `transpose`, `explode`) and the further
settings of `pivot` are in section 15.3.

### 3.5 `steps` - ops and params

All steps keep `__rid`/`__ord`. Each op has `validate(params, ctx)`, `compile(params, ctx) -> SELECT ... FROM <ctx.src>`
and `describe(params) -> str` (one plain sentence for the change log).
`ctx.columns` is the visible schema before the step (lazy `DESCRIBE`).

| op | params | meaning |
|---|---|---|
| `set_types` | `columns: {name: TypeSpec}` | TypeSpec `{"to": family, "formats"?: [strptime...], "clean"?: bool, "percent"?: bool, "blanks"?: [text...]}`. Values that do not convert become blank (TRY_ semantics). `clean` strips currency symbols, thousands separators, spaces and turns `(12)` into `-12`; `percent` divides `"45%"` by 100. |
| `rename` | `map: {old: new}` | |
| `drop_columns` / `keep_columns` | `cols` | |
| `reorder_columns` | `order` | listed first, the rest keep their order |
| `edit_cells` | `edits: [{"rid","col","value"}]` | value already typed for the column (JSON scalar or null) |
| `delete_rows` | `rids` | |
| `filter` | `where: Filter`, `mode: "keep"\|"remove"` | |
| `replace` | `cols`, `find`, `with`, `mode: "exact"\|"contains"\|"regex"`, `case_sensitive` | text columns |
| `map_values` | `col`, `map: {from: to}` (`from` `""` = blank) | recode labels |
| `text` | `cols`, `fn: "trim"\|"clean"\|"upper"\|"lower"\|"title"` | `clean` = trim + collapse inner spaces |
| `fill` | `col`, `mode: "value"\|"down"\|"up"`, `value` | fills blanks |
| `split` | `col`, `by`, `into: [names]` | text to columns |
| `merge_columns` | `cols`, `sep`, `name` | |
| `formula` | `name`, `expr`, `after`? | add (or overwrite) a column from a DuckDB expression |
| `update` | `set: [{"col","expr"}]`, `where: Filter\|null` | conditional update, e.g. unit conversion |
| `dedupe` | `keys: [cols]\|null`, `keep: "first"\|"last"` | `null` = whole row |
| `sort` | `by: [{"col","dir"}]` | rewrites `__ord` |

Consecutive `edit_cells` steps at the end of a node are merged into one (latest value per
cell wins); the same for `delete_rows`.

The calculating steps (running totals, ranks, bands, date parts, if / else ...) are in
sections 15.1 and 15.2; `fill` has more modes there.

## 4. HTTP API

Base `/api`. `C` = `/api/cases/{case_id}`. Bodies and responses are JSON unless noted.
Every mutating call on a case returns the **state** object so the client swaps it in whole:

```json
{"case": {"id","name","updated"},
 "recipe": {...},
 "nodes": {"n1": {status object of 3.3}},
 "files": {"f1": {"id","name","size","sheets":[{"index","name","rows","cols"}]}},
 "history": {"can_undo","undo_label","can_redo","redo_label"},
 "rev": 42}
```

| Method + path | Body | Returns / effect |
|---|---|---|
| GET `/api/health` | | `{"ok": true, "version"}` |
| GET `/api/cases` | | `{"cases": [{"id","name","updated","tables","rows"}]}` newest first |
| POST `/api/cases` | `{"name"}` | `{"case"}` |
| POST `/api/cases/import` | multipart zip | `{"case"}` |
| PATCH `C` | `{"name"}` | `{"case"}` |
| DELETE `C` | | `{"ok"}` |
| POST `C/duplicate` | | `{"case"}` |
| GET `C/export.zip` | | the whole case folder minus the db |
| GET `C/state?wait=0\|1` | | state |
| POST `C/undo`, `C/redo` | | state + `"label"` |
| GET `C/log` | | `{"log": [{"ts","label"}]}` |
| POST `C/files` | multipart `files` (1+) | ingests, adds one source node per sheet/table found, state + `"added": [node ids]` |
| POST `C/paste` | `{"text","name"?}` | table from clipboard text (TSV/CSV), state + `"added"` |
| GET `C/files/{fid}/raw?sheet=&limit=60` | | `{"rows": [[...]], "n_rows", "n_cols", "guess": {"header_row","first_row","last_row"}}` for the import dialog |
| POST `C/nodes` | `{"kind","inputs","params","name"?}` | state + `"id"` |
| PATCH `C/nodes/{nid}` | any of `name`, `params`, `inputs`, `pos`, `note` | state (pos/note changes are not undo steps) |
| DELETE `C/nodes/{nid}?cascade=0\|1` | | state; 409 listing dependents unless cascade |
| POST `C/nodes/{nid}/duplicate` | | state + `"id"` |
| POST `C/nodes/{nid}/steps` | `{"op","params","at"?}` | state + `"step_id"` |
| PATCH `C/nodes/{nid}/steps/{sid}` | `{"params"?,"enabled"?}` | state |
| DELETE `C/nodes/{nid}/steps/{sid}` | | state |
| POST `C/nodes/{nid}/steps/reorder` | `{"order": [sid...]}` | state |
| POST `C/nodes/{nid}/steps/preview` | `{"op","params"}` | `{"ok","error"?,"rows_before","rows_after","columns","sample": first 20 rows}` - nothing saved |
| POST `C/nodes/{nid}/edits` | `{"edits": [{"rid","col","value"}]}` (raw text from the editor or null) | parses per column family, state + `"applied"` |
| POST `C/nodes/{nid}/delete-rows` | `{"rids"}` | state |
| GET `C/nodes/{nid}/rows?offset=0&limit=200&sort=&filter=&q=` | `sort` = JSON `[{"col","dir"}]`, `filter` = JSON Filter, `q` = text search across columns | `{"columns","rows": [[rid, v1, ...]],"offset","total","matched"}` |
| GET `C/nodes/{nid}/values?col=&filter=&q=&limit=200` | | `{"values": [{"value","n"}],"distinct","blank"}` most frequent first |
| GET `C/nodes/{nid}/profile?filter=` | | per-column profile (section 5) |
| GET `C/nodes/{nid}/checks` | | `{"checks": [...]}` (section 6) |
| GET `C/nodes/{nid}/steps/effects` | | `{"effects": {sid: {"rows_before","rows_after"}}}` cached by hash |
| GET `C/nodes/{nid}/export?format=csv\|xlsx` | | file download |
| POST `C/join/suggest` | `{"left","right"}` | `{"pairs": [{"left","right","score","why"}]}` |
| POST `C/join/preview` | `{"left","right","on","how","ignore_case"}` | diagnostics (section 7) |
| POST `C/sql` | `{"sql","limit"?}` | `{"columns","rows","total","ms"}` (single SELECT) |
| POST `C/explore` | section 8 | section 8 |
| POST `C/charts/data` | `{"spec"}` | chart data (section 9) |
| GET/PUT `C/docs/{name}` | name in `notes`, `charts`, `deck`, `ui` | the document |
| POST `C/deck/export.pptx` | `{"images": {chart_id: "data:image/png;base64,..."}}` | file download |
| GET `C/deck/auto` | | auto appendix content (section 10) |

## 5. Profile (`app/profile.py`)

`GET C/nodes/{nid}/profile?filter=` returns, for the node (optionally filtered):

```json
{"rows": 24070,
 "columns": [{"name","type","family","role",
              "blank": 12, "distinct": 5, "unique": false,
              "min","max","mean","median","p25","p75","zeros","negatives",   // int, decimal
              "min","max","span_days",                                       // date, datetime (ISO strings)
              "min_len","max_len",                                           // text
              "top": [{"value","n"}],                                        // up to 8 most frequent (all families)
              "hist": [{"lo","hi","n"}]}]}                                   // numbers: <= 12 clean bins; dates: day/week/month buckets (<= 24)
```

Computed in one or two passes over the table (one SUMMARIZE-style aggregate query plus one
query for tops/histograms); must stay under ~300 ms on 100k rows x 30 columns. Results are
cached per (node hash, filter).

**Role** tells Explore what a column is for:

- `time` - date / datetime.
- `id` - identifies rows, never summed: every non-blank value is different (and the table
  has more than 20 rows), or the name looks like an identifier
  (`id`, `key`, `code`, `sku`, `zip`, `postal`, `phone`, `tracking`, `number`, `no`, `num`
  as a whole word part) and more than half its values are different.
- `measure` - int / decimal that is not an id and has more than 20 different values, or
  whose name looks like a quantity (`qty`, `units`, `amount`, `cost`, `price`, `weight`,
  `volume`, `days`, `hours`, `total`, `count`, `revenue`, `sales`, `capacity`, `rate`, `pct`).
- `dimension` - text or yes/no with at most 200 different values covering the table
  (different / rows < 0.5), or a whole-number column with at most 20 different values.
- `text` - anything else (free text, long labels).

`profile.bins(case, nid, col, n=5)` returns clean bin edges for a numeric column
(quantile-based, rounded to 1-2 significant digits, deduplicated) for use as `Dim.bins`.

## 7. Joins (`app/joins.py`)

`POST C/join/suggest {"left","right"}` ranks key pairs: same name (ignoring case and
`_`/space) first, then pairs whose values overlap (share of the left's distinct values
found on the right, on a sample of up to 5,000 distinct values, compared trimmed and
case-insensitively). Returns up to 6 `{"left","right","score" 0-1,"why"}`; multi-column
keys are suggested when a single pair is not unique on the right but two pairs together are.

`POST C/join/preview {"left","right","on","how","ignore_case"}` computes, without saving:

```json
{"left":  {"name","rows","key_blank","key_distinct","key_unique","matched_rows","unmatched_rows",
           "unmatched": [{"key": ["Reno NV"], "rows": 7059, "closest": ["Reno, NV"]}]},
 "right": {... same, for the right table ...},
 "relationship": "one-to-one" | "many-to-one" | "one-to-many" | "many-to-many",
 "result_rows": 24106, "result_columns": [...],
 "ignore_case_gain": 0,
 "warnings": [{"level": "warn"|"info", "message": "..."}]}
```

- `unmatched` lists up to 20 key values (most rows first); `closest` is the most similar key
  on the other side when it is close enough (same letters and digits ignoring case, spaces
  and punctuation, or `jaro_winkler_similarity >= 0.92`), so the dialog can offer
  "Treat "Reno NV" and "Reno, NV" as the same" (a `map_values` step on the chosen side).
- Warnings in plain words, most important first, for example:
  "The right table has 2 rows for some keys (Memphis TN + US East), so the result has 36
  more rows than the left table. Remove the duplicates on the right first, or the numbers
  will be double-counted." / "7,059 rows on the left have no match (30%)." /
  "Key types differ: Text on the left, Whole number on the right; they are compared as text."
- `ignore_case_gain` = how many more left rows would match with `ignore_case` on.

## 9. Charts (`app/charts.py` + `app/static/js/charts/`)

A chart is a small JSON **spec**; the server turns a spec into data, the browser draws it.
Charts stay live: when the data is cleaned further, every chart and slide updates.

```json
{"id": "ch3", "type": "bar", "title": "Kestrel out of Reno is late 47% of the time",
 "subtitle": "Late rate by carrier, delivered shipments, Mar 9 - Mar 29",
 "node": "n6", "measure": {...Measure...}, "x": {...Dim...}, "series": {...Dim...} | null,
 "filter": {...Filter...} | null,
 "sort": "value_desc" | "value_asc" | "label" | "none", "top": 10,
 "highlight": ["Kestrel Logistics"], "reference": null | {"kind": "overall"} | {"kind": "value", "value": 0.05, "label": "Target"},
 "labels": "auto" | "all" | "none", "compare": null | {...section 8 compare...},
 "note": "", "pinned_at": "...", "fingerprint": "..."}
```

Types and what the server returns from `POST C/charts/data {"spec"}`:

| type | use | data |
|---|---|---|
| `bar` | ranked segments (horizontal bars) | `{"rows": [{"label","value","n","num","den"}], "other": {...}|null, "overall": {...}}` |
| `column` | few ordered categories or time buckets (vertical) | same |
| `line` | trend; `series` optional (max 6 lines, rest folded into "Other") | `{"x": [...], "series": [{"name","values":[...]}], "overall"}` |
| `stacked` | parts over time or across categories (`series` required) | like `line` |
| `heatmap` | two dimensions (`x` and `series`) | `{"x": [...], "y": [...], "cells": [[x,y,value,n]]}` |
| `waterfall` | contributions to a change (needs `compare`) | `{"start": {...}, "steps": [{"label","delta"}], "end": {...}}` |
| `bridge` | mix-vs-rate split of a rate change (needs `compare`) | `{"start","mix","rate","end","by_segment":[...]}` |
| `dumbbell` | before -> after per segment (needs `compare`) | `{"rows": [{"label","a","b","n_a","n_b"}]}` |
| `hist` | distribution of one numeric column (`x` = the column) | `{"bins": [{"lo","hi","n"}], "median","mean"}` |
| `scatter` | two numeric columns per segment or per row (sampled to 2,000) | `{"points": [[x,y,label]]}` |
| `table` | a small table on a slide | `{"columns","rows"}` (max 12 rows) |
| `number` | one or more big numbers | `{"items": [{"label","value","format","delta"?}]}` |

Every response also carries `"format"` (how to print values), `"source"`
(`"shipments_carriers, 22,600 rows, Feb 2 - Mar 29 2026"`) and `"fingerprint"` (hash of the
numbers). A saved chart whose stored fingerprint differs from the current one shows
"numbers changed since this was pinned" so a stale headline is noticed.

Drawing rules (fixed; `charts/render.js` implements them for every type, in two modes -
`screen` and `slide`, the latter with larger type, value labels on the marks since slides
have no hover, and always the light theme):

- One y-axis only; never dual axes. Bars at most 24 px thick with a 4 px rounded data end
  and a square base; lines 2 px; markers at least 8 px; a 2 px surface-coloured gap between
  touching fills; solid hairline gridlines; no chart borders, no 3-D, no pies.
- Nominal categories: every bar the same colour (series 1). With `highlight`, highlighted
  marks take the accent and all others the de-emphasis gray. Multiple series take the
  categorical colours in fixed order, at most 8, the rest folded into "Other".
- Rates are drawn with a thin reference line at the overall value when `reference` is set.
- Text always uses text colours, never series colours. A legend whenever there are two or
  more series; at most 4 direct labels.
- Colours come only from the palette in `css/tokens.css` (section 11).
- Each chart has a table twin (`charts/table.js`) and a tooltip on every mark.
## 11. Frontend

No build step. Plain ES modules under `app/static/`, served by FastAPI at `/` with
`Cache-Control: no-cache` (always fresh after an update). Libraries are vendored in
`app/static/vendor/` and nothing is ever fetched from the internet:

- `vendor/htm-preact.js` (htm 3.1.1 with Preact 10): `html, h, render, Component, createContext,
  useState, useEffect, useLayoutEffect, useRef, useMemo, useCallback, useReducer, useContext, useErrorBoundary`.
  Import these only through `js/lib.js`.
- `vendor/ag-grid-community.min.js` (AG Grid Community **34.3.1**, UMD, global `agGrid`,
  styles included). Type definitions for reference (do not vendor them):
  `/private/tmp/claude-501/-Users-<user>/fde52c42-0007-4223-9072-6061f53912d1/scratchpad/vendor-src/aggrid/package/dist/types/`.
  Check option and method names there instead of trusting memory.
- `vendor/echarts.min.js` (Apache ECharts **5.6.0**, global `echarts`).

### 11.1 Files

```
index.html              loads css + vendor scripts + js/main.js (type=module)
css/tokens.css          design tokens, light + dark
css/base.css            reset, type, layout primitives        css/ui.css      UI kit components
css/canvas.css css/grid.css css/charts.css css/data.css css/explore.css css/deck.css   one per area, owned by its builder
js/lib.js               Preact/htm re-exports + cx(), debounce(), uid(), clamp()
js/api.js               fetch wrapper                          js/store.js     app state + actions
js/format.js            number / date / duration formatting    js/shortcuts.js keyboard registry
js/main.js              boot, router, top bar, error boundary
js/ui/*.js              UI kit                                 js/grid.js      AG Grid wrapper
js/canvas.js            pipeline graph                         js/charts/*.js  chart renderer
js/query.js             useQuery(key, fetcher): abort, stale guard, keep previous data, small LRU
js/views/home.js        case list
js/views/data/*.js  js/views/explore/*.js  js/views/deck/*.js
js/tray.js  js/notes.js  js/timer.js  js/palette.js
dev/*.html              stand-alone demo pages (kit, canvas, grid, charts) for visual checks; not linked from the app
```

### 11.2 Conventions

- Routes (hash): `#/` case list; `#/c/<case>/data[/<node>]`, `#/c/<case>/explore[?s=<state>]`,
  `#/c/<case>/deck[/<slide>]`, `#/c/<case>/present[/<n>]`. Three views only; pinned charts
  live in a tray, there is no separate charts view. Reloading the page returns
  to exactly the same place; all durable UI state (selected node, explore setup, panel
  sizes, timer) is in the URL or in the case's `ui` doc, never only in memory.
- `api.js`: `api.get(path, opts)`, `api.post(path, body, opts)`, `api.patch`, `api.put`,
  `api.del`, `api.upload(path, files, onProgress)`. Adds `X-Auger: 1`. Throws
  `ApiError {message, hint, code, status}`. `api.latest(key, fn)` aborts the previous
  in-flight call with the same key (AbortController) and drops stale answers.
- `store.js`: one plain observable store. `store.get()`, `store.set(patch)`,
  `useStore(selector)`. Server state is replaced whole from every mutating response via
  `actions.applyState(resp)`; if any node is `pending` it fetches `state?wait=1` once.
  Actions (`actions.addStep(...)`, `actions.undo()`, ...) are the only code that calls
  mutating endpoints, and each shows a toast naming what happened with an **Undo** button.
- Never a blocking spinner. A request slower than 250 ms shows a thin progress bar at the
  top; the previous content stays on screen, dimmed. Errors are toasts with the server's
  message and hint; a failed action never closes the dialog that triggered it.
- Text that comes from data (column names, values) is always rendered as text, never as HTML.
- Every interactive element is reachable by keyboard, has a visible focus ring and an
  accessible name. Dialogs trap focus, close on Escape, and confirm on Cmd/Ctrl+Enter.
- Single-key shortcuts work only outside text fields and grid cells, never use keys the
  browser owns, and are printed on their buttons. Global (shown in a `?` cheat sheet):
  `1 2 3` views, `Cmd/Ctrl+K` command palette, `Cmd/Ctrl+Z` / `Shift+Cmd/Ctrl+Z` undo/redo,
  `N` notes, `P` pin, `R` rows behind a number, `/` search, `Esc` close the top layer.
  View keys are listed in section 12.

### 11.3 Look and feel

A calm, dense, professional tool: hairline borders, no heavy shadows, generous alignment,
13 px base size, system font (`system-ui, -apple-system, "Segoe UI", sans-serif`),
`font-variant-numeric: tabular-nums` in grids and tables only. Light and dark themes follow
the OS and can be switched (stored in `localStorage`, applied as `data-theme` on `<html>`).
Slides and exports are always light.

Tokens (CSS custom properties on `:root`; dark values under
`@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) {...} }` and again
under `:root[data-theme="dark"]`):

| token | light | dark |
|---|---|---|
| `--page` | `#f9f9f7` | `#0d0d0d` |
| `--surface` | `#fcfcfb` | `#1a1a19` |
| `--surface-2` (raised / hover) | `#f0efec` | `#262624` |
| `--ink` | `#0b0b0b` | `#f0efec` |
| `--ink-2` | `#52514e` | `#c3c2b7` |
| `--muted` | `#898781` | `#898781` |
| `--line` (hairline) | `#e1e0d9` | `#2c2c2a` |
| `--axis` | `#c3c2b7` | `#383835` |
| `--accent` (petrol teal, OKLCH hue 205; light = `--seq-500`, dark = series 1; 4.5:1 as text on page and surface) | `#067a84` | `#0d9ca8` |
| `--series-1..8` | `#068b96 #eb6834 #1baf7a #eda100 #e87ba4 #008300 #6250d6 #e34948` | `#0d9ca8 #d95926 #199e70 #c98500 #d55181 #0ca30c #9085e9 #e66767` |
| `--deemph` (gray for non-highlighted marks) | `#c3c2b7` | `#52514e` |
| `--seq-100..700` (teal ramp) | `#c4f0f5 #a5e5ec #82d9e3 #60ccd7 #38bdcb #08aebc #0d9ca8 #068b96 #067a84 #016972 #025961 #004a51 #033c41` (steps of 50) | same ramp, anchored dark |
| diverging | teal `--seq-*` <-> red `#e34948` family, midpoint `#f0efec` | midpoint `#383835` |
| `--good / --warn / --serious / --critical` | `#0ca30c #fab219 #ec835a #d03b3b` | same |

Status colours always come with an icon and a word. Series colours are used in the fixed
order above and never recycled past 8.

**Auger's own look** (`css/look.css`, loaded last; `js/ui/brand.js`; they win over the lines above).
The accent is a petrol teal, never a blue: it marks the one primary action, the focus ring and the
selection, nothing else. Primary buttons are `--seq-500` with white text, accent-coloured text is
`--seq-600` (light) / `--seq-250` (dark): 4.5:1 at least; marks are 3:1 at least
(`tests/verification/js/data-venn.test.mjs`). Shape, one rule each: what is pressed is round
(`--radius-ctl`: buttons, segmented switches, chips, badges), what is typed in is `--radius`,
surfaces are `--radius-lg` with a hairline, a node of the graph is a capsule (`--node-radius`) with a
round port, and the selected node has an ink outline with the accent only in its port. Labels over
fields and groups, column heads of lists and counts are set in the monospace face, uppercase and
tracked out. The mark is an auger bit seen from the side (one stroke that narrows to the point,
`MARK_PATH`), drawn in the accent without a box; the name next to it is "AUGER" in the monospace face.
The join type is picked from a row of Venn buttons (`js/views/data/venn.js`, `venn-logic.js`): two
circles with the kept region filled; anti = the left crescent, semi = the overlap, both with the right
circle dashed (nothing of the right table comes along); cross = a grid; as-of is a switch at the end of
the row (a clock with an arrow back) that sets the last key's operator. The formal name is the
button's `aria-label` and tooltip; under each picture stands the number of rows that type would give.

### 11.4 Foundation pieces other builders rely on

- **Dialogs and menus** use the native `<dialog>` element (`showModal()`; focus trap and
  Escape for free) and the `popover` attribute. No hand-rolled focus traps.
- **`useQuery(key, fetcher, {keep: true})`** returns `{data, error, loading, stale}`; it
  aborts the superseded request, ignores late answers, keeps the previous data on screen
  while loading (callers dim it), and caches the last 100 results. Keys include the node's
  `hash`, so nothing stale can land after a change.
- **Timing**: feedback within 100 ms for every click (optimistic where safe: selection,
  chips, cell edits, switches, renames); a 2 px progress line on the affected panel after
  150 ms; "Still working... [Cancel]" after 2 s; typing debounced 250 ms.
- **Status line**: one `aria-live="polite"` line in the status bar doubles as the visible
  confirmation of every action ("Added step: removed extra spaces in carrier. 418 cells changed.").
- **Lost contact**: if the server stops answering, a banner says "Lost contact with the app.
  Everything up to HH:MM:SS is saved. Trying again... If this lasts, run `docker start auger`."
  Screens stay readable; editing pauses; it clears itself when the server is back.

### 11.5 Grid (`js/grid.js`, AG Grid Community, infinite row model)

`createGrid(el, opts)` where `opts` = `{columns, rowCount, fetchRows({offset, limit, sort}) -> Promise<{rows, total, matched}>,
onEditCell({rid, col, text}) -> Promise, onSelectColumn(name), onCellMenu(event, {rid, col, value}),
onSortChange(sort), profile}`; returns `{setColumns, setProfile, refresh(), reset(), getSelection(), destroy()}`.
The data source is injected, so the grid has no knowledge of the API.

- `colId` = `c<index>`, `headerName` = the display name (never the raw name as a field path).
  `getRowId` = `__rid`. Every formatter, class rule and getter guards `data === undefined`
  (rows not loaded yet). `cacheBlockSize: 200`, `maxBlocksInCache: 20`, `blockLoadDebounceMillis: 80`.
- After a step, undo or view-filter change: `refresh()` = `refreshInfiniteCache()` (old rows
  stay until new ones land). A new node or column set: `reset()` (new datasource).
- Editing: plain-text editors; the grid shows the typed value at once, calls `onEditCell`,
  and restores the old value with the server's message if it is refused. Verify whether
  `readOnlyEdit` + `onCellEditRequest` works with the infinite model in 34.3.1; otherwise
  use normal editing with `onCellValueChanged` and revert on failure.
- Display: numbers right-aligned through a cached `Intl.NumberFormat`; id-like whole numbers
  without thousands separators; dates printed from the ISO text (never `new Date("2026-03-01")`,
  which shifts a day in US time zones); blanks as a faint "blank"; leading/trailing spaces
  drawn as a visible dot; cells changed by hand carry a corner mark.
- Header (via `headerComponentParams.innerHeaderComponent`, keeping the grid's own sorting
  and keyboard handling): type glyph, name, a 2 px "filled" bar and a 64x14 inline-SVG mini
  chart (12 bins for numbers and dates; top 5 + rest for text) from the profile.
- No AG Grid filter popups, no enterprise features. Sorting is server-side through
  `fetchRows`. Own cell context menu, own footer.
- Theme through `agGrid.themeQuartz.withParams(...)` fed from the CSS tokens; switches with
  the app theme.

### 11.6 Pipeline canvas (`js/canvas.js`, `js/canvas-layout.js`)

`<PipelineCanvas nodes edges ghostEdges selected onSelect onOpen onMove onAction onGhost />`.
Edges are SVG paths under absolutely positioned HTML cards, both inside one element
transformed with `translate(tx, ty) scale(k)`.

- Card 184x56: kind icon + colour stripe, name (F2 or double-click renames in place),
  "24,070 rows · 15 columns", badges (issues count, star = the table Explore opens,
  "rows grew" after a join that multiplied rows). States: ready; refreshing (old numbers
  stay, a thin progress line); broken (red sentence + Fix); waiting ("Waiting on shipments").
- Layout (pure function, unit-tested with `node --test`): rank = 0 for files, else
  1 + max(rank of inputs); order within a rank by 4 barycenter sweeps;
  x = 40 + rank * 264, y = 40 + index * 80. Saved positions win; "Tidy" clears them.
- Edges: `M x1,y1 C x1+d,y1 x2-d,y2 x2,y2` with d = max(40, |x2-x1|/2); a join's two
  inputs dock at 1/3 and 2/3 of the card height; a transparent 12 px twin path takes
  hover/clicks. Selecting a node tints its ancestors. Ghost edges (suggested joins) are
  dashed, labelled "carrier = Carrier Name · 98% found", and open the join sheet on click.
- Wheel pans; Ctrl/Cmd + wheel (pinch) zooms about the cursor, k in [0.3, 2]; drag with
  pointer capture and a 4 px threshold, writing transforms directly while dragging and
  committing on release; "Fit" button and key `0`.
- Keyboard: roving tabindex across cards; arrows move to the nearest card in that
  direction; Enter focuses the grid; Delete asks only when other tables depend on it.
- "Pick the other table" mode (for Join / Stack): candidates pulse, tables built from the
  current one are disabled with the reason, Escape cancels.

### 11.7 Charts in the browser (`js/charts/`)

- `specToOption(spec, data, tokens, mode)` is a pure function per chart type (section 9)
  returning an ECharts option; `tokens` are read from the CSS custom properties, so
  re-theming is "call it again" (ECharts 5 cannot re-theme a live chart).
- `<EChart option onPick />` wrapper: init once with `{useCoarsePointer: true}` (wider click
  targets on thin bars), `setOption(option, {notMerge: true})`, `ResizeObserver` -> `resize()`,
  `dispose()` on unmount, mount only when visible. Each data item carries its raw key and
  ready-made filter; never drill by label text.
- `renderPng(spec, data, {width, height})` draws on a separate off-screen instance with the
  light tokens, `animation: false`, after `document.fonts.ready`, and returns
  `getDataURL({type: 'png', pixelRatio: 3, backgroundColor: '#ffffff'})`, then disposes.
  Never export the on-screen chart.
- **Slide form** (`mode: 'slide'`): no title, legend, tooltip or toolbox inside the image
  (the slide carries the headline; lines are named at their end; the measure is named once,
  top-left); horizontal bars largest first (natural order for time and bands); top 7 +
  "Other (12 lanes)" in gray, the highlighted segment always pulled out of Other; a value
  on every bar and then no value axis or gridlines; lines label first, last and the change
  point, at most four lines, the rest-of-data line dashed and labelled; segments under 30
  rows drawn hollow with "n = 12"; one optional note anchored to a data point; text at
  least 12 pt (px = pt x 1.333). Chart slots are 5:3 (768x461 px; half width 568x341).
- `ChartTable` renders the table twin of any spec + data.

## 12. Views and behaviour

> **Partly retired (2026-11-18).** Of the three views below only Data remains, and it is now the one screen of an EDA
> described in sections 23 to 25 (Flow, Map, the table at the bottom). Explore (12.3), the deck (12.4), the pinned tray,
> the ask, the notes drawer and the phase clock are gone from the page.

Three views - **1 Data**, **2 Explore**, **3 Deck** - plus Home (case list), the pinned
tray, the Notes drawer, the phase clock and the command palette.

### 12.1 Frame

- **Top bar** (44 px): case name (menu: rename, export, all cases) · the **ask** (one
  editable line, placeholder "Type the question you were asked", stored in notes) · view
  tabs with their key · phase clock chip · Notes (N) · Undo / Redo · theme · `?`.
- **Status bar** (26 px): coach line on the left ("Next: 2 data issues still undecided");
  the live status line in the middle; right "Saved 10:42:07 · Cmd+Z undoes: <label>".
- **Home**: case cards (name, tables, rows, last opened), "Drop your spreadsheets anywhere
  to start a case. Nothing leaves this computer.", import a case
  zip. New cases are named by date and time.
- The whole window is a drop target on every view (overlay "Drop to add tables"); pasting
  cells copied from a spreadsheet outside a text field creates a table. No dialog on drop.

### 12.2 Data view

> Superseded by 23 to 25 (2026-11-18): the canvas strip and the right panel below are gone; the screen is the tables pane,
> the Flow or Map graph with the editor beside it, and the table at the bottom.

```
+- pipeline canvas strip (240 px; G folds it to a lineage breadcrumb) ---+- right panel 320 px -+
|  [shipments 24,070 !6]--+->[shipments_carriers *]                      | Issues 6 | Steps 3 | |
|  [carriers 4]-----------+     - - ghost edge: lanes                    | Column               |
|  action bar: Clean v  Join J  Stack A  Summarize S  Unpivot  SQL       |                      |
|              Explore E  ...                                            | (issue cards / step  |
+- shipments · One row = one shipment_id · 24,070 rows x 15 columns -----+  sentences / column  |
|  [Rows | Columns]  search /   "Showing 312 of 24,070 [Keep only these] |  profile)            |
|                                 [Remove these] [Clear]"   [+ Column]   |                      |
|  grid (type to edit; corner mark on hand-edited cells)                 |                      |
+- footer: 24,070 rows · units: Sum 151,220 · Average 6.3 · Min 1 · Max 40 ---------------------+
```

- **After a drop** (target: usable in under 2 s for typical files): each sheet becomes a
  table with the header row found, column types detected and extra spaces removed (both as
  visible automatic steps); the largest table is selected and starred; the Issues tab is
  open with keyboard focus on the first issue. A slow or broken file never holds up the others.
- **"One row = ..."** under the table name states the grain found by the checks
  ("one shipment_id", "one dc + date", or "nothing identifies a row; 36 rows repeat exactly").
- **Issues tab** (section 6): cards sorted by how much they matter; each card says what was
  found, how many rows, the effect on totals when known, and offers the fix (Enter),
  "Leave as is" (Shift+Enter) and "Show rows" (R). A fix that changes a total writes an
  assumption line in Notes ("Removed 374 cancelled rows, -1.6% of units"). Below: "Done
  automatically" listing the automatic steps.
- **Steps tab**: one sentence per step with an effect chip ("418 cells", "-312 rows",
  "+1 column"), an on/off switch, edit and delete. Clicking a step shows the data as it was
  after that step (banner "Showing the data after step 3 of 7 · Back to latest").
  Switching a step off and watching the numbers move is the live answer to "what did you assume?".
- **Column tab** (for the selected column): type with a change control, filled %, different
  values, min/max/typical, and the **value list** with counts and bars (searchable).
  Click a value = show only those rows; Alt-click = hide them; several = "Merge into...";
  double-click a value = rename it everywhere (a `map_values` step). Numbers and dates get a
  histogram; dragging across it selects a range.
- **One keep/remove gesture everywhere**: the value list, the header mini chart, a cell's
  right-click menu (Show only · Exclude · Change all like this · Copy) and Explore bars all
  create a temporary **view filter**, shown as the chip above the grid; "Keep only these" /
  "Remove these" turn it into a recorded `filter` step.
- **Hand edits**: type in a cell. Afterwards the status line offers "417 other rows say
  "RENO" in origin_dc. [Change them too]" (one `replace` step).
- **Rows | Columns** toggle: the Columns view lists every column with rename, type, filled %,
  different values, examples and hide - bulk clean-up in one place.
- **Column header menu**: Rename · Change type · Sort · Filter... · Find and replace... ·
  Clean text · Fill blanks · Split... · Add column after... · Remove.
- **Step forms** are generated from the server's step catalog (`GET /api/catalog`): each
  form shows "Will change 418 of 24,070 rows" with 5 before -> after examples from
  `steps/preview`; Enter applies; an error stays inside the form.
- **Join sheet** (J, or click a ghost edge): the sentence "Start from [shipments], add
  columns from [carriers], where [carrier] = [Carrier Name]" (+ add another pair); four
  cards: "Keep every shipments row" (default) · "Only rows found in both" · "Everything
  from both" · "shipments rows with no match"; Swap; checklist of columns to add; the live
  match report of section 7 with its warnings, near-miss offers ("Treat "Reno NV" and
  "Reno, NV" as the same") and the totals guard; first 20 result rows. Apply creates the
  table and selects it.
- **Stack sheet** (append): one row per output column with a dropdown per input, matched on
  normalized names; gaps read "blank for rows from lanes"; always adds `source_table`.
- **Summarize sheet** (group): group by (columns, dates with a grain) and numbers to compute
  (sum, average, count, different values, min, max, median, % of rows where), with a live
  result preview. **Unpivot** ("turn columns into rows") and **SQL** (a monospace box,
  Cmd/Ctrl+Enter runs, "Save as table") are simple dialogs.
- **Import settings** for a file table: the first 60 raw rows with the header row and the
  first / last data rows clickable, and the sheet picker.
- Keys: `G` fold canvas · `J` join · `A` stack · `S` summarize · `E` explore this table ·
  `Enter` apply the focused fix · `Shift+Enter` leave as is · `F2` rename · `Space` peek.

### 12.3 Explore view

> **Retired (2026-11-18).** The Explore view. The page no longer shows it: Auger does no analysis of its own and has no deck. The
> modules, routes and tests are still in `app/` and still pass; this section describes them as built, for whoever keeps
> or removes them. The screen is described in sections 23 to 25.

```
+ Looking at: [shipments_carriers * v] · status is Delivered [x] · All > carrier is Kestrel > origin_dc is Reno NV · 1,334 of 23,493 rows +
+- left rail 280 px --------+- main ----------------------------------------------------+- tray 200 px -+
| MEASURE                   | Late rate 47.2%   Solid · Holds   vs 6.2% elsewhere       | PINNED (3)    |
| (o) Late rate  ( ) Rows   | [Compare C] [Size it S] [Pin P] [Rows R] [How worked out I]| thumbnails    |
| [+ Measure M]             | trend (time column v, grain v) [Running total] [Gap]      |               |
| WHAT STANDS OUT           | "Late rate stepped up around Mar 9: 6.6% before, 12.4% since." |          |
| 1. sentence          [P]  +- dimension cards, most telling first (star) --------------+               |
| 2. ...                    | carrier *          | origin_dc         | service_level    |               |
| ROOT-CAUSE PATH           | Kestrel  #### 25%  | Reno NV  ### 27%  | Ground  # 13%    |               |
| All > Kestrel > Reno NV   | Summit   #    5%   | Dallas   #   7%   | Express # 11%    |               |
|  "4% of shipments, 31%    +- rows behind this number (R) ----------------------------+               |
|   of late ones"           |                                                           |               |
+---------------------------+-----------------------------------------------------------+---------------+
```

- Never empty: opening Explore on a table pre-selects measures (Rows, the sum of each
  number column, and "% of rows where" for yes/no columns), the time column with the most
  different values, and a grain giving 8-60 points.
- **Drill**: click a bar (the whole row is the target) to narrow to it; cards recompute in
  place and the clicked card folds into a path chip. Alt-click = everything except this.
  Ctrl/Cmd-click adds another value to the same chip. Dragging across the trend adds a date
  range chip. Backspace, the browser Back button and clicking a crumb all go up (each drill
  pushes the state into the URL). The headline number, the path and the Pin button never move.
- Cards are HTML (a button per segment with a CSS-width bar), ordered by how strongly the
  column separates the measure; bars sorted by impact by default (sort menu: impact, value,
  volume, name). A rate bar has a tick at the overall value and reads "48% · 9.6k of 20.1k";
  each bar carries its noise dot (solid / likely / could be noise / too few rows).
- **Population vs path**: conditions that define what counts at all ("status is Delivered")
  live in the population (scope) chips; drill conditions live in the path. "Everything
  else" always means the population minus the path.
- **Compare (C)**: this vs the rest, or before vs after a date (the trend's step, when one is
  found, is offered: "Compare before and after Mar 9"). Every card shows twin bars and the
  drivers of the gap; rates get the mix / like-for-like split (section 8).
- **Size it (S)**, **Pin (P)**, **Rows (R)**, **How this number was worked out (I)**, **Keep
  this number in Notes (K)**, **Measure (M)**, `X` exclude, `0` back to all.
- **Pin**: P opens a strip under the path - the written headline plus slide targets
  `[1 Answer] [2 Driver] [3 Size] [4 Plan] [5 Risks] [A Appendix] [T Tray only]`; Enter
  confirms. Default target: a comparison -> Driver, size-it -> Size, the first pin -> Answer,
  otherwise Driver. A taken chart slot adds a new slide after it; nothing is overwritten.
- Speed: one request returns the number, trend and every card; results are cached by
  (table hash, measure, population, path); hovering a bar for 120 ms fetches its drill
  ahead; the newest click wins and older queries are cancelled. Budget: 100 ms at 100k
  rows, 700 ms at 2M.

### 12.4 Deck view and present mode

> **Retired (2026-11-18).** The Deck view and present mode. The page no longer shows it: Auger does no analysis of its own and has no deck. The
> modules, routes and tests are still in `app/` and still pass; this section describes them as built, for whoever keeps
> or removes them. The screen is described in sections 23 to 25.

- Left: slide list in two groups, **Main** ("aim for 5") and **Appendix** (lettered A1...,
  built automatically); each thumbnail shows empty / drafted / backed by data. Centre: the
  16:9 slide editor. Right: the pinned tray (drag or click a pin into the slide's chart slot).
  Top: the **readout check** strip.
- A case starts with the five-slide skeleton (section 10) as ghost prompts that do not export.
- Slides use fixed layouts; text is edited in place; numbers inserted by the app are live
  chips. A changed number shows "says 61%, now 58% [Update]"; a flipped direction or a
  different top driver shows "story changed" and is never rewritten silently.
- **Present** (F): a 1280x720 stage scaled to the window on black. Next: Right, Down, Space,
  PageDown, Enter; back: Left, Up, PageUp; Home/End; digits + Enter jump; `G` grid of
  slides; `A` appendix list; `B` back to the last main slide; `D` chart <-> table; `E` open
  the chart's Explore state (B returns); `.` black screen; `F` full screen; Escape leaves
  full screen first, present mode second. Presenting works with the server stopped once
  the deck is on screen.
- **Export**: "PowerPoint" posts freshly rendered chart PNGs and downloads the file;
  "PDF" = the browser's print of the same stage (`@page 13.333in 7.5in`).

### 12.5 Notes, clock, palette

- **Notes drawer** (N): the ask; guesses / issue tree (free text); **assumptions** (rows:
  text, optional number + unit, where it comes from: prompt / data / my estimate) - added
  automatically by judgment fixes and size-it inputs, editable, usable by name in Size it;
  data issues (from applied fixes, editable); key numbers (kept with K); open questions.
  Text saves 300 ms after the last keystroke.
- **Phase clock**: presets 60 / 90 / 120 minutes; phases for 90: Read 0-5, Load and check
  5-15, Shape 15-25, Explore 25-55, Build 55-75, Check 75-85, Buffer 85-90. Starts at the
  first file drop (click to pause or shift); runs from a start time stored in the `ui` doc,
  so a reload cannot reset it. Nudges appear only in the coach line.
- **Command palette** (Cmd/Ctrl+K): at most 8 rows grouped Do · Go to · Find value · Recent;
  an empty query lists actions for the current selection. It understands plain words and
  jargon (join / merge / vlookup -> Join; union / append -> Stack; pivot / group by ->
  Summarize; unpivot / melt -> Turn columns into rows). Typing a data value ("reno") finds
  it; Enter drills Explore to it.

## 8. Explore (`app/explore.py`, `app/stats.py`)

> **Retired (2026-11-18).** Explore (segments, standouts, root cause). The page no longer shows it: Auger does no analysis of its own and has no deck. The
> modules, routes and tests are still in `app/` and still pass; this section describes them as built, for whoever keeps
> or removes them. The screen is described in sections 23 to 25.

The method is specified in full in `docs/design/root-cause-analytics.md` (measure model,
one-scan SQL, standout score, de-duplication, root-cause path, A-vs-B bridge, like-for-like
guard, time verdict, noise labels, size-it, hot spots, sentence templates). That document
is binding for `explore.py` except where this section says otherwise. The builder also
writes `docs/METHODS.md`: every formula as implemented, in plain words, kept matched to the code.

Amendments:

- Wording: the two parts of a rate change are called **mix** ("volume shifting between
  segments") and **like-for-like** ("the same segments performing differently"). Never
  "blend", "Simpson", "p-value", "significant", "standard error" in anything the user sees.
- Measures Explore can break down (anything else is a `UserError` suggesting "% of rows
  where"): `count`, `sum`, `avg`, `ratio` (parts must be `sum` or `count`), `share`.
  Each is two per-row parts: a (top) and b (bottom, absent for sums and counts). Rows where
  a part cannot be worked out are left out and counted (`left_out`, with the reason).
  A measure may carry `"better": "lower"|"higher"` (guessed from its name when absent:
  late, cost, damage, delay, exception, return, detention, error -> lower).
- Temporary tables are private to one DuckDB cursor; do the scan in one statement (CTE) or
  one cursor.
- Thresholds stay as in the design document; keep them as named constants at the top of
  `explore.py` so they can be tuned in one place.

`POST C/explore`

```json
{"node": "n6", "measure": {...}, "scope": Filter|null, "path": [Cond...],
 "time": {"col": "ship_date", "grain": "week"|null} | null,
 "dims": [Dim...] | null,
 "compare": null | {"kind": "rest"} | {"kind": "split", "col": "ship_date", "at": "2026-03-09"}
                 | {"kind": "filters", "a": Filter, "b": Filter, "a_label": "...", "b_label": "..."},
 "extra_measures": [Measure...]}
```

- `scope` = the population; `path` = the drill. Everything is computed on scope AND path;
  "everything else" for the path as a whole is scope AND NOT path (`here.rest`).
- `dims: null` = automatic: dimension-role columns, date parts (the chosen grain, day of
  week when the span is 4+ weeks), number columns in up to 5 clean bands; id-like columns,
  columns that restate the measure and twins are skipped as the design document says. At
  most 30 scanned.
- `time.grain: null` = pick the grain that gives 8-60 points.
- `extra_measures` (up to 2) only add series to the trend (for the "Running total" and
  "Gap" switches); they do not affect cards.

Response:

```json
{"measure": {"name", "format", "family": "sum"|"rate", "better", "words": "late shipments divided by delivered shipments"},
 "here":  {"value", "n", "a", "b", "left_out": {"rows", "why"}, "rest": {"value", "n", "a", "b"} | null,
           "noise": Noise | null, "guard": Guard | null},
 "trend": {"col", "grain", "points": [{"t", "value", "n", "a", "b", "partial": bool}],
           "extra": [{"name", "values": [...]}],
           "verdict": {"kind": "jump"|"rise"|"fall"|"one_off"|"none", "at"?: "2026-03-09", "before"?, "after"?, "sentence", "noise": Noise}} | null,
 "dims": [{"dim": Dim, "label": "carrier", "values": 5, "spread": 0.031, "star": true,
           "segments": [{"key", "label", "filter": Cond, "n", "a", "b", "value", "share",
                         "rest_value", "gap", "impact", "score", "noise": Noise,
                         "cmp": {"a_value", "b_value", "a_share", "b_share", "delta", "like_for_like", "mix", "contribution", "tag": "new"|"gone"|null} | null}],
           "other": {... same fields, folded tail ...} | null,
           "bridge": {"delta", "like_for_like", "mix", "volume": number|null} | null}],
 "standouts": [{"kind": "caution"|"time"|"segment"|"concentration"|"hot_spot"|"bright_spot"|"bands",
                "sentence", "why", "dim": Dim|null, "filter": Cond|[Cond]|null, "noise": Noise|null,
                "guard": Guard|null, "chart": {...chart spec ready to pin...}}],
 "path": {"steps": [{"filter": Cond, "label", "share_of_volume", "share_of_problem"}], "sentence"} | null,
 "compare": {"a": {"label", "value", "n", "a", "b"}, "b": {...}, "delta", "noise": Noise, "sentence",
             "per": "week"|"day"|null} | null,
 "pairs": [{"dims": [Dim, Dim], "sentence", "chart": {...heatmap spec...}}],
 "suggest": {"measures": [Measure...], "time_cols": [names], "split_at": "2026-03-09"|null},
 "rows": {"scope": 23493, "here": 1334},
 "ms": 41}
```

`Noise` = `{"label": "solid"|"likely"|"noise"|"few", "text": "Solid: 1,334 rows vs 22,159; worse in 3 of 3 weeks.", "evidence": {...}}`.
`Guard` = `{"label": "holds"|"partly"|"mostly_mix"|"reverses"|"cannot", "text": "..."}`.
Sums compared across periods of different length are shown per week (or per day under 14
days), and `compare.per` says so.

`POST C/explore/size` `{"node","measure","scope","path","benchmark": "rest"|"best_quarter"|{"target": 0.05}, "unit_cost": 12.5|null, "unit_name": "late shipment"}`
returns `{"gain", "gain_half", "per_week", "per_year"|null, "money": {"low","high","per_year"}|null, "days", "sentence", "math", "caveats": [...], "assumptions": [{"text","value","unit","source"}]}`.

Performance: the whole response in about 100 ms at 100k rows and under 1 s at 2M rows with
12 dimensions. Requests carry the header `X-Lane: explore`; a newer request on the same
lane cancels the older query (`Case.query(..., lane=...)`).

## 10. Deck (`app/deck.py`)

> **Retired (2026-11-18).** The deck and its PowerPoint export. The page no longer shows it: Auger does no analysis of its own and has no deck. The
> modules, routes and tests are still in `app/` and still pass; this section describes them as built, for whoever keeps
> or removes them. The screen is described in sections 23 to 25.

Design input in full: `docs/design/deck-and-story.md` (skeleton, headline templates,
geometry in inches, type sizes, slide form of charts, PPTX facts checked against
python-pptx 1.0.2, present mode, Q&A pack). It is binding for `deck.py` and the deck view
except where this section says otherwise.

Amendments:

- **Live numbers without chips**: a pin stores the `facts` its headline was written from
  (`[{"key","text","value"}]`) and a `fingerprint`. When current data gives different
  facts the slide shows "numbers changed: says 61%, now 58%" with [Update] (regenerates an
  unedited headline, otherwise just marks the differences); a flipped sign or a different
  top segment shows "story changed". Nothing is rewritten silently.
- No presenter window, no BroadcastChannel in the MVP: notes show in a toggleable strip
  (`S`) inside present mode. No automatic PPTX safety copies; export is on demand.
- Chart images are posted by the browser at export time (3x pixel ratio, 5:3 slots);
  the server never draws charts.

Documents (`C/docs/charts`, `C/docs/deck`):

```json
{"seq": 4, "charts": [{...chart spec of section 9..., "headline": "Kestrel out of Reno is late 47% of the time, 41 points above the rest",
                       "facts": [...], "fingerprint": "...", "explore": {...the explore request that produced it...},
                       "look": {"highlight": ["Kestrel Logistics"], "top": 7, "labels": "auto", "note": "", "order": "value"}}]}

{"seq": 7, "title": "Late deliveries",
 "slides": [{"id": "sl1", "group": "main", "role": "answer"|"driver"|"size"|"plan"|"risks"|"custom",
             "layout": "numbers"|"chart"|"two_charts"|"table"|"plan"|"two_columns",
             "kicker": "", "title": "", "edited": false,
             "tiles": [{"label","value","basis"}], "math": "", "bullets": [], "callout": {"number","text"},
             "charts": ["ch3"], "subheads": [], "strip": "",
             "plan": [{"action","owner","when","kpi"}],
             "left": {"head","items": [{"bold","text"}]}, "right": {"head","items": []},
             "table": {"columns": [], "rows": []}, "source": "auto", "notes": ""}]}
```

- A new case's deck is the five-slide skeleton: 1 Answer (`numbers`), 2 Driver (`chart`),
  3 Size (`numbers`), 4 Plan (`plan`, rows pre-labelled "Stop it now / Fix the cause /
  Keep it fixed"), 5 Risks and next steps (`two_columns`). Empty fields show ghost prompts
  in the editor and are not exported.
- `GET C/deck/auto` returns the appendix as slides in the same shape (`group: "appendix"`,
  ids `A1`...): A1 "Is it just noise?" (four plain checks + verdict for the Driver slide's
  chart), A2 "What did I assume?" (Notes assumptions, numeric ones with the size at -20% /
  +20%), A3 "What was wrong with the data, and what did I do?" (every step of every table in
  the lineage of the pinned charts: what was found, where, rows, what was done, effect), A4
  "What else did I check?" (every dimension Explore scored for the driver measure, its
  largest gap, why it is not the story), A5 "How is each number defined?" (each pinned
  measure in words, filters, dates, join match rates), A6 "With more time" (open questions,
  issues left as is, thin segments). Long tables continue on further pages.
- `GET C/deck/check` returns the readout check: `{"items": [{"level": "fix"|"note", "slide", "text"}]}`
  (headline empty / without a number / over 120 characters / reads like a label; more than
  three bullets; numbers changed; highlighted segment under 30 rows; no source; a plan row
  missing owner, date or KPI; more than 5 main slides; no assumptions listed).
- `POST C/deck/export.pptx {"images": {"<chart id>": "data:image/png;base64,..."}}` builds
  the file with python-pptx following the design document's PPTX facts (13.333 x 7.5 in =
  12192000 x 6858000 EMU, blank layout, explicit text boxes with zero insets and wrap on,
  Arial, native tables with banding off, pictures placed by width only, speaker notes with
  SAY / NUMBERS / ASSUMPTIONS / IF ASKED, document properties set). It reopens the saved file
  to verify it before sending it as `<case name>_<yyyymmdd_hhmm>.pptx`.
- `POST C/pin {"chart": {...spec...}, "explore": {...}, "slide": "sl2"|"tray"|"new:<role>"}`
  stores the chart, writes its headline + facts from the templates, and places it: an
  empty chart slot on the target slide is filled (and an unedited title replaced by the
  headline); a taken slot adds a new slide right after. Returns `{"chart", "deck", "slide"}`.

## 13. Additions to earlier sections

- `GET /api/catalog` -> `{"steps": [{"op", "label", "group", "synonyms": [...], "sentence",
  "fields": [{"name", "kind", "label", "options"?, "default"?, "families"?, "optional"?}]}], "nodes": [{"kind","label","synonyms"}]}`.
  Field kinds: `col`, `cols`, `text`, `longtext`, `number`, `bool`, `choice`, `filter`, `expr`,
  `map`, `list`, `type`, `names`, `sort`, `sets`. The frontend renders every step form
  from this; the same field kinds tell the server which params are column references.
- **Renames follow through**: when a `rename` step is added, every later step of that node
  and every param of downstream nodes and their steps that refers to the old name through
  a `col` / `cols` / `filter` / `sort` field is rewritten to the new name in the same
  commit. Free-SQL fields (`expr`, `sql`) are left alone; if they break, the node shows a
  plain error with a "use <new name> instead" fix.
- `GET C/nodes/{nid}/rows` also accepts `at=<step id>`: the data as it was after that step
  (built from the same step chain, truncated, cached by hash like any table).
- `Case.query(sql, params=None, lane=None)`: with a lane (`grid`, `profile`, `preview`,
  `join`, `explore`), a new call first interrupts the cursor still running an older call on
  the same lane (before waiting for the lock); the interrupted call ends with a quiet
  `Cancelled` error (HTTP 499, never shown to the user). Read endpoints take the lane from
  the `X-Lane` header.
- Join preview also returns `"totals": [{"column", "side", "before", "after"}]` for every
  number column whose total would change by more than 0.5% through the join, and when a
  side multiplies, the offer `"fix": {"label": "Add up carriers to one row per Carrier Name first", "group": {...group node params...}}`.
  A join node's status carries `"grew": true` when it has more rows than its left input (never for `how: "cross"`, where that is what was asked for).
- Mutating calls may send `X-Rev: <rev>`; if the case has moved on (another tab), the
  server answers 409 `{"error": {"code": "stale", ...}}` and the client reloads the state.
- `GET /api/selfcheck` -> `{"items": [{"name", "ok", "detail"}]}`: data folder writable,
  a round trip on a small table made in code, the time it took (current lines: 26, 27).

## 6. Reading files, types and checks (`app/readers.py`, `app/typeparse.py`, `app/infer.py`, `app/checks.py`, `app/ingest.py`)

Design input in full: `docs/design/messy-data-robustness.md` - it reports what was actually
run on this machine (DuckDB 1.5.6, python-calamine 0.9.1) and is binding for these modules
except for the amendments below.

Amendments:

- Hidden columns are `__rid` / `__ord` (section 1.3), not `_rid`. Raw sheets are kept as
  tables in the case's DuckDB file (no Parquet landing cache); the originals in `files/`
  are the truth and raw tables are re-read from them when missing.
- One name per column: the original header text is the column's name (made unique ignoring
  case, never empty, never starting with `__`). There is no separate field name; renames
  follow through (section 13).
- Blank words (`NA`, `N/A`, `#N/A`, `NULL`, `none`, `-`, `?`) become blank only in columns
  that end up as numbers, dates or yes/no. Text columns keep them; a note-level check
  offers to blank them.
- `charset-normalizer` is not used (it misreads Windows-1252); the encoding ladder is fixed:
  BOM, UTF-16 by NUL bytes, strict UTF-8, else Windows-1252, transcoded in Python.
- CSV is read with explicit settings only (`auto_detect=false`, own delimiter detection).
- Apple Numbers files (`.numbers`, told by their content; `numbers-parser` 4.22.2, MIT, loaded on first use) are read like workbooks: one entry per table in document order ("<sheet> - <table>" when a sheet holds several), cells as their values, empty tables listed without a raw table, a locked or damaged file a UserError.
- Hand edits are keyed by row id only (no old-value guard) in this version.
- Join keys are always compared as text; a join's `match` is `"exact"` or `"loose"` (trimmed,
  case-insensitive, punctuation and repeated spaces ignored, a trailing `.0` dropped).
  `match` replaces the earlier `ignore_case` flag.
- Time zones are detected and reported only. Merged header cells repeat across; merged body
  cells are left as read. Sheets split into several blocks load the largest block and warn.
- Only these things happen unasked at import, each as a visible, undoable automatic step:
  types set (`set_types`), spaces tidied (`text` / `clean`), and a totals row removed when
  both signals agree (`delete_rows`). Blank rows and columns are dropped while reading and
  counted in the receipt.

Module contracts (all take a DuckDB cursor and plain names, so they can be built and tested
without the rest of the app):

```python
# readers.py
def load_file(cur, path, original_name, table_for: Callable[[int], str]) -> list[dict]
    # one dict per sheet/table found: {"index", "name", "hidden", "table", "rows", "cols",
    #  "guess": {"header_row", "first_row", "last_row", "columns": [names]},
    #  "titles": [text...], "footnotes": [text...], "totals_rid": int | None,
    #  "receipt": {"rows_in_file", "title_rows", "header_rows", "data_rows", "totals_rows", "footnote_rows",
    #              "blank_rows_dropped", "blank_cols_dropped", "rejects": [{"line","text"}], "encoding", "delimiter", "sentence"}}
    # creates table_for(index) = raw table: c1..cN VARCHAR + __rid BIGINT (the row's position in the original, 1-based)
def load_text(cur, text, table) -> dict            # pasted cells (TSV/CSV) -> same dict for one table
def raw_rows(cur, table, limit=60) -> list[list]   # for the import settings dialog
def detect_layout(cur, table) -> dict              # the "guess" for a raw table (header scoring of the design document)

# typeparse.py - the ONE place that knows how text becomes a typed value
def parse_sql(col_sql: str, spec: dict) -> str     # SQL expression turning a VARCHAR expression into the target type (TypeSpec of 3.5, extended below)
def fits_sql(col_sql: str, spec: dict) -> str      # boolean SQL: this text is a clean instance of the spec (pattern-based, never TRY_CAST alone)

# infer.py
def infer_types(cur, source_sql, columns) -> dict  # {"types": {col: TypeSpec}, "tidy": [cols needing spaces tidied],
                                                   #  "notes": [{"col","kind","text",...}] (strays, two date orders, lost zeros, ...)}
# checks.py
def run_checks(cur, table, columns, *, roles=None, main_measure=None, raw=None) -> dict
    # {"grain": {"keys": [...]|None, "sentence", "repeats"}, "checks": [Check...]}   (shape below)
```

TypeSpec, extended: `{"to": family, "formats"?: [strptime...], "clean"?: bool, "percent"?: bool,
"decimal_comma"?: bool, "multipliers"?: bool (K / M suffixes), "blanks"?: [text...], "day_first"?: bool,
"excel_serial"?: bool, "id"?: true (keep as text because it is an identifier)}`. `steps.set_types`
compiles through `typeparse.parse_sql`.

Check (returned by `GET C/nodes/{nid}/checks` as `{"grain", "receipt", "read_this": [title and
footnote lines], "checks": [...], "dismissed": [ids]}`):

```json
{"id": "mixed_units:weight_uom", "kind": "mixed_units", "level": "red" | "amber" | "note",
 "title": "weight mixes two units",
 "says": "weight_uom has 2 values: kg (18,770 rows) and lb (5,300 rows). The numbers in weight are not comparable until converted.",
 "columns": ["weight", "weight_uom"], "rows": 5300,
 "impact": {"measure": "weight", "share": 0.22, "text": "22% of weight"} | null,
 "explained_by": {"col": "origin_dc", "values": ["Columbus OH"], "text": "all of them are origin_dc = Columbus OH"} | null,
 "examples": ["..."], "show": Filter,
 "fixes": [{"label": "Convert lb to kg", "step": {"op": "update", "params": {...}},
            "assumption": "Converted weight from lb to kg (x 0.4536) for origin_dc = Columbus OH"}]}
```

`level`: red = "changes your numbers", amber = "worth a look", note. Checks are sorted red
first, then by impact. Kinds: every row of the design document's checks table
(`mixed_units`, `exact_copies`, `repeated_key`, `spellings`, `stray_cells`, `totals_row`,
`far_out`, `negatives`, `blanks`, `out_of_scope`, `date_gaps`, `partial_period`, `date_order`,
`odd_dates`, `time_zones`, `lost_zeros`, `squashed_numbers`, `constant`, `empty`, `blank_words`).
Known unit conversions are prefilled (lb/kg, oz/g, mi/km, in/cm, ft/m, and "(N units)" patterns
such as "cartons (10 units)" -> x N); otherwise the fix opens the update form prefilled
with the condition. "Leave as is" stores the check id in the `ui` doc (`dismissed`) and may
write an assumption line.

## 14. Later additions (they win over earlier sections)

Files and import

- `POST C/files` and `POST C/paste` return the state plus `"added": [node ids]`,
  `"notes": [plain sentences worth showing once]` and `"failed": [{"name","message"}]`.
  One file that cannot be read never holds up the others. One undoable commit per drop.
- A file's registry entry keeps what the reader found, per sheet:
  `{"id","name","size","sha256","sheets":[{"index","name","rows","cols","hidden","guess",
  "titles","footnotes","totals_rid","receipt"}]}`.
- `POST C/nodes/{nid}/layout {"sheet"?,"header_row"?,"first_row"?,"last_row"?}` -> state.
  Re-reads the column names for the new layout, replaces the source node's params and
  regenerates its automatic steps (steps still flagged `auto` are replaced; steps the user
  added or edited stay) in one undoable commit. Editing a step clears its `auto` flag.
- A missing raw table is re-read from `files/` on demand, so a case always rebuilds from
  its originals (after `db.duckdb` was deleted, or after importing a case zip).

Reading a table

- `GET C/nodes/{nid}/rows` also returns `"edited": {rid: [column names]}` for the rows of
  the page that carry hand edits. `limit` is capped at 1,000.
- `GET C/nodes/{nid}/aggregates?col=&filter=&q=` -> the footer line for one column:
  `{"filled","distinct"}` plus `{"sum","avg","min","max"}` for numbers.
- `GET C/nodes/{nid}/similar?col=&value=` -> `{"rows": n}` other rows holding exactly this
  value in this column (the "Change them too" offer after a hand edit).
- `GET C/nodes/{nid}/profile` also carries `"grain"` and `"widths"`.
- `POST C/nodes/{nid}/checks/{check_id}/dismiss` and `.../restore` -> `{"dismissed": [ids]}`
  (kept in the `ui` document under `"dismissed": {nid: [ids]}`).
- `GET C/checks/summary` -> `{"nodes": {nid: {"red","amber","note"}}}` undismissed checks per
  table, for the badges on the canvas (time-boxed; tables not reached are left out).
- `GET C/search?q=&limit=8` -> `{"hits": [{"node","table","col","value","rows"}]}`: a typed value
  found in the label-like columns of any table (for the command palette; time-boxed).
- `GET C/nodes/{nid}/steps/effects` entries may carry `"lost": {column: n}`: filled cells
  that a `set_types` step turned blank.

Combining

- Join params and `POST C/join/preview` use `"match": "exact"|"loose"` (never
  `ignore_case`); preview accepts `"take"` and also returns `"match_gain"`, `"totals"`,
  `"fix"` and `"sample"` (first 20 result rows, built by the real node compiler).
- `GET C/join/suggestions` -> `{"edges": [{"from","to","on":[{"left","right"}],"score","label"}]}`:
  the best key suggestion for each pair of tables not yet connected (score above 0.6, at
  most 6): the dashed "suggested join" edges on the canvas.
- `POST C/nodes/preview {"kind","inputs","params"}` -> `{"ok","error"?,"columns","rows","total"}`:
  the first 20 rows of a table that does not exist yet (Stack, Summarize, Unpivot, SQL).
- `GET C/nodes/{nid}/export` accepts `filter=`.

Charts, pins and the deck

- `POST C/pin` targets: a slide id, `"tray"`, `"new:<role>"` or `"appendix"`.
- `GET C/charts/status` -> `{"charts": {id: {"status": "ok"|"numbers_changed"|"story_changed"|"broken",
  "was": [facts], "now": [facts], "message"}}}` for every pinned chart: what its headline
  was written from against what the data says now.
- `POST C/charts/{id}/refresh` -> `{"chart"}`: stores the current facts and fingerprint and
  rewrites the headline when the user has not edited it.
- `DELETE C/charts/{id}` -> `{"charts","deck"}`: removes a pin, also from the slides using it.
- `GET C/deck/view` -> `{"deck", "appendix": [slides], "boxes": {slide id: [box...]},
  "check": {"items": [...]}, "charts": {...as charts/status...}}`: everything the Deck view
  and present mode need in one call. Boxes come from `pptx_export.slide_boxes` (inches on a
  13.333 x 7.5 slide), so screen, PDF and PowerPoint share one geometry.
- `POST C/deck/boxes {"slide": {...}}` -> `{"boxes": [...], "warnings": [...]}` for a slide
  being edited.

## 15. Operations (they win over earlier sections)

The app applies what the user asks for and says nothing more: no findings, no suggestions.
Every operation below is an ordinary step or kind of table with an ordinary form, drawn from
`GET /api/catalog`. Code: `app/ops_base.py` (shared), `app/ops_window.py` (15.1),
`app/ops_values.py` (15.2), `app/ops_tables.py` (15.3); tests: `tests/verification/ops/`.

Shared settings: `by` = `[column...]`, optional, "within groups" (blank cells are one group);
`order` = `[{"col", "dir"}]`, optional, the order the rows are walked in (the table's own
order when left out, and always the tie-break); `name` = the new column's name, optional: a
made-up name (`<col>_rank`, numbered when taken) when left out, a column of that name is
replaced. Unless said otherwise a step adds one column right after `col`, a blank cell gives
a blank result, and percentages are 0 to 100.

### 15.1 Steps along the rows and against the group

| op | params | meaning |
|---|---|---|
| `running` | `col` (number), `fn: "sum"\|"avg"\|"count"\|"min"\|"max"\|"pct"`, `by`, `order`, `name` | total, average, count, lowest or highest so far; `pct` = the running total as a % of the group's total (blank when that is 0) |
| `number_rows` | `by`, `order`, `name` | 1, 2, 3 ... down the rows, starting again in every group; the column goes last |
| `moving` | `col` (number), `fn: "avg"\|"sum"`, `n`, `by`, `order`, `name` | over the last `n` rows; blank until `n` rows are there |
| `shift` | `col`, `fn: "prev"\|"next"`, `n` = 1, `by`, `order`, `name` | the value `n` rows back or ahead |
| `change` | `col` (number), `fn: "amount"\|"percent"`, `n` = 1, `by`, `order`, `name` | against the row `n` back; a % against 0 is blank |
| `rank` | `col`, `dir: "desc"\|"asc"`, `ties: "share"\|"dense"\|"row"`, `by`, `name` | 1 = largest (or smallest); ties share a rank and skip, share without gaps, or go by row |
| `top_rows` | `col`, `n`, `which: "top"\|"bottom"`, `by` | keeps the `n` largest or smallest rows (per group); ties: the earlier row |
| `share` | `col` (number), `fn: "percent"\|"diff"`, `by`, `name` | % of the (group's) total, or the value minus the (group's) average |
| `scale` | `col` (number), `how: "range"\|"spread"`, `by`, `name` | 0 to 1 between lowest and highest, or (value - average) / spread |
| `flag_unusual` | `col` (number), `how: "spread"\|"fence"`, `k` = 3, `by`, `name` | true / false: more than `k` spreads from the average, or beyond 1.5 middle-half widths outside the quarter points |
| `sample` | `how: "rows"\|"percent"`, `n`, `seed` = 1, `by` | keeps `n` rows or `n`% (of each group); the same rows every time for a seed |
| `keep_frequent` | `col`, `n` | keeps the rows whose value is among the `n` most common |
| `fill` | `col`, `mode: "value"\|"down"\|"up"\|"avg"\|"median"\|"common"`, `value`, `by` | `by` fills from the cell's own group |

### 15.2 Steps that work on the row itself

| op | params | meaning |
|---|---|---|
| `bands` | `col` (number), `how: "width"\|"count"\|"edges"`, `n` = 4, `edges: [numbers]`, `name` | a text label per band: `n` bands of equal width, `n` of equal row count, or cut at typed edges |
| `date_part` | `col` (date), `part: "year"\|"quarter"\|"month"\|"month_name"\|"week"\|"weekday"\|"day"\|"week_start"\|"month_start"\|"quarter_start"`, `name` | weeks start on Monday |
| `date_diff` | `col` (date), `against: "column"\|"date"`, `to` (date column) or `date` (typed), `unit: "days"\|"weeks"\|"months"`, `name` | from `col` to the other date; months are whole months |
| `if_else` | `name`, `where1`, `then1`, `where2`?, `then2`?, `where3`?, `then3`?, `otherwise`? | the first condition (a Filter) that holds gives the value; numbers when every value typed is a number |
| `round` | `col` (number), `fn: "round"\|"floor"\|"ceil"\|"abs"`, `places` = 0, `multiple`?, `name`? | no `name`: the column itself is changed |
| `clip` | `col` (number), `low`?, `high`?, `name`? | holds values between the limits; no `name`: in place |
| `extract` | `col`, `part: "before"\|"after"\|"between"`, `find`, `end`?, `name` | the text around the first place the marker stands |
| `text_flag` | `col`, `how: "contains"\|"starts"\|"ends"`, `find`, `case_sensitive` = false, `name` | true / false |
| `text_length` | `col`, `name` | number of characters |
| `pad` | `col`, `width`, `with` = "0", `side: "left"\|"right"`, `name`? | no `name`: in place |
| `across` | `cols`, `fn: "sum"\|"avg"\|"min"\|"max"\|"count"\|"first"`, `name` | row by row over several columns, blanks skipped; `first` = the first filled value |

### 15.3 Kinds of table

| kind | params | result |
|---|---|---|
| `pivot` | `rows: [Dim...]`, `columns: Dim`, `value: AggPart`, `more: [{"name"?, ...AggPart}]`, `show: "value"\|"row"\|"col"\|"all"`, `total_row: bool`, `total_col: bool` | one row per combination of `rows`, one column per value of `columns` (per number when `more` is used: `<value> - <number>`); `show` turns totals and counts into a % of the row, the column or everything; totals are worked out from the rows, not from the cells |
| `describe` | `columns: [names]\|null` | one row per column: `column`, `type`, `filled`, `blank`, `different values`, `lowest`, `highest`, `average`, `lower quarter`, `median`, `upper quarter`, `most common` |
| `relate` | `columns: [number columns]\|null` (at most 30) | one row per pair: `column a`, `column b`, `strength` (-1 to 1), `rows`; strongest first |
| `count_values` | `columns: [names]` (1+) | one row per value (per combination): the columns, `rows`, `% of rows`, `running %`; most common first |
| `transpose` | `names: column\|null` | rows become columns (up to 200 rows), named after `names` or `Row 1`, `Row 2` ... |
| `explode` | `col`, `by` = "," | one row per item of a cell that holds a list |

Default names: `<input>_described`, `_relationships`, `_counts`, `_transposed`, `<input>_by_<col>`.

### 15.4 Catalog, previews and what the old fixes became

- `GET /api/catalog` -> `{"groups", "steps", "nodes"}`; every entry is `{"op"|"kind", "label",
  "group", "synonyms", "sentence", "fields", "by_hand"?}`. Labels are one to three words, the
  sentence is a tooltip of a handful of words, field and option labels a word or two.
  Field: `{"name", "kind", "label", "options"?, "default"?, "families"?, "optional"?, "when"?,
  "keys"?, "new_column"?, "input"?, "bands"?, "numbers"?}` (`when: {field: value}` = shown and
  needed only while that choice is made). Kinds: those of section 13 plus `edits`, `pairs`,
  `dims`, `dim`, `aggs`, `agg`, `sql`, `colmap`.
- A step is previewed with `POST C/nodes/{nid}/steps/preview {"op", "params", "step_id"?}` ->
  `{"ok", "error"?, "rows_before", "rows_after", "columns", "sample", "changed", "examples"}`;
  a table with `POST C/nodes/preview {"kind", "inputs", "params"}` -> `{"ok", "error"?,
  "columns", "rows", "total"}`. Nothing is saved by either.
- A step's sentence (the Steps list, undo label) is a verb, the column names and at most
  about eight more words.
- What the issue finder used to offer is done by hand with: `dedupe` (exact copies: no
  `keys`), `map_values` (merge spellings; the values and their counts come from
  `GET C/nodes/{nid}/values?col=`), `update` with `where` (convert units by a condition),
  `delete_rows` or `filter` (a totals row), `set_types`, `fill`, `text`.

### 15.5 Summarize, Pivot and reshape options (`app/measures.py`, `app/dims.py`, `app/ops_reshape.py`, `app/ops_tables.py`)

Everything here is additive: params saved before it read as before.

**Numbers** (AggPart, 2.3) - offered wherever a number is picked: kinds `group` and `pivot`, the pivot board, a chart's measure.

| `agg` | extra key | gives |
|---|---|---|
| `stddev`, `var` | | spread and variance of a sample (n - 1); blank for fewer than two numbers |
| `first`, `last` | | the first / last filled cell in the order of the table |
| `mode` | | the most common filled value; of several, the lowest |
| `list`, `list_distinct` | `sep` = ", " | the filled values as text, in table order / each once in order of value |
| `pct` | `p`: 0 to 100 | the value `p` percent of the rows stay under (on a line between neighbours); `p90` stays |
| `product` | | the numbers multiplied |
| `wavg` | `weight`: number column | sum(col x weight) / sum(weight) over the rows where both are filled |
| `at_max`, `at_min` | `by`: column | the cell of `col` in the row with the highest / lowest `by` (the first such row; blank when that cell is) |
| `corr`, `slope` | `with`: number column | how `col` moves with it (-1 to 1); `col` per one more of it. Blank for one point or no change |

`sum avg median p90 stddev var pct product wavg corr slope` need a number column. Every AggPart takes `where` (a count or a
total where a condition holds). A result that is no number (`list`, or `first` / `last` / `mode` / `at_*` of text) is fine in
a table and refused as a chart measure. Default names: "Spread of cost", "25th percentile cost", "Average cost weighted by
weight", "carrier at highest cost" ... `first`, `last`, `list`, `at_*` read the hidden `__ord`.

**Grains** (Dim, 2.2): `datehour`, `minute`, `second` = the date-time cut off there (a date-time; `hour` stays the hour of
the day, 0-23). Column names `<col>_datehour` ...; labels "Jan 5, 2026 08:15".

**Kind `group`** - more params:

- `aggs` may be empty when `each` is not.
- `each: [agg...]`, `each_of: "numbers" | "all" | "cols"`, `each_cols: [names]`: one number per column that fits, per agg
  (aggs without an extra key). `numbers`: the number columns; `all`: every column, an agg that needs numbers skips the
  others; `cols`: the named ones, which must fit. Columns grouped by are left out. Names as for an AggPart, numbered when taken.
- `subtotals: bool`: a total row after each level of `by` and one for everything (one `GROUP BY ROLLUP`, so totals come from
  the rows). The group columns become text; the cell of the totalled level says `Total`, the cells to its right are blank.
  Total rows have a `__rid` that starts with `total:`; the other rows keep theirs.
- `gaps: bool`: every combination of the values of the group columns gets a row. A column's values are the ones it holds;
  for a date grain (day ... year, datehour, minute, second) also every period between the first and the last, for `dow` all
  seven, for `hour` all 24, for `bins` every range. A group without rows shows 0 for `sum`, `count`, `count_distinct` and
  blank otherwise. More than 200,000 rows is refused.

**Kind `pivot`** - `only: [value...] | null`: exactly these values of `columns` get a column, in this order, whether the table
holds them or not (values as text or numbers, read as what the column holds; "" or "(blank)" = blank). Total row, total column
and percentages are then of the columns shown.

**Kind `explode`** - `how: "text" | "json"` (`json`: the cell is a JSON list, or the column a list column; items come out as
text, a list or group inside as its JSON; a cell that is no list keeps its row as it is) and `position: bool` (a column
`<col>_item` after the column numbers the items of each cell from 1).

**Step `json_fields`** - `{"col", "fields": {path: new name | ""}, "prefix"?, "sep": "_"}`: values inside a JSON cell (or a
struct / list / map column) as text columns after `col`. A path is keys joined by dots and list positions from 1 in square
brackets (`dims.w`, `parts[1]`, `[2]`); a key with a dot in it goes in double quotes; a path that starts with `$` is JSONPath
as it is. A name left empty is made up: `prefix` + the path's parts joined by `sep`. Text that is not JSON gives blanks.
POST `C/nodes/{nid}/json_keys` `{"col", "at"?}` -> `{"col", "rows", "keys": [{"path", "kind": "value" | "group" | "list",
"rows", "items"?}]}`: the paths found in the first 1,000 filled cells (nested keys, list positions up to 20; 500 at most).

**Catalog**: an `aggs` / `agg` field's `numbers` options may carry `families` and `fields` (the extra keys above, as fields);
the field carries `where` (the label of the condition a number can take). A `dims` / `dim` field carries `grains`.

### 15.6 Calculate: windows, dates, arithmetic, if / else (`app/ops_window.py`, `app/ops_dates.py`, `app/ops_math.py`)

Options added to the steps of 15.1 and 15.2, and five new steps. A recipe saved before them reads
as it did: every new param has the old behaviour as its default. Tests: `tests/verification/parity/test_calc_*.py`.

| op | new params | meaning |
|---|---|---|
| `moving` | `fn` also `"min"\|"max"\|"count"\|"median"\|"spread"`; `span: "rows"\|"time"` = rows; `unit: "minutes"\|"hours"\|"days"\|"weeks"\|"months"` = days (with `span: "time"`); `centre` = false; `partial` = false | `span: "time"`: over the last `n` units of time along the one date column of `order`; the span ends at the row's moment and leaves out the moment exactly one span earlier (7 days on daily rows are 7 rows); rows of the same moment are all in; a row with a blank date gets a blank. `centre`: the row sits in the middle (`n // 2` rows before it, `(n - 1) // 2` after; half the span each side). `partial`: a value from what there is, where the `n` rows (the whole span) are not there yet |
| `shift` | `fn` also `"first"\|"last"\|"nth"` | the value of the group's first, last or `n`-th row in the order given, on every row of the group |
| `rank` | `ties` also `"percent"\|"cumulative"\|"groups"`; `n` = 4 (with `groups`) | 0 to 100 from the first to the last row; the % of rows at or before this one; the rows dealt into `n` equal groups numbered from 1 |
| `running` | `fn` also `"median"\|"product"\|"distinct"` | `distinct` = how many different values so far |
| `share` | `fn` also `"sum"\|"avg"\|"count"\|"min"\|"max"\|"median"` | that number about the whole group, next to every one of its rows (`<col>_group_total` ...) |
| `date_part` | `part` also `"weekday_number"` (Monday = 1), `"day_of_year"`, `"hour"`, `"minute"`, `"date"` (the day of a date & time), `"hour_start"`, `"year_start"`, `"week_end"` (Sunday), `"month_end"`, `"quarter_end"`, `"year_end"`, `"unix"` (seconds since 1970) | |
| `date_diff` | `against` also `"today"`; `unit` also `"years"` (whole years: twelve whole months), `"hours"`, `"minutes"`, `"seconds"` (these three keep the time of day, with decimals) | today = the day the table is worked out, on the clock of the machine that runs Auger; the day is part of the table's hash, so it is worked out again on the next day |
| `date_add` | `col` (date), `amount: "number"\|"column"`, `n` (typed, may be negative) or `other` (number column), `unit: "seconds"\|"minutes"\|"hours"\|"days"\|"weeks"\|"months"\|"years"` = days, `name`? | the date moved on; a date stays a date for whole days, weeks, months, years, and becomes a date & time otherwise; months and years take whole numbers and stop at the end of a shorter month; a typed `n` that moves further than 2^63 microseconds (about 292,000 years) is refused, a row that lands outside the calendar fails the step in words; made-up name `<col>_plus` |
| `date_text` | `col` (date), `format: "iso"\|"dmy"\|"mdy"\|"long"\|"us"\|"eu"\|"month"\|"month_long"\|"year_month"\|"quarter"\|"week"\|"weekday"\|"time"\|"date_time"\|"custom"` = iso, `pattern` (with `custom`: % codes, `%d/%m/%Y`), `name`? | the date written as text; `<col>_text` |
| `time_zone` | `col` (date & time), `from` = `"UTC"`, `to` = `"America/New_York"` (names of the time zone database, the 55 of `ops_dates.ZONES`), `name`? | the clock time of `from` as the clock time of `to`, summer time included |
| `math` | `col` (number), `fn: "plus"\|"minus"\|"times"\|"divide"\|"remainder"\|"power"\|"sqrt"\|"ln"\|"log10"\|"exp"\|"sign"\|"negate"\|"convert"`, `with: "number"\|"column"`, `n` or `other` (for the first six), `units` (with `convert`: `"km_miles"`, `"kg_lb"`, `"c_f"` ... both ways, `ops_math.CONVERSIONS`), `name`? | blank where there is no answer (division by 0, root or log of a negative number, a number too large); `<col>_plus` ... |
| `random` | `how: "unit"\|"whole"\|"bell"`, `low` = 1, `high` = 100 (whole), `mean` = 0, `spread` = 1 (bell), `seed` = 1, `name`? | a number per row made from the row's identity and the seed: the same every time, whatever is sorted or filtered; column `random` |
| `if_else` | `name`, `cases: [{"where": Filter, "then": Result}]` (up to 50), `otherwise`?: Result | Result = a typed value, `{"col": column}` or `{"expr": SQL}`. The column holds numbers when every result is a number, dates or yes / no when the picked columns are and the typed values read as such, else text. `where1` .. `then3` of an older recipe are read when `cases` is not there |

TypeSpec (section 6) also takes `"unix": "s" | "ms"` for `date` and `datetime`: a count of seconds or
milliseconds since 1970-01-01 00:00 UTC is read as that UTC clock time (1900 to 2100), next to the
date formats. Field kinds `cases` and `result` (catalog) hold the two shapes above; column names in
them follow a rename, the SQL of a `{"expr"}` is left alone.

### 15.7 Rows, columns and clean (`app/steps.py`, `app/ops_values.py`, `app/ops_text.py`, `app/filters.py`; tests `tests/verification/parity/test_rowscols_*.py`)

Shared by every step: a `cols` param may be `{"families": [family...]}` in place of a list of names
("all number columns" = `["int", "decimal"]`, text = `["text"]`, dates = `["date", "datetime"]`). It is
kept as asked and read when the table is built, so a column of that kind that appears later is taken
too; no such column is a `UserError`. A catalog field's `when` may list several choices:
`{field: [value...]}`.

| op | params | meaning |
|---|---|---|
| `dedupe` | `keys`?, `keep: "first"\|"last"\|"repeats"\|"singles"`, `order`? | `repeats` keeps only rows that repeat, `singles` only rows that do not; `order` (first / last only) says which row of a set is the first |
| `top_rows` | `order: [{"col", "dir"}]`, `n`, `by`? | the first `n` rows in that order (per group); a blank in the first sort column is never kept. The rows kept stay in the order of the table: a `sort` step orders them. Older: `col` + `which` |
| `filter` (2.1) | Cond `{"col", "op", "value_col"}`, op one of `= != > >= < <=` | the column against another column of the row; the two must be of one kind; two blanks are the same, a blank is neither more nor less |
| `tidy_names` | `style: "snake"\|"lower"\|"upper"\|"title"\|"as_is"`, `symbols` = true, `cols`? | every (picked) column name in one style; saved as the `rename` step it comes to, so it follows through |
| `round`, `clip`, `pad`, `fill`, `date_part`, `text_length` | `cols` in place of `col` (older recipes: `col`) | each column by itself. With several columns a typed `name` ends each new name (`<col>_<name>`) |
| `formula` | `to: "one"\|"each"`; one: `name`, `expr`, `after`?, `more: [{"name", "expr"}]`; each: `cols`?, `expr`, `suffix`? | `more` adds columns in the same step (all from the row as it was); `each` applies the one formula, in which the word `value` stands for the column, to every picked column - in place, or as `<col><suffix>` |
| `extract` | `part` also `"first"\|"last"` (`n`), `"from"` (`start`, `length`?), `"pattern"` (`pattern`, `group` = 0), `"all"` (`pattern`, `sep` = ", ") | characters by position, the first match of a pattern (or its bracketed part), or every match joined |
| `text` | `fn` also `"sentence"\|"accents"\|"blank"` | Sentence case, accents removed, cells of nothing but spaces made blank |
| `replace` | `mode` also `"chars"` | each character of `find` becomes the one at the same place in `with` (same length, or empty to take them out); capitals always count there, so the form offers "Case sensitive" only for the other modes |
| `split` | `mode: "text"\|"pattern"\|"width"`, `by` \| `pattern` \| `width`, `into` | cut at a text, at a pattern, or every `width` characters; the last column takes the rest |
| `encode` | `cols`, `fn: "url"\|"unurl"\|"base64"\|"unbase64"\|"hex"\|"unhex"`, `name`? | in place when no `name`; a cell that cannot be decoded is blank |
| `similar` | `col`, `against: "column"\|"text"`, `to` \| `text`, `how: "edits"\|"score"`, `name`? | edits between two texts counted in characters, capitals ignored; score = 1 - edits / length of the longer |
| `number_text` | `cols` (numbers), `places` = 2, `thousands` = true, `before`?, `after`?, `name`? | "-$1,234.50": a new text column `<col>_text`; a half is rounded away from zero, like `round` |
| `make_id` | `how: "columns"\|"random"`, `cols`?, `name`? (`id`) | `columns`: SHA-256 of the values (same values, same id); `random`: an id per row, kept every time the table is built |

In a pattern `\w`, `\d` and `\s` are the plain ASCII ones.

### 15.8 Standardize units (clean-up wave 2026-11-18; `app/units.py`, `app/ops_units.py`, `app/api/units.py`; tests `tests/verification/ops/test_units.py`, `tests/verification/js/data-units.test.mjs`, `tests/verification/ui/test_units.py`)

The owner's ask: "cleaning operations: like quick convert to standardize columns that may have both kg and lbs". One
step, op `units`, label "Standardize units", group Clean; "Split value and unit" is a mode of it (one parser, one form,
one piece of code), found in the add menu by that name too. Nothing reads a column's name: units come from the cells.

| param | meaning |
|---|---|
| `col` | a text column ("12 kg", "26.4 lb", "3,5 kg", "12kg", "1.2 t", "USD 12": a unit before or after the number) or a number column (with a unit column) |
| `mode: "convert"\|"split"` = convert | split: the number as written replaces `col` (or goes to `name`) and the unit as written goes to `unit_name` (`<col>_unit`); nothing is converted |
| `units_from: "cell"\|"column"` = cell | convert only: the unit is in the cell, or in the text column `unit_col` (then the cell holds only a number) |
| `to` | convert only: the target unit, an id of `app/units.py` ("kg", "degC", "us_gal"), any unambiguous spelling ("kilogram"), or a spelling of `map` |
| `decimal: "auto"\|"point"\|"comma"` = auto | how a text cell's number is read (app/typeparse.py, thousands marks included). auto: a number that reads one way only is read that way; one that reads both ways and differently ("1,234") follows the column - a comma when more of its cells read only with a decimal comma than only with a point |
| `map`? | `{spelling: unit or rate}`, first: maps a spelling the table does not know or cannot decide ("ton" -> "short_ton"; "" = a cell with no unit). A number is a rate: the spellings given rates are a family of their own ("Rates") and convert into each other (USD 1, EUR 1.08: 20 EUR = 21.6 USD). At most AUGER_UNIT_MAP_MAX spellings |
| `name`? | the number column's name; empty: `col` is replaced where it stands |
| `unit_name`? | convert: a column holding the target unit where a value was converted (`unit_col`'s name replaces that column); split: the unit column |

- Families (base unit = factor 1): mass (kg), length (m), area (m2), volume (m3), temperature (K, with offsets), duration
  (s; no month or year), data size (B; kB = 1000 B, KiB = 1024 B), speed (m/s), energy (J), pressure (Pa). Factors are
  exact fractions of their definitions (1 lb = 0.45359237 kg, 1 in = 0.0254 m, US gal = 231 in3, UK gal = 4.54609 l),
  rounded to a double once. Spellings in several languages and plurals ("kilogram[s]", Kilogramm, kilogramme, kilogramo,
  chilogrammo, quilograma, kilogramy ...), matched without case; a few with case ("B" byte / "b" bit, "m" metre / "M"
  nothing, "K" kelvin / "k" nothing, "NM" nautical mile / "nm" nanometre, "Mb" megabit / "MB" megabyte).
- Never guessed: a bare "ton" / "tons" (metric, short, long), "gal" / "gallon", "qt", "pt", "fl oz" (US or UK), "kb" /
  "mb" / "gb" / "tb" in small letters (bytes or bits; "mb" alone in pressure is the millibar). They stay blank until
  mapped. There is no currency: rates are typed by the user in `map`, never built in.
- More units: the JSON file named by AUGER_UNITS (`{"families", "units", "aliases", "ambiguous"}`, see the docstring
  of `app/units.py`); a file that cannot be used makes the step refuse with a message naming the setting.
- A row whose unit is unknown, of another family, ambiguous or missing, or whose number does not read, is blank. Those
  rows are counted: the step's effect and its preview carry `"lost": {column: n}` (as `set_types` does; a blank word such
  as "n/a" is no value lost) and the sentence ends with it: "Standardize units: Gewicht to kg (4 rows blank)".
- Results keep 15 significant digits of the larger term (212 °F is 100 °C, 491.67 °R is 0 °C).
- Engine: DuckDB SQL over the step's input - `regexp_extract` cuts the cell, `typeparse.parse_sql` reads the number, a
  `MAP` literal of the target family's spellings gives the unit's id, two more give `value * a + b`. 2,000,000 rows at 2
  threads: built in about 2 s, the blanks counted in about 4 s. Code (SPEC 21.2): the same SQL inside `sql(...)`; the
  downloaded script gives the app's rows.
- The read behind the form and the column menu: POST `C/nodes/{nid}/units` `{"col", "units_from"?, "unit_col"?, "map"?,
  "at"?}` -> `{"col", "rows", "filled", "numbers", "decimal": {"comma_only", "point_only", "reads"}, "spellings": [{"token",
  "rows", "numbers", "families", "unit"?, "label"?, "family"?, "candidates"?, "mapped"?}], "listed", "distinct", "note",
  "families": [{"family", "label", "rows", "units": [{"value", "label", "name", "rows"?}]}], "looks"}` (spellings most
  common first, at most AUGER_UNIT_SPELLINGS; "note" says so when the list is cut). "looks": a text column whose filled
  cells read as a number and a known (or ambiguous) unit for at least AUGER_UNIT_MENU_PERCENT of them, and not only
  K / M / B endings (1.5K is a number).
- Catalog: a field may carry `source` (the address above): `to` (kind text) is drawn as a picker of the units of the
  families found, the ones found first ("kg · kilogram", hint "Mass · 7 rows"); `map` (kind map) as one row per spelling
  that is unknown or ambiguous with its row count, typed with a unit or a rate (`views/data/unit-fields.js`,
  `unit-logic.js`). The column menu of a text column offers "Standardize units" when "looks" (prefilled with the unit
  most rows have).
- The search words "convert units", "unit conversion" and "kg to lb" moved here from Update and Arithmetic (whose fixed
  `units` presets stay).

## 16. The path of boards (they win over earlier sections)

> 2026-11-18: the contract below (view steps, reads at a step, tables made from a step, a selection as a filter) holds.
> The page draws a path as the Flow graph and its boards as nodes (23, 25); "path" and "board" stay code words only.

A table's steps, in order, are its path: every step is a board. Two families.

### 16.1 The step `view` (`app/steps.py`, `app/catalog.py`)

`{"op": "view", "params": {"type": "chart" | "histogram" | "pivot" | "stats" | "table", "title": str, "spec": {...}, "height": int | null}}`

- A view shows the rows that flow into it and changes nothing. It is not one of `steps.OPS`, has no SQL, and is left out of
  every hash and plan: adding, changing, moving, switching or deleting one builds nothing, and `rows?at=<view id>` is the
  table of the step before it. It is absent from `steps/effects`.
- Checked on the way in: `type` one of the five, `title` up to 200 characters (default `""`), `spec` an object kept as it is
  (default `{}`), `height` a whole number 60..4000 or null, no other key. Its sentence (state `nodes[nid].sentences[sid]`)
  is its title, or the label of its type.
- It goes through the step routes like any step (`POST steps` with `at` = position, `PATCH`, `reorder`, `DELETE`). A PATCH
  whose params differ from the saved ones only in `height` is saved without an undo step and without a log line (send it
  once, when the drag ends); every other change is an undo step.
- Catalog: `GET /api/catalog` -> `"views"`: five entries `{"op": "view", "label", "group": "Show", "synonyms", "sentence",
  "fields": [], "params": {"type"}}` - Chart, Histogram, Pivot table, Stats, Table. `"params"` is what a new board posts.
- A rename of a column before a view moves the names in its spec (`catalog.moved_view`): under `col` anywhere, the items of
  `columns` / `cols` / `rows`, and a bare name under `x`, `y`, `series`, `across`.

### 16.2 Spec of each type (read by the page and by 16.3)

- chart: a plain chart spec (`app/charts.py`, "plain charts") without `node` and `plain`; the page adds both when it asks.
- histogram: `{"col", "bins"?, "top"?, "grain"?, "how"?}`.   - stats: `{"columns": [names] | null}`.
- pivot: `{"rows": [Dim], "across": Dim | null, "values": [{"agg", "col", "name"?}], "show", "total_row", "total_col"}`, and as in the
  tables it stands for (15.5): `"only"` (with `across`: the values that get a column, in that order), `"subtotals"` / `"gaps"` (without `across`).
- table: the page's own (`columns`, `sort`, `filter`).

### 16.3 Reads at a step (all take `X-Lane`; `at` = a step id, `"start"`, or absent for the end of the path)

- rows `GET C/nodes/{nid}/rows?at=`, and the columns, profile, values and aggregates with `at`: as before.
- chart `POST C/charts/data {"spec", "at"}`: the same answer, for the rows as they leave the step.
- pivot `POST C/nodes/{nid}/pivot {"spec", "at", "limit": 200 (max 1000)}` ->
  `{"columns": [{"name", "type", "family"}], "rows": [[rid, value, ...]], "count", "cut", "total_row", "fields", "across", "table"}`.
  With `across` it is the kind `pivot` (15.3) as it stands; without, one row per group (the kind `group`), where
  `total_row` adds totals worked out from the rows themselves and `show` / `total_col` do nothing. `count`: rows there are,
  the total row apart; `cut`: more than `limit`; `total_row`: the last row is the totals (rid `"total"`, first cell `"Total"`).
  `fields`, one per column: `{"name", "role": "row", "dim"}` or `{"name", "role": "value", "value": the number's name,
  "across": the across value it is for}` (`"total": true` in place of `across` for a total column). `across`:
  `{"dim", "keys", "labels"}` or null. `table`: `{"kind", "params"}` - posted to `C/nodes` with
  `"inputs": [{"table": nid, "at": at}]` it makes that very table ("Continue with this table").
- stats `POST C/nodes/{nid}/stats {"columns", "at"}` -> `{"columns", "rows"}`: one row per column, the columns of the kind
  `describe` (15.3); each row starts with the column's name as its id.
- histogram `POST C/nodes/{nid}/histogram {"col", "at", "bins", "top", "grain", "how"}` ->
  `{"col", "family", "kind": "bands" | "dates" | "values", "grain"?, "n": filled rows, "blank": blank rows, "bars": [...]}`.
  Numbers: about `bins` (20) bands of a round width, `{"label": "10 to 20", "lo", "hi", "n", "filter"}`, lo <= value < hi.
  Dates: `{"key", "label", "n", "filter"}` per day, week, month, quarter or year (`grain`, else the finest that keeps the
  bars few). Anything else, and numbers or dates with `how: "values"`: the `top` (20) most common values, then
  `{"label": "Other", "other": true, "values": how many, "n", "filter"}`. Every `filter` is the Filter of that bar's rows.

### 16.4 A table made from a step (`app/nodes.py`, `app/engine.py`)

- An input of `POST C/nodes` / `PATCH C/nodes/{nid}` is a table id or `{"table": id, "at": step id | "start"}`. The table
  keeps `"inputs": [ids]` and gets `"at": [step id | null per input]` (absent when every input is read whole). Any kind
  but `sql` takes it, a join for either side.
- Its hash holds the hash of the input cut off after that step, so it is rebuilt when a step up to there changes (or is
  added, removed, switched) and never for a later one. Renames of columns reach it only when they happen up to that step.
- Deleting the step moves the table to the step before it (`"start"` when it was the first). A step that is gone all the
  same gives the table the status `error`: "... was made from a step of ... that is no longer there."
- A join's `grew` compares with its left input as read at its step.

### 16.5 A selection as a filter step

One `filter` step (`mode`: `keep` | `remove`) right below the board says every selection:

- values of one column, blanks included: `{"col", "op": "in", "value": ["Kestrel", null]}` - 'carrier In ("Kestrel", Null)' (section 41)
- a band (a bar of a histogram): `{"all": [{"col", "op": ">=", "value": lo}, {"col", "op": "<", "value": hi}]}` - "weight is 10 to 20";
  several bars: `{"any": [band, band]}`; an inclusive range: `{"col", "op": "between", "value": [lo, hi]}`
- a bar of dates: `{"col", "grain", "op": "=", "value": key}`
- a cell of a pivot or a heat map: `{"all": [{...row dim, "op": "=", "value"}, {...across dim, "op": "=", "value"}]}`;
  several cells: `{"any": [cell, cell]}`. A blank is `value: null`.


## 19. Beyond single operations (they win over earlier sections)

Nothing here runs by itself: a check exists because the user added it, a value because the user named it.
All of it lives in the recipe, so undo / redo, `X-Rev` and the state answer work as for steps; every change
below answers the state. Old recipes have none of these keys and read as before (same hashes, nothing rebuilt).

```
recipe["values"]      = {name: {"kind": "number" | "text" | "date" | "list" | "column", "value"}}
recipe["functions"]   = {name: {"args": [name...], "expr": SQL, "note": text}}
recipe["saved_steps"] = {name: {"steps": [{"op", "params"}...], "columns": [name...], "table": name}}
node["checks"]        = [{"id": "k1", "kind", ...settings}]
```

### 19.1 Checks the user sets on a table (`app/user_checks.py`)

- Kinds (catalog `"checks"`, 19.7): `key {"cols"}` (no blank, no repeat), `no_repeats {"cols"}` (rows with a blank are not
  looked at), `no_blanks {"cols"}`, `one_of {"col", "values"}`, `between {"col", "min"?, "max"?}` (numbers and dates; a blank
  passes), `row_count {"min"?, "max"?}`, `formula {"where": Filter}` (or `"expr"`, kept as `{"sql": expr}`; a blank answer fails).
- A check is no part of a table's hash and never stops a build. It is read on the table as it stands after its last step, or,
  with `?at=<step id | start>` on the GET below, as the table leaves that step (a check on a column that is not there at that
  step answers `"status": "error"`). A blank passes `one_of`, as it passes `between`. `between` with `min` above `max` is refused.
- POST `C/nodes/{nid}/user-checks` (the check; answers the state plus `"check_id"`) and
  PATCH/DELETE `C/nodes/{nid}/user-checks/{check_id}`: one undo step each. A check that cannot be read on the table now (a column that
  is not there, a condition that does not bind) is refused with 400.
- GET `C/nodes/{nid}/user-checks` (takes `X-Lane`) -> `{"rows", "passed", "failed", "checks": [{"id", "kind", "label",
  "status": "pass" | "fail" | "error", "failing", "filter", "filter_cut"?, "error"?}]}`. `failing`: the rows that fail (null
  for `row_count`). `filter`: the Filter of exactly those rows, ready for `rows?filter=` or a `filter` step (null when
  none fail, and for `row_count`); for repeats it names the repeated values, at most 200 of them (`"filter_cut": true`
  beyond that; `failing` is still the full count). `error`: a check that no longer fits the table says why and counts as
  failed. A table without checks answers `{"rows": null, "passed": 0, "failed": 0, "checks": []}` and is not built.
- The board: step `view` of type `checks` (label Checks). Its spec is the page's own; it reads the route above.

### 19.2 Named values (`app/values.py`)

- In typed SQL (`expr`, `sql`, `{"sql"}` conditions) `{name}` stands for the value as SQL: `0.2`, `'EU'`,
  `DATE '2026-01-31'`, `('a', 'b')`, `"column"`. Inside quotes it is plain text. In any other field of a step the text
  `"{name}"` on its own, or `{"named": name}`, stands for the value itself (a filter's `value`, a column picker's column).
- The recipe keeps the name. The engine hashes and plans every table with the values written in, so changing a value
  rebuilds exactly the tables that use it. A `{name}` that names no value fails the step: `There is no value called "x".`
- GET `C/values` -> `{"values": [{"name", "kind", "value", "used": [{"node", "table", "step" | null}]}]}`.
  PUT `C/values/{name}` `{"kind", "value", "name"?}` adds or changes one (`"name"` renames it and every `{name}` that says
  it); DELETE `C/values/{name}` is refused with 400 while anything uses it. Names: letters, digits, `_`, at most 40.
- They work in steps, in checks (19.1) and in saved formulas (19.3). Not in a table's own settings (the kind's params).

### 19.3 Saved formulas (`app/functions.py`)

- PUT `C/functions/{name}` `{"args": [names], "expr", "note"}`; DELETE `C/functions/{name}` (400 while a table or another
  saved formula calls it). The body is one expression over its arguments, checked like any formula; it may use named
  values and other saved formulas, and no column. Names: small letters, digits, `_`; not the name of a built-in function.
- Each is a macro of that name in the case's database, brought in line with the recipe before anything is planned, so
  a formula calls it like a function: `margin(price, cost)`. A table's hash carries the saved formulas its SQL calls
  (and the ones those call): changing one rebuilds its users only.

### 19.4 Copying steps (`app/copies.py`)

- POST `C/nodes/{nid}/steps/copy` `{"from": table id, "steps": [step ids], "at"?: position, "dry"?: bool}` -> the state plus
  `{"copied", "step_ids", "report": [{"from", "op", "sentence", "ok", "step_id", "error"}]}`. The steps go in, in the
  order given, at `at` (default: the end); each is checked where it lands and one that does not fit is left out with
  its reason. Everything copied is one undo step; with `dry`, or when nothing fits, nothing is saved.

### 19.5 Saved steps (`app/copies.py`)

- POST `C/saved-steps` `{"name", "node", "steps": [step ids]}` keeps a copy of those steps under the name; `"columns"` are
  the columns they need and do not make themselves. GET `C/saved-steps` -> `{"saved": [{"name", "table", "columns",
  "steps": [{"op", "sentence"}]}]}`. DELETE `C/saved-steps/{name}`.
- POST `C/nodes/{nid}/steps/apply` `{"name", "map": {their column: column here}, "at"?, "dry"?}` -> as `steps/copy`
  (`"from"` is the step's position). Column names move wherever the catalog knows them and, in typed SQL, where they
  stand as a name. No live link: changing the saved steps changes no table.

### 19.6 The functions of the formula box (`app/functions.py`)

- GET `/api/functions` -> `{"groups": [...], "functions": [{"group", "words", "name", "insert", "example", "result"}]}`:
  `words` in plain words, `name` DuckDB's, `insert` what the box pastes (the words `text`, `value`, `other`, `whole`,
  `category`, `day`, `moment`, `items`, `items2`, `pairs`, `record`, `json` stand where a column goes), `example` on typed
  values and `result` what it gives. GET `C/functions`: the same, then the saved formulas (group `Saved`, with `args`,
  `expr`, `note`; `result` null).

### 19.7 Catalog and boards

- GET `/api/catalog` also answers `"checks"` (entries keyed `"kind"`, group `Checks`, same field kinds) and
  `"value_kinds"` (`[{"value", "label"}]`), and two more views: `{"type": "checks"}` (Checks) and `{"type": "text"}`
  (Note; spec `{"text"}`), both plain `view` steps (16.1).

### 19.8 On the page (`app/static/js/views/data/`, `css/data-tools.css`)

- Formula box (`functions.js` `FormulaBox`; every `expr` field, the body of a saved formula): "Functions" opens the
  list of GET `C/functions`, grouped; typing narrows it (plain words, the function's name), Down / Up walk, Enter takes
  the first; the pick lands at the caret with its arguments, the first one selected. "Values" (only when the case has
  any) puts `{name}` in. One button per column.
- Path bar, "Tools" (`path-tools.js`): Values, Saved formulas, Copy, Paste, Save steps, Apply saved steps; the same in
  the command palette.
- Values (`values.js`): a dialog to add, change (a new name follows into every use) and delete; a value in use cannot
  be deleted. A number field and the value of a filter condition show a pick button once the case has a value of that
  kind; a picked value shows as a chip and is sent as `"{name}"`.
- Saved formulas (`formulas.js`): name, arguments, formula, label; listed in the function list under Saved.
- Checks board (`board-checks.js`): "+ Check" opens a form drawn from catalog `"checks"`; each line is Pass, the
  number of rows that fail, or Fail (row count); a click on a line with failing rows selects it, Keep / Remove put a
  filter board with the answer's `filter` right below. The checks belong to the table: they are read at its end.
- Note board (`board-note.js`): a text box saved in `spec.text`.
- Copying boards (`clipboard.js`): Cmd/Ctrl+click and Shift+click pick boards; Cmd/Ctrl+C copies them (or the selected
  board), Cmd/Ctrl+V pastes below the selected board of any table of the case (`steps/copy`, one undo step); boards
  that do not fit are left out and said. The keys are the browser's own inside a text box or the grid.
- Saved steps (`saved-steps.js`): "Save steps" keeps the picked boards (else the selected one, else all) under a name;
  "Apply saved steps" maps each column they need to a column here, shows which steps fit (`"dry": true`), applies
  them below the selected board, and deletes saved steps.
- Tests: `tests/verification/js/data-tools.test.mjs`, `tests/verification/ui/test_parity_tools.py`.

## 20. Combining tables and making tables (they win over earlier sections)

Code: `app/ops_combine.py` (SQL and settings), `app/joins.py` (the condition, the names of added columns, the preview),
`app/nodes.py` (the kinds), `app/readers.py` (JSON, Parquet). Tests: `tests/verification/parity/test_combine_*.py`.

### 20.1 Join (`kind: "join"`)

`{"on": [{"left", "right", "op"?}], "how", "match", "take", "one", "prefix"}`. A recipe saved before these keys reads as before
(no `op` is `=`, no `one` is `all`, no `prefix`).

- `how`: `left`, `inner`, `full`, `left_only`, and `right` (every row of the second table, in its order; its key columns come
  along as in `full`), `left_match` (rows of the first table that have a match, each once, no column added), `cross` (every
  combination; needs no `on`; refused above 5,000,000 rows).
- `op` of a pair: `=` compares the keys as text (`joins.key_sql`, a blank matches nothing). `<`, `<=`, `>`, `>=` compare the
  values themselves, left against right (number with number, date with date, text with text; anything else is refused; a
  blank matches nothing). The right column of such a pair is added like any other column. `nearest_before`: among the rows
  the `=` pairs allow, the one right row with the largest value that is not above the left value; one such pair per join,
  the other pairs `=`. In `right` and `full` a right row that is nobody's closest is a row of its own.
- `one`: `all` | `first` | `last`. A left row keeps one match, the first or last by the order of the second table. Rows of the
  second table that match nothing stay in `full` and `right`. Ignored for `cross`, `left_only`, `left_match`, `nearest_before`.
- `prefix`: text put before the name of every added column; a name that is then taken gets ` (<second table>)`.
- Preview (`POST C/join/preview`): also takes `one`, `prefix`, pairs with `op`; answers `"one"` and all seven ways in
  `result_rows_by_how`. With `one` the totals guard reports the first table only and no fix is offered. For `cross` or a pair
  whose op is not `=` the preview counts rows by running the condition: `"plain": true`, the sides carry `rows`,
  `matched_rows`, `unmatched_rows` and empty lists, `totals` is `[]`, `fix` null, `warnings` `[]`; for `cross` without pairs
  the other ways of `result_rows_by_how` are null.

### 20.2 Stack (`kind: "append"`)

`columns`: `all` (default) | `shared` (only the columns every table has) | `first` (only those of the first table);
`label`: `false` leaves out the `source_table` column.

### 20.3 New kinds

- `lookup` "Replace from table": inputs `[table, mapping table]`, `{"cols", "key", "value", "default"?, "match"}`. Every cell of
  `cols` that is found in the mapping's `key` column (compared like join keys) becomes that row's `value`; the first row in the
  mapping's order when a key repeats. A cell that is not found becomes `default`, or stays. Rows, their order and their
  identity are those of the table.
- `sequence` "Number / date list": no input, `{"what": "numbers" | "dates", "from", "to", "step", "unit", "name"?}`: from,
  from + step, ... up to `to` (a negative step counts down). Dates step by `step` days, weeks, months, quarters or years counted
  from the start (31 Jan + 1 month = 28 Feb, + 2 months = 31 Mar). One column, `number` or `date` unless named. At most
  1,000,000 rows.
- `blank` "Blank table": no input, `{"columns": [names]}`: text columns, no rows.
- `branch`: one input, `{}`: the rows of that table as they are (with `at`: as they leave that step). Made by
  `POST C/nodes/{nid}/branch {"where", "at"?}` ("Split in two"): `<name>_yes` with a `filter` step that keeps, `<name>_no`
  with the same condition and `mode: "remove"`; one undo step; state + `"ids"`.

### 20.4 Rows typed by hand (step `add_rows`)

`{"rows": [[cell, ...], ...]}`: cells as text or null in the order of the columns where the step stands; a short row is
padded with blanks, a cell that does not read as its column's type is blank, at most 5,000 rows a step. A new row's identity
is `+n`, counted on from the highest `+n` the table has there. `POST C/nodes/{nid}/add-rows {"rows"}` (rows as lists or
`{column: cell}`) reads every cell the way a cell typed into the grid is read, refuses what does not fit its column, and
joins the `add_rows` step at the end of the table when there is one; state + `"step_id"`.

### 20.5 Files

`POST C/files` also takes Parquet (told by its first bytes) and JSON (`.json`, `.jsonl`, `.ndjson`: a list of records, one
record per line, or one object that wraps such a list). DuckDB reads the file inside the import; the column names become row 1
of the raw table and every value the text a cell would hold (1200.0 as 1200, TRUE / FALSE, a nested list or object as JSON),
so header, types and row range are found as for any other file. XML is not read.

### 20.6 Previews at a step

`POST C/join/preview`, `C/join/suggest` and `C/nodes/preview` take `left`, `right` and every item of `inputs` as a table id or
as `{"table": id, "at": step id | "start"}`, like `POST C/nodes` (16.4).

## 21. Code: every node as Python (they win over earlier sections)

Two views of one path: Flow (the forms) and Map (every node a Python cell). The backend: `app/codegen.py` (Python for every step
and kind), `app/pyrun.py` (the step and the table `python`, the runner), `app/pyworker.py` (the process that runs code),
`app/pyframes.py` (what code works with), `app/api/code.py` (routes; listed with their shapes in `docs/API_ADDITIONS.md`).
Tests: `tests/verification/code/`. Packages: pandas and pyarrow (pinned in `requirements.in`).

### 21.1 What code looks like

A node's code defines `node`. A step: `def node(df): ... return df`. A table: one argument per input - `def node()`,
`def node(df)`, `def node(left, right)`, `def node(*tables)`. A frame is a pandas DataFrame with Arrow-backed columns, so every
column has exactly the type it has in the app (a whole number column with blanks stays whole numbers; a blank is `<NA>`). Its
index is the row identity (`__rid`, text) and its order is the display order. In scope: `pd`, `np`, `pa`, `duckdb`, and

- `sql(query, df=df)` / `sql(query, t1=left, t2=right)` / `sql(query, *tables)` (tables without a name are `t1`, `t2`, ...): DuckDB
  SQL over frames, set the way the app sets DuckDB (UTC, x / 0 is blank, no extensions). Inside the query every table also has
  `__rid` and `__ord`; the query gives both back, as every step's SQL does, and they become the index and the order of the result.
- `frame(arrow_table)`, `read_cells(name, sheet=0, encoding="utf-8-sig", delimiter=",")`: a file of the case as the app first
  reads it (`c1..cN` as text plus `__rid`, the row number in the file).

What `node` returns becomes the table: a DataFrame, or a Series, an Arrow table, a DuckDB relation, a list of records, a dict of
columns. Column names become text and must differ (ignoring case). Rows keep their identity when the result's index is unique
text (a filter, a sort, `sql`), otherwise they are numbered `1..n`. Types are stored plainly: a time zone is dropped (the moment
in UTC), a date-time pandas made on its own is kept to the microsecond, a categorical its values, a column of nothing text.
One type pandas cannot tell apart: a `DECIMAL(38,0)` column comes back as `HUGEINT` (the same whole numbers). Columns that mix kinds of values, and lengths of time, are refused with the column's name.

### 21.2 Generated code (`codegen`)

The rule: generated code gives exactly the engine's table - same rows, order, identities, column names and types. pandas is
written only for `rename`, `drop_columns`, `keep_columns`, `reorder_columns`, `delete_rows`, `dedupe` (keys that are text, whole
numbers, yes/no, dates or `DECIMAL`, no `order`), `sort` (the same kinds of key, not text), `number_rows` (no group, order or name)
and the table `branch`. Everything else is the engine's own SQL inside `sql("""...""", df=df)`: the SELECT the engine compiles for
the step with `df` as its relation, or a table's base SQL with its inputs named `df` / `t1`, `t2`, ... (a pivot's columns are
the values found when the code was generated, as in the engine). A step's SELECT that keeps columns as they are does not
list them: `SELECT * FROM df WHERE ...`, `SELECT * EXCLUDE (...)`, `SELECT * REPLACE (expr AS "x")`, `SELECT *, expr AS "new"`
(`codegen.starred`; only when the star gives the same columns in the same order and lists fewer of them, else the full list).
The first comment of a step's code says where it comes from: `# From Filter: x > 1` (`codegen.origin`).
White space is added to the SQL only outside quotes and
brackets, and the string is checked to hold the same statement. Saved formulas (19.3) a statement calls are made first with
`duckdb.execute("CREATE OR REPLACE MACRO ...")`; named values (19.2) are written in. Upper and lower case are SQL: pandas and
DuckDB disagree on 75 characters. A `view` step is a comment and `return df`. A file (`source`) is `read_cells(...)` plus the
source SQL over the cells, and only after that code was run and compared with the app's table (delimited text in the encodings
the reader knows, workbooks, Parquet and JSON / JSON lines read by DuckDB, Numbers files read by numbers-parser); otherwise - an
unusual layout, a paste - the code raises a RuntimeError that says the file cannot be read the same way: it never reads something
else. The comparison runs on the first `AUGER_SCRIPT_SAMPLE_ROWS` (100,000) rows with content (the columns are still worked
out from the whole file) against as many first rows of the table; when it cannot run within `AUGER_PY_MB` or
`AUGER_PY_SECONDS`, the RuntimeError names that setting instead of saying the file cannot be read.

### 21.3 The step `python` and the table `python`

- Step `{"op": "python", "params": {"code"}}`, anywhere in a path; sentence `Python: <first comment of the code>` or
  `Python` (code edited from a form step keeps its first comment, `Python: From Filter: ...`). It is one of the steps that can change the number of rows. Changing the code of a form step (the `PUT` route)
  replaces it, under the same id, by a python step that carries `"from": {"op", "params"}` next to its params; reset puts
  `from` back. `from` is no part of the hash. Renames do not follow into code.
- Table `{"kind": "python", "inputs": [0 or more], "params": {"code"}}`; inputs may be read at a step (16.4).
- Catalog: step `python` (label "Python") and kind `python` (label "Python table"), group "Code" (a new group, before "Show"), one field `code` (`longtext`).
- Code is checked without running it (it parses; it defines `node`). Code the user types (saved, tried out, a new python
  step or table) is held to `AUGER_CODE_CHARS` (200,000) characters; the app's own generated code, handed back or tried out
  as it is, never is, and code already in the recipe is not checked again. It runs in a process of its own, never in the server:
  `python -I app/pyworker.py <temp folder>`, inputs and answer as Arrow stream files (every type travels exactly), an empty
  environment, its own session. Limits: `AUGER_PY_SECONDS` (60) of wall-clock time and `AUGER_PY_MB` (2048) of memory (the worker watches its
  own peak; on Linux the server reads `/proc` too); DuckDB inside gets 2 threads and the same memory limit. No network is used.
  Messages that report a limit name the setting: "It ran longer than 60 seconds (AUGER_PY_SECONDS) and was stopped."
- A failure is `400` `{"error": {"code": "python_error", "message", "line", "printed", "detail"}}`: the message is one line, "The
  Python code did not run. Line 3: KeyError: 'x'" - the last line of the traceback and the line in the user's code - or the plain
  reason (not a table, two columns of one name, ran longer than N seconds, used more than N MB). Like any step, code that does not
  work where it stands is refused when saved; code that stops working later (a column it names is gone) is the failing step of its
  table (`error.step_id`), and the table stops before it.
- Cache: a run is the table `x.py_<key>`, key = sha1(code, the SQL of the table up to the step - whose inputs are named by their
  content hashes - the file a source reads, the saved formulas). The same code on the same rows runs once: undo, redo, a
  duplicate, a read at a step, a dry run and a restart of the app find it again (`x.pymeta` keeps what it printed). 40 runs are
  kept per case (`AUGER_PY_RUNS_KEPT`), least recently used dropped first. A failed run is remembered until the app restarts
  and not tried again unless tried out by hand. `print()` output (stdout and stderr, first `AUGER_PY_PRINTED_LINES` (200)
  lines of `AUGER_PY_PRINTED_WIDTH` (2,000) characters; a longer line ends in "…", and a last line
  `[first 200 of 1,340 lines (AUGER_PY_PRINTED_LINES)]` says when lines were left out) comes back with a dry run, with a
  refusal and in each entry of the code listing.

### 21.4 A script

The script route answers a file that runs on its own with pandas, pyarrow and duckdb (python-calamine for workbooks,
numbers-parser for Numbers files; without it the script stops with one line naming the package): a copy of
`app/pyframes.py`, then `guard(...)`, then every table the path goes through, in dependency order, each as commented blocks - its start, then every
step that runs - that define `node` and apply it (`orders = node()`, `orders = node(orders)`, `joined = node(orders_at_s3.copy(),
customers.copy())`), and `result`. Steps that are switched off, views, and steps the engine does not run (a failing step and the
ones after it) are left out, the last with a comment. Files are found next to the script or in `AUGER_FILES`.
`python script.py` prints the table; `python script.py out.csv` (or `.parquet`) also saves it.
`guard(memory_mb, threads)` holds the script to the app's `AUGER_PY_MB` and `min(2, AUGER_THREADS)` at download time,
or to the environment variables of those names when the script runs: DuckDB gets three quarters of the memory and that many
threads, and the process stops itself (exit code 3, one line naming `AUGER_PY_MB`) once it has held more than the memory.


## 22. Every operation, as the catalog lists it (they win over earlier sections)

The operations wave (gap list `.build/ops-gap.md`) added options to existing operations before new ones. The details are in
15.5 (Summarize, Pivot, reshape), 15.6 (Calculate), 15.7 (rows, columns, clean), 19 (checks, named values, saved formulas,
copied and saved steps, the function list) and 20 (Join, Stack, new kinds of table, typed rows, files). Old recipes still read:
a param saved before an option existed means what it meant then (`tests/verification/parity/`).

### 22.1 The list

Generated from `app/catalog.py` by `tools/spec_ops.py --write`; `tests/verification/parity/test_close_docs.py` fails when it is
stale. A field reads `name` kind: its choices, `= default`; `?` = optional; "(when ...)" = shown and read only then. The words
under "Other names" are what the add menu also finds an operation by (Excel, SQL, pandas and Pipeline Builder names).

<!-- catalog:begin (tools/spec_ops.py --write) -->

56 steps, 17 kinds of table, 8 display boards, 7 kinds of check.

**Clean**

| Op | Label | Other names | Fields |
|---|---|---|---|
| `set_types` | Cast type | change type, data type, cast, astype, format cells, convert to number, convert to date, text to number, number stored as text | `columns` type |
| `edit_cells` | Edit cells | type over, overwrite a cell, correct a value, hand edit | `edits` edits |
| `replace` | Replace | find and replace, search and replace, substitute, swap text, ctrl+h | `cols`? cols; `find` text; `with`? text; `mode` choice: exact \| contains \| chars \| regex = exact; `case_sensitive` bool = false (when mode exact/contains/regex) |
| `map_values` | Map values | change values, recode, relabel values, merge labels, merge spellings, fix spelling, standardize spelling, rename a value, group values | `col` col; `map` map |
| `text` | Trim / case | clean text, trim, trim spaces, remove spaces, upper case, lower case, proper case, capitalize, tidy text, sentence case, remove accents, strip accents, unicode normalize, empty to blank, nullify empty | `cols`? cols; `fn` choice: trim \| clean \| upper \| lower \| title \| sentence \| accents \| blank = trim |
| `fill` | Fill nulls | fill blanks, fillna, fill down, fill up, fill empty cells, replace blanks, default value, forward fill, impute, fill with average | `cols` cols; `mode` choice: value \| down \| up \| avg \| median \| common = value; `value` text (when mode value); `by`? cols |
| `units` | Standardize units | convert units, unit conversion, kg to lb, uom, unit of measure, mixed units, standardise units, split value and unit, number and unit | `col` col; `mode` choice: convert \| split = convert; `units_from` choice: cell \| column = cell (when mode convert); `unit_col` col (when mode convert, units_from column); `to` text (when mode convert); `decimal` choice: auto \| point \| comma = auto; `map`? map (when mode convert); `name`? text; `unit_name`? text |


**Columns**

| Op | Label | Other names | Fields |
|---|---|---|---|
| `rename` | Rename columns | rename, column name, change header, relabel column | `map` map |
| `drop_columns` | Drop columns | delete columns, remove columns, hide columns, remove column | `cols` cols |
| `keep_columns` | Select columns | keep columns, projection, choose columns, keep only these columns | `cols` cols |
| `reorder_columns` | Reorder columns | move columns, move column, arrange columns, column order, move to front | `order` cols |
| `split` | Split column | text to columns, split, delimiter, separate, split by comma, split string, split by pattern, split every n characters, chunk | `col` col; `mode` choice: text \| pattern \| width = text; `by` text (when mode text); `pattern` text (when mode pattern); `width` number (when mode width); `into` names |
| `json_fields` | Extract JSON | pull from json, json, parse json, json_extract, extract struct fields, extract many struct fields, flatten struct, array elements to columns, get struct field, json_normalize, nested values, list item to column | `col` col; `fields` map; `prefix`? text; `sep` text = _ |
| `merge_columns` | Concatenate | combine columns, concat, combine text, join text, textjoin, ampersand | `cols` cols; `sep` text =  ; `name` text |
| `extract` | Substring | text before, text after, text between, left of, right of, extract text, mid, left, right, first characters, last characters, regexp_extract, regexp, extract pattern, extract all matches, str.extract | `col` col; `part` choice: before \| after \| between \| first \| last \| from \| pattern \| all = before; `find` text (when part before/after/between); `end` text (when part between); `n` number (when part first/last); `start` number (when part from); `length`? number (when part from); `pattern` text (when part pattern/all); `group` number = 0 (when part pattern); `sep` text = ,  (when part all); `name`? text |
| `text_flag` | Contains | contains text, starts with, ends with, has text, search text | `col` col; `how` choice: contains \| starts \| ends = contains; `find` text; `case_sensitive` bool = false; `name`? text |
| `text_length` | Length | text length, len, character count, number of characters | `cols` cols; `name`? text |
| `pad` | Pad | pad text, lpad, rpad, leading zeros, zero pad, pad left, pad right, fixed width | `cols` cols; `width` number; `with` text = 0; `side` choice: left \| right = left; `name`? text |
| `tidy_names` | Clean column names | tidy column names, normalize column names, uppercase column names, snake case, clean names, clean headers, lowercase headers, rename all columns | `style` choice: snake \| lower \| upper \| title \| as_is = snake; `symbols` bool = true; `cols`? cols |
| `encode` | Encode / decode | url encode, url decode, base64, base64 encode, base64 decode, hex, hexadecimal, percent encoding | `cols` cols; `fn` choice: url \| unurl \| base64 \| unbase64 \| hex \| unhex = url; `name`? text |
| `similar` | Text similarity | edit distance, levenshtein, similarity score, fuzzy match score, jaro winkler, how alike | `col` col; `against` choice: column \| text = column; `to` col (when against column); `text` text (when against text); `how` choice: edits \| score = edits; `name`? text |
| `number_text` | Format number | number as text, number format, thousands separator, currency text, text function, number to text | `cols` cols; `places` number = 2; `thousands` bool = true; `before`? text; `after`? text; `name`? text |


**Rows**

| Op | Label | Other names | Fields |
|---|---|---|---|
| `add_rows` | Insert rows | new rows, insert row, new row, type a row, append a row, enter a row by hand | `rows` rows |
| `delete_rows` | Delete rows | delete selected rows, remove selected rows, delete a row, remove totals row | `rids` list |
| `filter` | Filter | filter rows, keep rows, remove rows, exclude, autofilter, where, subset, only rows where | `where` filter; `mode` choice: keep \| remove = keep |
| `dedupe` | Deduplicate | remove duplicates, duplicates, dedupe, distinct, unique rows, repeated rows, exact copies, drop duplicates, keep duplicates, find duplicates, only duplicates | `keys`? cols; `keep` choice: first \| last \| repeats \| singles = first; `order`? sort (when keep first/last) |
| `sort` | Sort | sort rows, order by, ascending, descending, a to z, largest first | `by` sort |
| `top_rows` | Top N | top / bottom rows, bottom n, largest rows, smallest rows, top 10, head, top rows, first n rows, nlargest, nsmallest, limit | `order` sort; `n` number; `by`? cols |
| `sample` | Sample | random sample, random rows, subsample, sample rows | `how` choice: rows \| percent = rows; `n` number; `seed` number = 1; `by`? cols |
| `keep_frequent` | Most frequent | keep most common, top values, most common values, top categories | `col` col; `n` number |


**Calculate**

| Op | Label | Other names | Fields |
|---|---|---|---|
| `formula` | Computed column | calculated column, formula, calculate, new column, add column, compute, expression, apply expression, apply multiple expressions, apply to multiple columns, mutate, with column | `to` choice: one \| each = one; `name` text (when to one); `cols`? cols (when to each); `expr` expr; `suffix`? text (when to each); `after`? col (when to one); `more`? sets (when to one) |
| `update` | Update | set values, conditional update, update where, change values where | `set` sets; `where`? filter |
| `running` | Cumulative sum | running total, cumsum, running average, running count, cumulative, cumulative %, running %, running max, running min, cummax, year to date, pareto, cumulative product, cumprod, running median, running distinct count | `col` col; `fn` choice: sum \| avg \| count \| min \| max \| pct \| median \| product \| distinct = sum; `by`? cols; `order`? sort; `name`? text |
| `number_rows` | Row number | index, row id, counter, sequence, number rows, row_number | `by`? cols; `order`? sort; `name`? text |
| `moving` | Rolling window | moving average, rolling average, rolling sum, moving sum, smooth, rolling median, rolling max, rolling min, rolling count, rolling spread, trailing average, last 7 days, centered average, window function, aggregate over window | `col` col; `fn` choice: avg \| sum \| min \| max \| count \| median \| spread = avg; `span` choice: rows \| time = rows; `n` number; `unit` choice: minutes \| hours \| days \| weeks \| months = days (when span time); `centre` bool = false; `partial` bool = false; `by`? cols; `order`? sort; `name`? text |
| `shift` | Lag / Lead | previous / next row, lag, lead, previous row, next row, previous value, next value, prior row, offset, nth value, first_value, last_value, first in group, last in group | `col` col; `fn` choice: prev \| next \| first \| last \| nth = prev; `n` number = 1 (when fn prev/next/nth); `by`? cols; `order`? sort; `name`? text |
| `change` | Difference | change from previous, difference from previous, diff, percent change, growth, period over period, delta | `col` col; `fn` choice: amount \| percent = amount; `n` number = 1; `by`? cols; `order`? sort; `name`? text |
| `rank` | Rank | ranking, position, order number, dense rank, percent rank, percentile rank, percentrank, percent_rank, cume_dist, cumulative distribution, ntile, equal groups | `col` col; `dir` choice: desc \| asc = desc; `ties` choice: share \| dense \| row \| percent \| cumulative \| groups = share; `n` number = 4 (when ties groups); `by`? cols; `name`? text |
| `share` | Percent of total | % of total, share of total, proportion, difference from average, vs average, contribution, group total, group average, total per group, transform | `col` col; `fn` choice: percent \| diff \| sum \| avg \| count \| min \| max \| median = percent; `by`? cols; `name`? text |
| `scale` | Normalize | standardize, standardise, scale, normalise, z-score, zscore, min-max, rescale, distance from average | `col` col; `how` choice: range \| spread = range; `by`? cols; `name`? text |
| `flag_unusual` | Flag outliers | flag unusual, outliers, unusual values, extreme values, anomalies, far from average, iqr | `col` col; `how` choice: spread \| fence = spread; `k` number = 3 (when how spread); `by`? cols; `name`? text |
| `bands` | Bin | bands, bins, bucket, buckets, binning, ranges, quartiles, deciles, cut, histogram groups | `col` col; `how` choice: width \| count \| edges = width; `n` number = 4; `edges`? list (when how edges); `name`? text |
| `date_part` | Date part | year, quarter, month, week number, weekday, day of week, start of month, start of week, hour, minute, day of year, end of month, eomonth, last day of month, start of year, end of quarter, end of year, truncate date, date_trunc, unix time, epoch | `cols` cols; `part` choice: year \| quarter \| month \| month_name \| week \| weekday \| weekday_number \| day \| day_of_year \| hour \| minute \| date \| hour_start \| week_start \| month_start \| quarter_start \| year_start \| week_end \| month_end \| quarter_end \| year_end \| unix = month; `name`? text |
| `date_diff` | Date difference | datedif, days between, days between dates, age, duration, lead time, weeks between, months between, hours between, minutes between, years between, days until today, days since, time difference, timestamp difference, timedelta | `col` col; `against` choice: column \| date \| today = column; `to` col (when against column); `date`? text (when against date); `unit` choice: days \| weeks \| months \| years \| hours \| minutes \| seconds = days; `name`? text |
| `date_add` | Date add | add to date, add days, add months, add years, subtract days, edate, dateadd, date_add, date plus days, due date, add time, timestamp add, offset date | `col` col; `amount` choice: number \| column = number; `n`? number (when amount number); `other` col (when amount column); `unit` choice: seconds \| minutes \| hours \| days \| weeks \| months \| years = days; `name`? text |
| `date_text` | Format date | date as text, date format, date to text, strftime, to_char, date_format, text of a date, year-month, format timestamp | `col` col; `format` choice: iso \| dmy \| mdy \| long \| us \| eu \| month \| month_long \| year_month \| quarter \| week \| weekday \| time \| date_time \| custom = iso; `pattern` text (when format custom); `name`? text |
| `time_zone` | Convert time zone | time zone, timezone, change time zone, utc to local, local time, tz_convert, at time zone, convert_timezone, from utc timestamp | `col` col; `from` choice: UTC \| Pacific/Honolulu \| America/Anchorage \| America/Los_Angeles \| America/Phoenix \| America/Denver \| America/Chicago \| America/Mexico_City \| America/New_York \| America/Toronto \| America/Bogota \| America/Halifax \| America/Sao_Paulo \| America/Argentina/Buenos_Aires \| Atlantic/Reykjavik \| Europe/Lisbon \| Europe/Dublin \| Europe/London \| Europe/Amsterdam \| Europe/Paris \| Europe/Madrid \| Europe/Berlin \| Europe/Zurich \| Europe/Rome ... = UTC; `to` choice: UTC \| Pacific/Honolulu \| America/Anchorage \| America/Los_Angeles \| America/Phoenix \| America/Denver \| America/Chicago \| America/Mexico_City \| America/New_York \| America/Toronto \| America/Bogota \| America/Halifax \| America/Sao_Paulo \| America/Argentina/Buenos_Aires \| Atlantic/Reykjavik \| Europe/Lisbon \| Europe/Dublin \| Europe/London \| Europe/Amsterdam \| Europe/Paris \| Europe/Madrid \| Europe/Berlin \| Europe/Zurich \| Europe/Rome ... = America/New_York; `name`? text |
| `if_else` | Case when | if, if then, ifs, if / else, nested if, switch, conditional column, case, case statement, np.where, iif, if else | `name` text; `cases` cases; `otherwise`? result |
| `math` | Arithmetic | add, subtract, multiply, divide, plus, minus, times, math, power, exponent, square root, sqrt, log, ln, exp, mod, modulo, remainder, negate, sign, km to miles, celsius to fahrenheit, unit converter | `col` col; `fn` choice: plus \| minus \| times \| divide \| remainder \| power \| sqrt \| ln \| log10 \| exp \| sign \| negate \| convert = plus; `with` choice: number \| column = number (when fn plus/minus/times/divide/remainder/power); `n`? number (when fn plus/minus/times/divide/remainder/power, with number); `other` col (when fn plus/minus/times/divide/remainder/power, with column); `units` choice: km_miles \| miles_km \| m_feet \| feet_m \| cm_inches \| inches_cm \| kg_lb \| lb_kg \| g_oz \| oz_g \| litres_us_gallons \| us_gallons_litres \| minutes_hours \| hours_minutes \| hours_days \| days_hours \| seconds_minutes \| minutes_seconds \| radians_degrees \| degrees_radians \| c_f \| f_c = km_miles (when fn convert); `name`? text |
| `random` | Random number | rand, randbetween, random, random(), uniform random, normal random, bell curve, shuffle key, np.random | `how` choice: unit \| whole \| bell = unit; `low` number = 1 (when how whole); `high` number = 100 (when how whole); `mean` number = 0 (when how bell); `spread` number = 1 (when how bell); `seed` number = 1; `name`? text |
| `round` | Round | round up, round down, floor, ceiling, mround, absolute value, abs, decimal places | `cols` cols; `fn` choice: round \| floor \| ceil \| abs = round; `places` number = 0; `multiple`? number; `name`? text |
| `clip` | Clip | cap values, clamp, winsorize, limit values, floor and ceiling limits, minimum and maximum | `cols` cols; `low`? number; `high`? number; `name`? text |
| `make_id` | Generate ID | make id, unique id, uuid, hash, sha256, surrogate key, row key, guid | `how` choice: columns \| random = columns; `cols`? cols (when how columns); `name`? text |
| `across` | Row-wise aggregate | across columns, horizontal aggregate, row total, row sum, row average, coalesce, first filled value, row max, row min, sum across | `cols` cols; `fn` choice: sum \| avg \| min \| max \| count \| first = sum; `name`? text |

| Kind | Label | Other names | Fields |
|---|---|---|---|
| `describe` | Describe | summary statistics, column summary, data profile, describe table, five number summary | `columns`? cols |
| `relate` | Correlation matrix | relationships, correlation, correl, move together, pearson | `columns`? cols |
| `count_values` | Value counts | count values, frequency, frequency table, tally, count per value, rows per value | `columns` cols |


**Reshape**

| Kind | Label | Other names | Fields |
|---|---|---|---|
| `group` | Group by | summarize, summarise, subtotal, aggregate, total by, sumif, countif, averageif, roll up, rollup, groupby, aggregate on condition, stddev, std dev, variance, percentile, weighted average, sumproduct, most common value, collect list, string_agg, listagg, first value, last value, date distribution, numeric distribution, grouping sets, fill missing dates | `by`? dims; `aggs`? aggs; `each`? list; `each_of` choice: numbers \| all \| cols = numbers; `each_cols` cols (when each_of cols); `subtotals` bool = false; `gaps` bool = false |
| `pivot` | Pivot | pivot table, crosstab, cross tab, cross table, spread, long to wide, one column per value, matrix, pivot_table, pivot wider | `rows`? dims; `columns` dim; `value` agg; `more`? aggs; `only`? list; `show` choice: value \| row \| col \| all = value; `total_row` bool = false; `total_col` bool = false |
| `unpivot` | Unpivot | columns to rows, melt, wide to long, stack columns, gather, turn columns into rows | `columns` cols; `names_to` text = name; `values_to` text = value |
| `transpose` | Transpose | flip, rows to columns, swap rows and columns, rotate table | `names`? col |
| `explode` | Explode | split into rows, split to rows, unnest, list to rows, one row per value, explode array, explode json, json list to rows, explode array with position, posexplode | `col` col; `how` choice: text \| json = text; `by` text = , (when how text); `position` bool = false |


**Combine**

| Kind | Label | Other names | Fields |
|---|---|---|---|
| `source` | File | import, upload, open file, add file, csv, excel, paste | `file_id` text; `sheet` number = 0; `header_row`? number = 1; `first_row`? number; `last_row`? number; `columns`? names |
| `join` | Join | vlookup, xlookup, lookup, index match, merge, match up two tables, left join, inner join, add columns from another table | `on` pairs (=, <, <=, >, >=, nearest_before); `how` choice: left \| inner \| full \| left_only \| right \| left_match \| cross = left; `match` choice: exact \| loose = exact; `take`? cols; `one` choice: all \| first \| last = all; `prefix`? text |
| `lookup` | Map from table | replace from table, mapping join, mapping table, lookup table, recode from a table, crosswalk, translate values, map values from a table | `cols` cols; `key` col; `value` col; `default`? text; `match` choice: exact \| loose = exact |
| `append` | Union | stack, append, union all, concat tables, stack tables, add rows, combine files, put tables under each other | `by` choice: name \| position = name; `mapping`? colmap; `columns` choice: all \| shared \| first = all; `label` bool = true |
| `sequence` | Generate series | number / date list, generate_series, range, series, generate rows, date range, calendar table, list of dates, list of numbers, date spine | `what` choice: numbers \| dates = numbers; `from` text; `to` text; `step` number = 1; `unit` choice: day \| week \| month \| quarter \| year = day (when what dates); `name`? text |
| `blank` | Empty table | blank table, new table, manually entered table, type a table, enter data by hand | `columns` list |
| `branch` | Branch | split in two, split on condition, fork, linked copy, continue as a new table | - |


**Code**

| Op | Label | Other names | Fields |
|---|---|---|---|
| `python` | Python | pandas, code step, script, custom code | `code` longtext |
| `sql` | SQL | sql step, query step, duckdb query | `sql` sql |

| Kind | Label | Other names | Fields |
|---|---|---|---|
| `sql` | SQL table | query, select, custom sql, write code | `sql` sql |
| `python` | Python table | code table, pandas table, notebook cell | `code` longtext |


**Show**

Boards (step `view`): Chart (`chart`), Histogram (`histogram`), Pivot table (`pivot`), Stats (`stats`), Table (`table`), Checks (`checks`), Note (`text`), Metric (`metric`).

**Checks**

| Kind | Label | Other names | Fields |
|---|---|---|---|
| `key` | Primary key | key, primary key check, unique key, key check, no duplicates and no blanks | `cols` cols |
| `no_repeats` | Unique | no repeats, no duplicates, distinct values, is unique | `cols` cols |
| `no_blanks` | Not null | no blanks, required, mandatory, no missing values, not empty, always filled | `cols` cols |
| `one_of` | Accepted values | only these values, allowed values, value is one of, is in list, enum | `col` col; `values` list |
| `between` | Between | value between, value in range, min and max, number between, within limits | `col` col; `min`? text; `max`? text |
| `row_count` | Row count | number of rows, row count between, table size, not empty table | `min`? number; `max`? number |
| `formula` | Row condition | true for every row, expectation, custom check, condition holds, assert every row, boolean expression | `where` filter |

Named values: Number (`number`), Text (`text`), Date (`date`), List (`list`), Column (`column`).

<!-- catalog:end -->

### 22.2 On the page (`app/static/js/views/data/`)

- Every option is drawn from the catalog: `step-form.js` (one control per field kind, incl. `cases`, `result`, `rows`, `cols`
  with "All number / text / date columns", `sets` with `new_column`, the JSON paths of `json_fields`), `table-form.js` and the
  sheets (`sheet-join.js`, `sheet-summarize.js`, `sheet-stack.js`, `sheet-pivot.js`, `sheet-kind.js`) for kinds of table,
  `form-logic.js` (pure helpers, tested in `tests/verification/js/data-form-logic.test.mjs`).
- The add menu (`add-menu.js`, `operations.js`) lists every step, board and kind once, grouped as the catalog groups them; the
  long groups are cut for the eye only: Text under Columns, Dates and Across rows under Calculate. `branch` is not listed: it
  is made by "Split in two" on a filter board. `add_rows` at the end of a path posts to `add-rows`.
- Tools (`path-tools.js`, `values.js`, `functions.js`, `board-checks.js`, `clipboard.js`, `tools-actions.js`): 19.8.
- Browser tests: `tests/verification/ui/test_parity_forms.py`, `test_parity_tools.py`, and `test_parity_journey.py` (one path
  on the practice case through seventeen of the newer options, numbers checked against the exported CSV in plain Python).

### 22.3 Known gaps (2026-11-18)

- XML import (T4). `json_fields` has no "everything" switch (the page lists the paths from `json_keys`).
- Columns by type (`{"families": [...]}`) work in steps, not in the settings of kinds of table.
- The pivot board (`rows.pivot_table`) takes `only`, `subtotals`, `gaps` in its spec (the page does not send them yet); not `each`.
- A named value is not read inside a table's own settings; a column rename does not follow into a value of kind `column`,
  into checks or into saved steps. `GET user-checks` takes `at`; the Checks board does not send it yet.
- "Today" in `date_diff`: the day is part of the table's hash, so the table is worked out again on the next day (hours, minutes and
  seconds to today stay as worked out within the day). `current_date` typed into a formula is not followed that way.

### 22.4 Names (2026-11-18; they win over the labels quoted in earlier sections)

The full old -> new table is `.build/names.md`. Only what is shown changed: `op`, `kind`, field `name`, option `value`, API
paths and the folder `data/cases` keep their old words (the settings became `AUGER_*` with the rename, 43).
- Labels are the formal data term (SQL / pandas): Cast type, Drop columns, Select columns, Filter, Deduplicate, Cumulative sum,
  Rolling window, Lag / Lead, Percent of total, Normalize, Bin, Fill nulls, Case when; tables Union, Group by, Pivot, Unpivot,
  Explode; aggregations Sum, Mean, Median, Std dev, Count distinct, Percentile. At most three words, except place names of time
  zones and unit names of conversions. The old descriptive label is the first search synonym of its entry.
- The step `python` is "Python", the kind `python` is "Python table"; the kind `sql` sits in the group "Code".
- Join: field `how` is "Join type"; options Left join, Inner join, Full outer join, Left anti join, Right join, Left semi join,
  Cross join, each with a key `venn` in {`left`, `inner`, `full`, `left_anti`, `right`, `left_semi`, `cross`} for the page's Venn
  buttons. Pair op `nearest_before` is "As-of".
- A step's sentence (`nodes[nid].sentences[sid]`, a table's `sentence`, the comment line of its code) is the formal name and its
  settings, present tense: "Left join carriers on carrier_id", "Group by region: Sum units", "Sort by when desc".
- The user's unit of work is an "EDA" in every message ("New EDA", "this EDA"); the app is "Auger" (page title, messages,
  self-check, launcher `./auger`, which `./crossdock` runs; the exported file ends `.auger.zip`).
- Tests: `tests/qa/test_plain_words.py` allows formal terms and bans filler, analysis jargon, another product's words and
  "case" for an EDA; `tests/qa/test_identity.py` reads every user-facing string for board, path, Contour, Foundry, Pipeline
  Builder, Code Workbook, Blueprint and Palantir.

## 23. The frame: Flow, Map and the table below (2026-11-18; they win over 16 and 19.8 where they differ)

The page of an EDA (`app/static/js/views/data/index.js`): the tables on the left; on the right the bar (the table's name,
the Map | Flow toggle, Tools, Export, Settings), the view, and the table preview docked UNDER the view in both views. The
choice to dock it on the right is gone. Every divider is dragged to resize (a double click puts it back); the sizes are
kept in this browser (`auger.split.data.tables`, `.data.preview.bottom`, `.data.editor`), and so is the view
(`auger.data.view`, default `flow`). Code words such as `board`, `path`, `pb-` and `pp-` stay inside the code only.

### 23.1 The graph (`flow-layout.js`, pure; tests `tests/verification/js/data-flow.test.mjs`)

- `pipeline(table, tables, {draft})` -> `{nodes, links}`, left to right: the tables the selected one reads (column 0, one
  per row, so a join shows two lines coming together), `start` (the file, or the kind of table), one node per step (views
  included), the node being added (`new`, at `draft`), `end`; the tables made from this one hang one column to the right of
  the step they read (16.4 `at`), from row 1 down, so a split shows two lines going apart; one read whole stands after `end`.
- `place(graph, {sizeOf})`: nodes 208 x 60 unless `sizeOf` says otherwise, a column as wide as its widest node, a row as
  tall as its tallest; links are curves from the right side of a node to the left side of the next. `flowRows(table,
  effects)`: the rows leaving each node, from GET `steps/effects`; a step that is off passes its rows on; the failing step
  and every step after it have no count, and the ones after it (and the ones the server skipped) are dimmed.

### 23.2 The Flow view (`flow.js`, `graph.js`, `editor.js`, `css/flow.css`; tests `tests/verification/ui/test_path.py`,
`test_boards.py`, `test_data_panes.py`)

- A node: icon, number, the formal name (catalog label, 22.4), one line of its settings (its sentence; a view's spec in
  short), the rows leaving it, an on / off switch. A failing node is red and shows the error in place of its settings.
  The tables it reads and the tables made from it are dashed nodes; a click opens that table.
- The canvas: the pan is the browser's own scroll (wheel, trackpad, scroll bars, a drag of the empty canvas); Ctrl/Cmd +
  wheel or a pinch zooms about the pointer (30 % to 200 %); Fit, -, the zoom (back to 100 %), + at the bottom left; the
  key 0 fits. Nodes are not dragged: the layout is automatic. The selected node is kept in sight.
- "+" in the middle of every link of the chain and before End opens the add menu next to it. Its search box stays on top
  while the list scrolls; every group can be reached inside the window.
- Selecting a node: the preview below reads the rows as they leave it (`at` = the step id, `start`, or none for End), and
  the editor beside the graph (resizable) shows its head (name, number, on / off, Move earlier / later, Split in two on a
  filter, Edit, Delete), its sentence and rows, the error, and its form (`step-form.js`; a step typed by hand in the grid
  has none). A view's body (boards.js registry: chart, histogram, pivot, stats, table, checks, note) fills the editor;
  Keep / Remove on what is selected inside it adds a filter node right after it (16.5). A node being added is a dashed
  node in the chain while its form (`step-form.js`, or `table-form.js` for a join, group by, union ...) fills the editor.
  Selecting End, or a click on the empty canvas, closes the editor. A step's form opens with a click on its node (or the
  arrow keys) without taking the keyboard; a node selected by something else (Keep / Remove, a node just applied, Undo)
  shows its head and sentence, and its form opens from Edit.
- Keys while the keyboard is on the graph: arrows walk to the nearest node in that direction, Enter goes into the editor
  (on a table node: opens it; on the start: its settings), Delete / Backspace removes the step, Alt+Left / Alt+Right move
  it, / or A adds after it, Escape selects End (or cancels a node being added), 0 fits; Cmd/Ctrl+click and Shift+click
  pick several, Cmd/Ctrl+C / V copy and paste (19.8), Cmd/Ctrl+Z and Shift+Cmd/Ctrl+Z undo and redo. Escape inside the
  editor belongs to the editor.
- 200 nodes (measured in `test_two_hundred_nodes_stay_smooth`): drawn in about 0.25 s, a selection about 17 ms (worst
  under 30 ms), a pan frame about 17 ms (p95 under 20 ms). A pan or a zoom renders nothing.

### 23.3 The Map view (`views.js`, filled by its own module)

- `registerView('map', {label: 'Map', View})`: View gets `{caseId, tableId}` and is rendered with key = tableId inside
  `section.dv-path[data-view="map"] .dv-graph`; it fills it. The editor panel of 23.2 shows only in Flow; the preview
  below follows the selection in both.
- It builds on: `pipeline` / `place` (with `sizeOf` for cells taller than a node), `<Graph geo node plus reveal ... />`
  (`node(n)` is the render prop of a node's content), `<TableNode />` for the tables around it, the selection
  (`useData((s) => s.board)`: a step id, `start`, null = End) and `actions.js showBoard(tableId, id)`.

## 24. The Map view: Python mode (2026-11-18; fills 23.3)

The same graph as Flow (`pipeline` / `place` / `<Graph>`), every node a Python cell. Files: `views/data/map.js` (the view),
`code-editor.js` (the editor), `code-logic.js` (pure rules, tests `tests/verification/js/data-map.test.mjs`), `code-store.js`
(drafts, the dry run, reads), `code-actions.js` (saves, resets, Python from the add menu), `code-trial.js` (the dry run in
the table below), `code-flow.js` (Flow's Reset to form / Open in Map), `css/map.css`; backend `app/codetables.py`. Browser
tests `tests/verification/ui/test_map.py`; routes `tests/verification/code/test_code_table_edit.py`.

### 24.1 A cell

- Steps and the table's start are cells 480 px wide, as tall as their code (3 to 16 lines shown, then the code scrolls),
  what it printed (4 lines) and its error; views (chart, histogram ...) have no code and stay small nodes; the tables read
  and made are `<TableNode>`s; End is a small node. Links leave every node 19 px under its top.
- Head: number, formal name (catalog label; "Python" once code replaced a form, with the mark "Edited"), an unsaved mark,
  the rows leaving it, Discard (unsaved), Reset (`can_reset`: back to the form), Save, Run. Then the code: the read of a
  table's code (21; docs/API_ADDITIONS.md), the user's draft when there is one. Then `print()` output and the one-line error ("Line 3:
  KeyError: 'x'", without "The Python code did not run."), its line marked in the text and the numbers.
- A file's start is read only (its code reads the file); a Python table's start also lists its inputs (each removable)
  and "Add input" (tables not made from this one). Adding or removing an input rewrites `def node(...)` to one argument
  per input (`df` / `left, right` / `*tables`) when the arguments are one of those, and the starter code to the starter
  for that count.

### 24.2 Keys and actions

- In the code: Tab / Shift+Tab indent / outdent (the selected lines, or 4 spaces at the caret), Enter keeps the indent (one
  stop more after ":", one less after return / pass / raise / break / continue), Cmd/Ctrl+Enter runs, Cmd/Ctrl+S saves,
  Escape gives the keyboard back to the cell. Edits go through the browser's own undo. A wheel the code can scroll with
  stays in the code; Ctrl/Cmd + wheel still zooms the canvas.
- On a cell: Left / Right walk the cells, Enter goes into the code, / or A adds after the selected cell, Delete / Backspace
  removes the step. A cell selected from elsewhere (Open in Map, a Python node just added) takes the keyboard into its code.
- Run: a step's code on the rows just before it (POST `code/run` with `step_id`, 500 rows); a table's start through POST
  `C/nodes/preview` with kind `python` and the table's inputs (read at their steps). Nothing is saved. The table below
  shows the result (head "Run · <name>", rows of columns, seconds, "Not saved", Clear) until another node is selected,
  the table changes or Clear.
- Save: a step through PUT `steps/{sid}/code` (it becomes a Python step that keeps `from`); a Python table through PATCH
  `C/nodes/{nid}` (`params.code`, and `inputs` when they changed); any other table but a file through the table's
  own code route (24.4). Refused code shows its error and line, and the draft stays.
- Unsaved code is kept per EDA in this browser (`auger.map.drafts.<EDA id>`: `{table id: {step id | "base": {code,
  inputs?}}}`), written 200 ms after the last key and when the page goes away: it survives Flow and back and a reload. The
  bar says "● N unsaved"; Discard drops one.
- The add menu is the same as Flow's. Python adds a step (`def node(df): return df`) there and Python table a table that
  reads this one there; both then show in Map, selected. Any other operation opens its form, in Flow.
- "Download .py": the script of 21.4 (`script.py`).

### 24.3 In Flow

Flow never shows code. A Python step is a "Python" node with the first comment of its code as its line and, when it came from
a form, a Reset to form button on the node; selecting it opens no form: the editor's head has Reset to form and Open in Map.
A Python table's start has the same two (its "Settings" open it in Map). Fix on a failing Python step opens it in Map.

### 24.4 A table's code (`app/codetables.py`)

- Routes, listed in docs/API_ADDITIONS.md: the code of a table changed (`code`, body `{"code"}`) and reset (`code/reset`).
- Changed: the table becomes kind `python` with that code, keeping its inputs and the step each
  is read at; a table of another kind keeps `"from": {"kind", "params"}` (not part of the hash). Code equal to the
  generated code changes nothing; code that does not run is refused (400 `python_error`); a file's table is refused. One
  undo step. Answers the state and `"code"`: the base entry, whose `can_reset` is true when `from` is there.
- Reset: kind and params back from `from` (checked again on the inputs it has now; a query's
  inputs follow its SQL); 400 for a table that was code from the start. The rows, their identities and order are the
  form's again (same hash).

### 24.5 Measured (`test_sixty_cells_stay_smooth`, 60 cells)

Open about 0.55 s; selecting a cell about 33 ms to the frame after it shows (two frames); a key typed into a cell about 17 ms
to its coloured frame; a pan frame about 17 ms. A cell is drawn again only when its own props change.

### 24.6 pandas | SQL (code phase 2026-11-18; wins over 24.1 to 24.4 where they differ)

The owner: "the python should be pandas and sql as options, not sql in pandas or python". Routes and shapes:
`.build/code-contract.md`. Page: `views/data/code-lang.js` (pure; tests `tests/verification/js/data-map-lang.test.mjs`),
`code-store.js`, `code-actions.js`, `code-editor.js`, `map.js`, `css/map-lang.css`; browser tests
`tests/verification/ui/test_map_lang.py`.

- The switch: a segmented "pandas | SQL" in the Map bar (`.mp-bar .mp-lang`, beside "Download .py" and "Download .sql"),
  default pandas, kept per EDA in this browser (`auger.map.lang.<EDA id>`). Every cell of a form is fetched in that
  language (GET `C/nodes/{id}/code?lang=`). The bottom table stays docked and follows the selected cell.
- A cell's language: the entry's `lang`; before the server answers, the cell's own (a step of op `python` or a table of
  kind `python`: pandas; the step op `sql` or the kind `sql`: SQL), else the switch. Code the user wrote keeps its
  language whatever the switch shows; its head shows a badge with that language (`.mc-edited.mc-lang[data-lang]`,
  "pandas" / "SQL"; filled, `.is-other`, while the switch shows the other one) next to the formal name of the form it
  came from ("Filter"; "Python" / "SQL" / "Python table" / "SQL table" for code written from the start; no badge where
  it would repeat the name, as on an SQL step). The "Edited" mark is gone: the badge is it.
- Colouring by the cell's language: Python (24.1) or SQL (keywords in any case, `'strings'` with `''` inside, `-- `
  and `/* */` comments, numbers, `"quoted names"` in their own colour `--tk-q`). Enter in SQL keeps the indent, one
  stop more after a line ending in "(".
- Run, Save, Reset and Discard act in the cell's language. Run: POST `code/run` with `lang` (a step), or POST
  `C/nodes/preview` with kind `python` (`params.code`) or `sql` (`params.sql`) for a table's start. Save: a step through
  PUT `steps/{sid}/code` `{code, lang}` (pandas: op `python`; SQL: op `sql`; both keep `from`); a Python table through
  PATCH `params.code` (and `inputs`), a SQL table through PATCH `params.sql`, any other table but a file through PUT
  `C/nodes/{id}/code` `{code, lang}`. Reset (back to the form) drops the cell's drafts in both languages. An SQL error
  reads like a Python one: "Line 3: ..." without "The SQL did not run.", its line marked.
- Drafts are kept per language: `auger.map.drafts.<EDA id>` (pandas, the key drafts had before) and
  `auger.map.drafts.<EDA id>.sql`. A draft of the other language waits, unshown, until the switch shows it; "● N
  unsaved" counts the cells that show one.
- The add menu's SQL (step op `sql`) is added at once with `SELECT *\nFROM input\nORDER BY __ord\n` and shown in Map,
  selected, as Python is.
- Flow: a step the user rewrote from a form is a "pandas" or "SQL" node (`boards.js boardLabel`, `code-lang.js
  codeTitle`), its line the first comment of its code, with Reset to form on the node and Reset to form / Open in Map in
  the editor's head; no form opens for it. A table rewritten from a form is a "pandas" / "SQL" start node the same way.
  A Python step written from the start stays "Python".

## 25. Nodes, the list of tables, the palette (2026-11-18; they win over 23.2 where they differ)

Code: `views/data/node-words.js` (pure; tests `tests/verification/js/data-node-words.test.mjs`), `node-commands.js`,
`step-reads.js`, `css/nodes.css`. Browser test: `tests/verification/ui/test_catalog_flow.py` (every entry of the catalog driven once
through the graph; the table of results is `.build/flow-coverage.md`).

### 25.1 What a node says

- The one line under a node's name is the server's sentence (22.4) without the name the node already shows (`nodeSummary`):
  "Cast type: units to decimal" -> "units to decimal", "Sort by units desc" -> "by units desc", and for a name of a verb and a
  plural "Drop column weight_uom" under "Drop columns" -> "weight_uom". A sentence that says only the name gives way to the
  catalog's `sentence` (its full stop dropped). The editor beside the graph shows the whole sentence.
- The state answers every table's own sentence: `nodes[id].sentence` (`nodes.describe`: "File shipments.csv", "Left join
  carriers on carrier = Carrier Name", "Branch of shipments"). The start node of a table shows it the same terse way.
- A join that repeats rows of its first table (the engine's `grew`, 3.3) shows a small mark before its rows (`.pb-grew`,
  "Repeated rows"), only for a left or inner join: a right, full or cross join has more rows by its nature (`repeatsRows`).
- Typed rows (`add_rows`) keep their form: their node offers Edit and its rows can be changed and saved (`hasForm`).

### 25.2 The list of tables (`tables-pane.js`, `tableTree`)

Every file, each followed by the tables made from it one level in (12 px per level, at most 4), under the table each reads first
(a split's two halves together), then the made tables that read no table (a series, an empty table, SQL). Each line: the kind's
icon (`tableIcon`: branch = the filter's, lookup = link, series = hash, Python and SQL = code ...), the name, rows × columns.
Choosing one opens its graph. Selectors: `li[data-depth] > button.dv-list-item[data-table][data-kind] .dv-list-icon`. The size
reads smaller than the name, so that the two halves of a split can be told apart in the pane's 200 px.

### 25.3 Reads at a step

Every read of a table at a step (rows, columns, profile, values, aggregates with `at`; `steps/preview` of a step) waits for the
changes on their way (the store's `busy`) and is not sent about a step that is gone by then (`step-reads.js whenStepIsThere`; it
rejects like a read replaced by a newer one). An Undo right after a node was applied asks nothing about the node it takes back.

### 25.4 The palette and the keys list

- Palette (provider `data.nodes`, `node-commands.js` / `commandList`): Map view or Flow view (the other one), Fit (0), Hide tables
  / Show tables (T), Column facts (I); with a node selected (they lead while nothing is typed): Edit node, Turn off node / Turn on
  node, Move node earlier / later, Split in two (a filter), Delete node. Everything else stays where it was (toolbar.js, path-tools.js,
  the shell). The words of other tools lead to the formal names (palette.js: vlookup -> join, append -> union, melt -> unpivot,
  summarize -> group by, distinct -> deduplicate).
- Keys list (?): besides the registered keys, Fit (0, also from nothing focused), Select row (Shift+Space), Delete selected rows
  (Cmd/Ctrl+Backspace) and Apply form (Cmd/Ctrl+Enter) are listed by their formal names; "Close form", "Rename table", "Tables".
- A chart reports `data-ready="true"` only once it is drawn (`charts/echart.js` sends the DOM event `chartdrawn` when a drawing is
  finished; `charts/index.js` sends it for a chart drawn as HTML).

## 26. Closing the page wave (2026-11-18; they win over 23 to 25 where they differ)

- Definition of done: `tests/verification/ui/test_journey.py`. The practice EDA (the test fixture
  `tests/fixtures/late_deliveries`, 27) by clicking: four files in; Deduplicate
  (24,034 rows); a Histogram whose spellings are merged; a Left join with carriers picked from the Venn row (Inner join
  tried first: 216 rows fewer); Computed column `late`, Filter Delivered, Stats (late 8.8% of 23,493); a Pivot table of
  mean late by carrier and origin_dc, its cell Kestrel Logistics x Reno NV kept; a Chart of late by week (the jump at
  2026-03-09); Filter since 2026-03-09, Stats (47.2% of 1,334); Group by carrier and origin_dc, the answer in one row.
  Then Map: the since-filter's cell edited to a later date, run (the table below shows the run), saved; in Flow it is
  a Python node, and Reset to form gives the Filter and the same rows back. The table exported as CSV and the
  downloaded script (`<table name>.py`, run on its own with the practice files) agree cell by cell. The table at the
  bottom is checked after every stage; every wait is timed (none over 2 s). `tests/verification/container/journey.py`
  makes the same nodes over HTTP (also inside a container without a network).
- Labels made formal at the close: the rows of a Group by form are "Aggregation N" ("Aggregations", button
  "Aggregation"); a chart's Y calculation offers Count, Sum, Mean, Median, Min, Max, Count distinct, and names a
  series "Sum units", "Mean weight", "Count distinct carrier"; the Stats view's columns are Non-null, Null, Distinct,
  Min, Max, Mean, Q1, Median, Q3, Mode; the column facts say Non-null, Distinct, Min, Max, Median, Mean; a box plot's
  tip Min, 25%, Median, 75%, Max. The names a Group by or a pivot gives its new columns ("Rows", "Average late", "Total
  units") are data, kept as they were so that saved pipelines keep working.
- The self-check (`GET /api/selfcheck`, `./auger check`) has 10 lines since 27 (12 before); "Round trip: Python" writes a
  filter of the throwaway EDA as Python, changes it (6 rows kept, worked out by hand), saves it as a Python step and
  resets it to its form (30 rows, the same hash).

## 27. No practice dataset (clean-up wave 2026-11-18; wins over earlier sections)

- The app ships no data of any kind. Gone: the sample route (`/api/cases/sample` now answers 404), `cases.create_sample()`, the start
  page's "Practice EDA" button, the self-check's two practice lines, `COPY sample_data/...` in the Dockerfile and its
  `.dockerignore` line, and the demo pages of `app/static/dev/` (kept under `.build/retired/dev/`). The start page has
  two buttons: Import, New EDA.
- The self-check has 10 lines: Database, Data folder, then a round trip on a table made in code with neutral names
  (`item, part, flag, day, amount`; parts Alpha and Beta; `flag` is yes on 30 of the 60 Alpha rows and 6 of the 60
  Beta rows): add a file, a step, undo, a pivot table, a chart, a file, Python; then Speed.
- Hints never name a dataset: the empty-SQL hint says "Write one SELECT that reads a table by its name: select * from,
  then the name."; the overflow hint says "Convert the column to a decimal number first: CAST(column AS DOUBLE), with
  its own name."
- The former practice EDA "Late deliveries" is one test fixture among many: `tests/fixtures/late_deliveries/`
  (shipments.csv, lanes.csv, carriers.xlsx, dc_daily.csv, PROMPT.txt, truth.json) and its generators
  `tests/fixtures/generate.py`, `generate_costs.py`, `generate_noise.py`. Tests make the EDA through the HTTP API with
  `tests/fixtures/practice.py`: `make_practice(client)` (TestClient), `make_practice_case()` (in-process),
  `make_practice_live(base_url)` (browser and container tests). New tests use made-up tables of their own.
- `tests/qa/test_no_practice.py` fails when a file name, column name or distinctive value of that fixture (read from
  the fixture files) appears in `app/` (vendor left out), the Dockerfile, `.dockerignore`, `compose.yaml` or the
  launchers. The analysis / deck backend the page no longer calls (`app/explore*.py`, `deck.py`, `pptx_export.py`,
  `stats.py`, `checks.py`) is an explicit exception until the owner decides whether it goes (HANDOFF.md, open questions).

## 28. The page's locale: numbers, lists and dates as people type them (clean-up wave 2026-11-18; wins over earlier sections)

`app/static/js/locale.js` is the one place of the page that knows the locale. It follows the browser's language
(`navigator.language`); words on screen stay English, only how numbers, dates and lists are written follows it. Every
Intl call of the page goes through it (`numberFormat`, `dateFormat`); month and weekday names come from Intl.
- Typed numbers (number fields, a condition's value, a value a cell becomes, If / else results, named values, bin edges,
  grid cells and Add rows of number columns): "2.5" and "2,5" are both 2.5 in every locale - "2,5" never becomes 25.
  Both marks in one number ("1.234,5", "1,234.5") read one way anywhere. A group of three after a single mark
  ("1,234", "1.234") follows the locale: its decimal mark makes it a decimal, its group mark a group; where the locale
  has neither (a "." in fr-FR or sv-SE, a "," in de-CH) the box refuses it with both readings, "Ambiguous: 1234 or
  1,234", and the form is not filled. Spaces (also no-break and narrow), ' and ’ group; Indian groups (1,23,456.5);
  a leading + - or −; 1.5e3; digits of any script (full-width, Arabic-Indic, Devanagari ...). A box shows a number
  with the locale's decimal mark and no groups, so what is shown reads back as itself. What cannot be read is said
  under the box ("Not a number"), never dropped or guessed. The page sends plain JSON numbers (or, for grid cells,
  plain digits "2.5") to the server.
- Lists in one box: "a, b, c", "a; b; c" or one per line; a ";" anywhere makes commas part of the values; "double
  quotes" keep a separator inside one value ("Smith, John"), "" a quote. In a locale whose decimal mark is "," a comma
  between two digits of a number list is that mark ("2,5; 3,5" and "2,5, 3,5" are two numbers); placeholders show the
  locale's separator ("5; 10; 20" in de-DE).
- Is in / Not in: the values offered are searched on the server over every value of the column (POST
  C/nodes/{id}/values with the "contains" filter, or `q`), the list says "200 of 261" when it shows part of them, and a
  typed or pasted value that is in no row can be added as it is ("Add"; Enter takes the first value found while there
  is one).
- A condition on a date-time column has a date-and-time box with seconds and sends "YYYY-MM-DD HH:MM:SS[.fff]".
- Cast type starts from the table's own inference: the column's own Cast type spec, else the other columns of the
  table when they agree (day first, decimal comma), else the locale (day before month in its dates; decimal mark ",").
  Number options: "Ignore currency signs and group marks" (clean), "Decimal comma (1.234,5)", "Read 45% as 0.45".
- Money: a "Currency" number format (the chart option is called Currency, no longer "$") shows the column's own
  currency - `currency` of its Cast type spec or of the column (an ISO code or the sign as written), or the one typed in
  the chart's options - placed the locale's way; without one it shows the amount alone, never a "$" nobody wrote.
- CSV (pivot view): a byte-order mark, ";" between cells and "," as the decimal mark where the locale writes decimals with
  ","; Copy (pivot, chart data) writes numbers with the locale's decimal mark. File names keep letters of every script;
  only / \ : * ? " < > | and control characters become "_". A pivot holding more rows than the view read says so on
  Copy and CSV ("First 1,000 of 12,345 rows").
- Display: numbers, percentages, dates ("Mar 9, 2026", "9. März 2026", "2026年3月9日") and times (24-hour, seconds and
  their fraction kept in the grid) in the locale. A whole-number column prints without group marks when it holds ids, or
  when every value is from 1900 to 2100 within 200 years (years) - decided by the values, never by the column's name.
- Placeholders are made of the user's own columns (a formula box shows `a * b` of the table's first number columns) or
  are empty; no word of any dataset.
- Tests: tests/verification/js/locale.test.mjs (en-US, de-DE, fr-FR, en-IN, pt-BR, sv-SE, ja-JP, de-CH, ar-EG, hi-IN),
  tests/verification/rows_api/test_values_search.py, tests/verification/ui/test_locale.py (Playwright contexts with
  `locale`: what the server receives for "2,5" and "1.234,5").

## 29. Limits are settings (clean-up wave 2026-11-18; wins over earlier sections)

- Every limit a user can meet with ordinary data (rows, columns, cells, characters, seconds, memory, sample sizes) is a
  `Limit` in `app/config.py`, read once from `AUGER_<NAME>` with today's value as its default; a value that is not a
  number or is outside the limit's range stops the start with a message naming the setting. `docs/SETTINGS.md` lists every
  one (written by `tools/settings_doc.py --write`, which also writes the commented examples in `compose.yaml`;
  `tests/qa/test_settings_doc.py` fails when they differ). A module reads a limit as `limits.NAME` (copied into a constant
  at its top, so tests can still set the constant). Format limits of Excel stay constants.
- A message that reports a limit names the number and the setting: `limit_said(name)` -> "60 seconds
  (AUGER_BUILD_SECONDS)". A read or build stopped by its time says "That took longer than 30 seconds
  (AUGER_READ_SECONDS)." (`sqlutil.time_limit(cur, seconds, setting, said)`); memory names `AUGER_MEMORY`.
- Where a limit cuts what is shown, the answer carries a short note the page shows, no sentence: JSON keys
  (`POST .../json_keys` "note": "First 1,000 of 5,230 cells (AUGER_JSON_SAMPLE_CELLS)"), a scatter (`"note"`: "2,000 of
  48,210 points (AUGER_CHART_POINTS)"), Find value (`GET C/search` "not_searched", "note": "Not searched: 3 columns over
  3,000 values (AUGER_SEARCH_VALUES_MAX)", shown as the first line of the palette's finds), print() of Python
  ("[first 200 of 1,340 lines (AUGER_PY_PRINTED_LINES)]"), pickers ("First 200 of 1,340 options
  (AUGER_PICKER_OPTIONS)"), the Pivot view ("· first 1,000 (AUGER_PIVOT_ROWS_MAX)").
- The settings route (`/api/settings`, docs/API_ADDITIONS.md) answers every limit with its value; `app/static/js/limits.js` holds the page's copy (today's
  defaults until `loadLimits` has read the server's, at boot) and the page reads `LIMITS.NAME` where it is used: paste
  size, header chart, pickers, Table / Pivot / Histogram views, chart measures and axis values, SQL rows, name lengths,
  Find value, the upload refusal.
- A step made by a form whose numbers overflow says so without the hint for typed SQL (no column is named that the step
  does not have); formulas, updates, filters and SQL keep the hint (`db_error(..., typed=False)`, `steps.TYPED`).

## 30. Reading files of any language and layout (clean-up wave 2026-11-18; wins over 6 and 1.5)

Owner of this section: import and type detection (`app/locale_words.py`, `app/typeparse.py`, `app/infer.py`,
`app/readers.py`, `app/ingest.py`). Tests: `tests/verification/ingest/test_generality_types.py`, the generality battery.

- Words. Every word list import reads with lives in ONE data module, `app/locale_words.py`: yes / no (long forms and
  one-letter forms), blank words ("N/A", "k.A.", "s/d", "b.d.", "n.v.t." ...), totals labels, units-row words, month and
  day names (genitive and partitive forms, abbreviations), currency letter signs and ISO 4217 codes, column-name words
  (identifier, quantity, date) - for English, German, French, Spanish, Italian, Portuguese, Dutch, Swedish, Danish,
  Norwegian, Polish, Turkish, Czech, Finnish; spellings without accents are added ("nao", "hayir"). A word two languages
  give different meanings is left out. The user adds words with a JSON file named by `AUGER_WORDS` (keys `yes`,
  `no`, `blanks`, `totals`, `units`, `months` {"1": [...]}, `weekdays` {"1" = Monday: [...]}, `currency_signs`,
  `currency_codes`, `id_words`, `id_endings`, `measure_words`, `date_words`); it is checked when the app starts and a
  file that cannot be used stops the start with a sentence naming the setting.
- Values first. A column's type comes from its values; a column name is only the second signal or the tie-break
  (a column of plain positive digits under "Kundennummer", "n° client" or "order_no" stays text; under "Menge" or
  "Gesamtbetrag" it is a number; negative or decimal values are numbers whatever the name). Names are split on letters
  and digits of any script; compound words count by their ending ("Kundennummer", "Lieferdatum").
- Declared types win (agent infer, 2026-11-18; G08 of .build/generality-blind.md). A type the FILE declares - a Parquet /
  Arrow type, a JSON number or true / false (not a JSON string, even one DuckDB reads as a date), a number, date or
  yes/no cell of an Excel or Numbers sheet - is the column's family, whatever its name or the shape of its digits
  (`app/declared.py`; the sheet's registry dict keeps `"declared"`: per raw column None or [family, first row, last
  row, nearest other cell above, nearest other cell below]). It holds for a source table when every filled cell of the
  column in its data rows is of that kind; a header, titles and footnotes above or below are fine, a text cell among
  the data ("n/a") is not, and such a column is read from its values like a CSV column. Only whole numbers of
  AUGER_ID_DIGITS digits or more stay text (precision). A declared number that its name or digits would have kept as
  text gets a `declared` note (level note, fix: read it as text).
- The name rule, decided (G08). For TEXT cells only, the name (identifier words of app/locale_words.py) breaks a tie
  between "whole numbers" and "an identifier" - not when the values are quantities: a value below zero, a value with
  decimals, or values that repeat (fewer than AUGER_ID_DISTINCT_PERCENT different) from single digits up (lengths
  varied, no one length in 90 % of the cells) and fill less than AUGER_ID_FILL_PERCENT (50) of the whole numbers from
  the smallest to the largest ("7, 3, 99, 12" again and again). Keys repeat too, but fill their range (customer 1 to
  50) or keep a length of their own (postal codes 94105 and 2134): those stay text by their name. Such a number gets
  a `measures` note (level note, fix: read it as text). Other name rules of infer.py, each a tie-break only: a quantity
  name keeps leading zeros and the one-length rule from making an identifier ("007" under "units"); a date name lets
  spreadsheet day numbers be dates; an identifier name keeps packed digits (20260315) from being dates; an identifier
  name marks a text column `"id": true` (a label, it changes no type).
- Yes/No: a column of yes and no words of any of the languages (ja / nein, oui / non, sí / no, tak / nie, evet / hayır
  ...), y / n, or t and f together. One-letter forms of other languages (S / N, J / N) are read when the user sets the
  type, but do not make a column Yes/No by themselves. The step compiles each column with `list_contains` (never an
  IN list: DuckDB 1.5 ran out of memory from about 250 such columns).
- Money: any currency sign of the Unicode category Sc (less the cent and mill signs), letters before a dollar sign (US$,
  NZ$), the letter signs of the word module (kr, zł, Kč, Ft, lei, TL, Rs ...), the usual codes in any case (USD EUR GBP
  ...) and every other ISO 4217 code in capitals, before or after the number; Indian grouping (1,23,456.50). TypeSpec
  `"currencies": ["SEK"]` names the codes beyond the usual ones that a column uses (infer.py sets it); parse_sql takes
  those and the usual ones. Several currencies (G13, agent infer): a column whose cells name two currencies or more
  ("$12.50" beside "€9.99"; "12,50 €" beside "3,20 £"; USD / EUR / JPY codes) STAYS TEXT with a `mixed_currencies`
  note (amber, shown at import: "amount stays text: 4 currencies, $ (12 cells), € (12 cells) ..."; "currencies",
  "show" = the rows not in the commonest one, a fix that reads it as numbers with the signs dropped), so Standardize
  units with typed rates converts it. One cell of another currency in a long column is enough: adding it would mix
  currencies and blanking it would lose a value. One currency (in any of its spellings: $, US$, USD; cells without a
  sign count as it): a number, and TypeSpec `"currency"` names it - the sign or code the column writes most ("$", "€",
  "kr", "CHF") - which changes nothing in parse_sql; the page's charts (views/data/locale-forms.js columnCurrency)
  and the table below (views/data/money-columns.js withCurrency -> js/grid.js displayText) show it where the locale
  puts a currency sign, decimals with two places. Not written when the column has more shapes than AUGER_TYPE_SHAPES.
- Dates: month and day names of the languages above ("15. März 2026", "15 de marzo de 2026", "lunedì 15 marzo 2026")
  are read once put in English; TypeSpec `"month_names": {"märz": 3}` and `"day_names": {"montag": 1}` list the words a
  column uses (infer.py sets them), so the step reads them anywhere. Day or month first when every part is 12 or less:
  another date column of the table decided by its own values, the order that goes against the table's other date
  columns on fewer rows, dates written with points, a file separated by ';' or a table that writes decimals with a
  comma - in this order; nothing of these: the column stays TEXT with a `day_or_month` note (amber, `day_first`: null,
  both readings as `fixes`), and the user picks the order in Cast type. Never guessed silently.
- Time zones (replaces "detected and reported only"): a time with an offset (+02:00, -0800, Z) or an abbreviation of the
  tz database with one meaning (CET, EDT) is read as UTC; a zone name (Europe/Berlin) is converted by the tz database,
  summer time included; an abbreviation of several meanings (CST, IST, PST) is settled by the column's other zones (PST
  next to PDT is US Pacific; IST next to GMT is Dublin) into TypeSpec `"zones": {"PST": -480, "Europe/Berlin": "tz"}`,
  else its cells keep their clock as written and the `time_zones` note (amber) says how many (`kept`).
- Spreadsheet day numbers count as dates from AUGER_SERIAL_FIRST_YEAR to AUGER_SERIAL_LAST_YEAR (1990-2050), and
  only under a date name (fecha, Datum, data ...): the values alone are a tie. Not for number cells a workbook
  declares: a spreadsheet writes a date as a date cell, so its number cells stay numbers.
- Totals row (replaces "when both signals agree"): its label is a totals word of any language and its numbers are the
  sums of the rows above within 0.5% in half of the number columns; or, whatever its label, its numbers are those sums
  exactly (half a cent) in every number column it fills, two at least where the table has two, under three rows or
  more, with at most one text cell. Sums are read with the decimal sign the column uses.
- A sheet of several blocks (replaces "load the largest block and warn"): every other block of two columns or more and
  enough rows (rows under two or more blank rows, or columns beside a blank column) is a table of its own, named by its
  title line (a lone cell above its header) or "<sheet> - <n>". `readers.load_file` gives them in the sheet's
  `"blocks": [{"number", "name", "guess", "titles", "footnotes", "totals_rid", "warnings", "rows", "cols", "sentence"}]`;
  the receipt counts their rows as "in other blocks". A sheet with AUGER_SHEET_BLOCKS gaps or more is one block
  (warning names the setting). Known limit: the import settings of such a table start from the first block's guess
  when its header row is moved to a row the reader did not find.
- Units row: units of every language of the word module, Sc signs and ISO codes ("Stk.", "€", "szt.", "kpl").
- 1.5 amended: a datetime travels as "YYYY-MM-DD HH:MM:SS" and with its fraction of a second when it has one
  ("2026-03-15 14:05:33.123", trailing zeros dropped).
- Limits (app/config.py, `TYPE_LIMITS`, docs/SETTINGS.md): AUGER_FILE_COLUMNS, LINE_CHARS, RECORD_CHARS, SNIFF_LINES,
  LAYOUT_ROWS, HEADER_ROWS, SHEET_BLOCKS, TOTALS_COLUMNS, TYPES_SECONDS, RAW_ROWS_MAX, FILE_NAME_CHARS, TYPE_FIT_PERCENT,
  TYPE_HINT_PERCENT, TYPE_SHAPES, TYPE_CELL_BYTES, ID_LENGTH, ID_DISTINCT_PERCENT, ID_MIN_VALUES, ID_DIGITS,
  DATE_FORMATS_MAX, SERIAL_FIRST_YEAR, SERIAL_LAST_YEAR, ID_FILL_PERCENT. Notes that report one name it: rejected lines ("longer than
  8,000,000 characters, set by AUGER_LINE_CHARS"), type detection stopped by its time, a shortened file name, no
  header row in the first N rows, totals checked in the first N number columns.
- Wide files: type detection reads a source of more than 50 columns 50 at a time (fewer for long tables: at most 5
  million cells in a temporary table), and the reader sorts row ids only, never rows of many columns. Measured
  (in-process, 200 rows, 2 threads, AUGER_MEMORY=1GB): 250 columns 1.2 s / 231 MB peak, 1,000 columns 4.4 s /
  463 MB, 2,000 columns 10.5 s / 805 MB (before: 14.9 s at 1,000 columns, and an out-of-memory failure at 2,000).

## 31. Page polish and the last formal words (clean-up wave 2026-11-18; wins over earlier sections)

Owner: agent polish. Tests: `tests/verification/core/test_naming.py`, `tests/verification/ui/test_polish.py`,
`tests/verification/js/{data-graph-open,data-menu-columns,grid-typeahead}.test.mjs`.

- First open of a graph (`graph.js` `firstShow`, `leadOf`, `FIT_LEAST` = 0.6; Flow and Map): a graph that fits the room at
  100 % shows as it is; one that fits at 60 % or more is fitted (a join of two inputs and three steps opens at about 75 %
  at 1440 wide); a larger one stays at 100 % with its first node in sight (the first table read, else the start), and the
  selection, when one was chosen, is brought into sight after it. Until the person scrolls, zooms, clicks or presses a
  key, a room that changes size places the graph again by the same rule. Fit / 0 and the zoom buttons are unchanged.
- The add menu (`add-menu.js`, `add-place.js`, `menu-columns.js`): its groups stand in columns, each group whole in one
  column (the tallest column as short as it can be), so every group, the last one too, can be scrolled to inside the
  menu. It opens under the row of nodes its + sits on when it fits there, else over it, else on the roomier side (the
  list scrolls), never over that row and never over the table at the bottom (Popover `place`).
- The list of tables (`tables-pane.js`, `css/polish.css`): the pane starts at a sixth of the window, from 200 to 240 px
  (240 at 1440 wide; then the user's width, kept in this browser); a name comes first and its size goes under it when
  both do not fit one line; a name longer than the line goes on over a second line, one longer than two lines is cut
  with "…", and the item's tooltip holds it whole, with the kind of table.
- The join type picker in dark: the pictures not chosen are drawn in `--ink` with a half-strong fill (about 4.6:1).
- Typing into the table the moment it opens (`grid-typeahead.js`): the grid draws its rows as placeholders before the
  first page arrives; keys typed into such a row are kept and typed into the cell once its row is there (the editor
  opens with them; an Enter or Tab typed meanwhile saves). Escape or another cell lets them go; after 10 s they are let go.
- Formal words:
  - Filter operators (the condition rows of Filter, Case when, checks): =, ≠, >, ≥, <, ≤ (the same for numbers and
    dates), Between, In, Not in, Contains, Not contains, Starts with, Ends with, Regex, Is null, Is not null. The ops in
    the Filter model are unchanged. The server's sentences of a filter say the same operators since section 41 ("units > 30").
  - Sort: the column menu says Sort ascending / Sort descending (and Clear sort); a chart's sort Descending / Ascending.
    The column menu's "Add column after" is "Computed column" (the catalog's name of the step it opens).
  - Checks: the label of a check is its catalog name and its settings: "Primary key: id", "Unique: a, b", "Not null:
    carrier, units", 'Accepted values: status in ("open", "shut")', "Between: units 1 to 10", "Between: units >= 1",
    "Row count: >= 30000", "Row count: 1 to 10", "Row condition: <the condition>".
  - New aggregation columns (`app/measures.py` NAMING 2), the function's name and the column's: sum_x, mean_x, median_x,
    min_x, max_x, count_x, count (rows), count_distinct_x, p90_x, p25_x (p2_5_x for 2.5), stddev_x, var_x, first_x,
    last_x, mode_x, list_x, list_distinct_x, product_x, weighted_mean_x_by_w, arg_max_x_by_y, arg_min_x_by_y, corr_x_y,
    slope_x_y; a share of a yes / no column share_x, else "share where <condition>"; a ratio "sum_a / sum_b"; a number
    with a condition "<name> where <condition>". A chart's own series names are the page's ("Sum units").
  - Migration (`app/naming.py`): a recipe without the key `"naming"` was saved before; when it is opened, undone to or
    redone to, every Group by with numbers "for every column" and every Pivot table with more than one number (also the
    form of such a table that became Python code, its `from`) gets `"naming": 1` in its params, the recipe gets
    `"naming": 2` and is written out. A table with `naming` 1 names its new numbers the old way ("Total units", "Average
    late", "Rows"), also when it is edited later (`nodes.update_node` keeps the pin); a Group by's listed numbers keep
    the names stored with them anyway. New tables, also in an old EDA, are named the new way. `naming` takes 1 or 2.
- Decisions on open items: a view step's `params.height` (16.1) is still accepted and kept, so recipes saved before load,
  and read by nothing (a view fills the editor). While a step is being added, the node before its place is selected, so
  the table below shows the rows going into it (the start for the first place, End for the last). A view (chart,
  histogram ...) picked from the add menu in Map shows Flow at once, selected, its body in the editor.
- Cast type (`locale-forms.js castSpec`): a type changed within its group keeps how the text is read: dates and date-times
  keep formats, day first, month and day names, zones, unix; whole and decimal numbers keep clean, decimal comma,
  percent, currencies.

## 32. Filtering from the data (clean-up wave 2026-11-18; wins over 12.2, 16.5 and 19.8 where they differ)

Owner: agent filters. The owner's ask: "i should be able to click on a column and apply filters, or select histogram to
filter to those sets". Code: `js/views/data/filter-logic.js` (pure; tests `tests/verification/js/data-filters.test.mjs`),
`js/views/data/column-filter.js`, `js/grid-filters.js`, `css/filters.css`, hooks in `grid.js`, `preview.js`, `menus.js`,
`board-histogram.js`, `panel-column.js`. Browser test `tests/verification/ui/test_filters.py` (a made-up table of its own).

- One model for every entry point: what is picked in the data is kept or removed by ONE Filter node (`filter`, params
  `{where, mode: "keep" | "remove"}`, SPEC 2.1) right after the selected node (End: at the end; the start: first), which
  is then selected, so the table below shows its rows; one Undo takes it back. Nothing sets a filter that only changes
  the view any more: the cell menu, the column facts and the header's bars add the node. The search box and the
  palette's Find value still narrow the view (the "N of M" line with Keep / Remove / Clear), as searches.
- The params are those the Filter form writes: In / Not in lists (`{col, op: "in" | "not_in", value: [...]}`, a null in the
  list is the blank cells), Between (`[lo, hi]`, either end null), the bars of a histogram as `{all: [>= lo, < hi]}`
  (neighbouring bars one range, others `{any: [...]}`), Is null / Not null; several columns of picked cells are an AND
  (`{all: [one In list per column]}`). A date bar of the Histogram view is written as its period: `>=` its first day,
  `<` the first day of the next one.
- The column filter: every header of the table below has a filter button (top right; shown on hover, on a picked column,
  and filled in the accent while a filter node on the column is in reach). Also the column menu's Filter, and Alt+Down on
  a header or a cell (keys list: "Column filter"). It opens under the header (over it when the room below is short):
  - text, yes / no and any other column: the column's values with their rows, most rows first, searched on the server
    through the values route (`q`; every value, not only the listed ones), check boxes, All (tri-state; while a search is
    on it ticks what the search found), Null. When the list is cut it says so ("First 200 of 900 values
    (AUGER_VALUES_LISTED)"); All ticked writes Not in of what was left out, so the values not listed are kept too.
  - number and date columns: Range (default) or Values. Range is the histogram of the column (POST `histogram`; click a
    bar, Cmd/Ctrl+click adds, Shift+click spans from the last one, drag), Min (≥) and Max (≤, or < while the end is a
    bar's edge) typed the locale's way (`locale.js readNumber`; dates as `date` / `datetime-local` boxes), Null, Not null.
  - Keep / Remove (Cmd/Ctrl+Enter keeps); Escape closes from anywhere and goes no further.
  - In reach: the selected node when it is an enabled filter whose where holds a piece for this column the popover can
    show (End: the last step), else the node right after the selected one. The popover then starts from that piece,
    reads the values or bars of the rows going INTO that node, and Keep / Remove change that node (its piece for the
    column, its mode) instead of adding one; Delete filter takes the piece out (the node goes when nothing is left).
- The bars of a header's small chart: click a bar, Cmd/Ctrl+click adds or takes out, Shift+click spans, drag; a small
  Keep / Remove with the rows of the picked bars stands under the header (`.cf-mark`). Numbers and dates: the profile's
  bars `[lo, hi)`; text: the most common values (In), the last bar "the rest" as Not in of the bars not picked, null
  included. A click on the chart neither sorts nor selects the column. Escape lets go.
- Cells of the table below: click, Cmd/Ctrl+click (adds or takes out; the cell clicked before stays), Shift+click (the
  block from the last cell clicked), drag; picked cells are drawn in the accent, and the head of the preview says how
  many with Keep / Remove (`.dt-picks`). A plain click on one cell picks it quietly (the grid's focus shows it). A pick
  holds at most AUGER_PICK_CELLS cells (10,000); rows not loaded are not read. When a pick covers more cells than it
  holds the head says "N of M cells" (and names the setting when the limit cut it).
- The cell menu: Keep / Remove the cell's value (an In list of one), or of all picked cells when the cell is one of them
  ("Keep 3 cells").
- Histogram view: Shift+click picks every bar from the one clicked last.
- Column facts: a click on a value (or its box, or Enter) ticks it; a drag across the histogram picks those bars; Keep /
  Remove add the node (Merge into... stays).
- Selectors: `.cd-head-filter[aria-pressed]` (`.cd-filtered` on its header cell), `svg.cd-mini .cd-mini-on`,
  `.ag-cell.cd-cellpick`, `.dt-picks`, `.cf-mark`, `.cf-pop[aria-label="Filter <col>"][data-edits=<step id>]`, `.cf-values
  .cf-value`, `.cf-all`, `.cf-bars .cf-bar[data-i]`, `input[aria-label=Min|Max]`, `.cf-null`, `.cf-not-null`,
  `[data-act=keep|remove|delete|unpick]`.

## 33. pandas: every step as plain pandas (code phase 2026-11-18; agent pandas; wins over 21 and 24 where they differ)

The owner (16:25): "the python should be pandas and sql as options, not sql in pandas or python". With the Map switch on
pandas (24.6) every step's cell is plain pandas 3: no SQL string, no `sql(...)`, no duckdb. Contract (routes, entry
keys, shapes): `.build/code-contract.md`. Code: `app/codegen_pandas.py` (the cell, filters as masks, sorting, groups,
the steps of `steps.py`), `codegen_pandas_more.py` (windows and values of `ops_window.py`), `codegen_pandas_values.py`
(Bin, Date part, Round, Clip, Substring, Contains, Length, Pad, Row-wise aggregate, Arithmetic, Random number, Case
when), `codegen_pandas_dates.py`, `codegen_pandas_text.py`, `codegen_pandas_rows.py` (Insert rows, Extract JSON),
`codegen_pandas_cast.py` (Cast type), `codegen_pandas_units.py` (Standardize units). `codegen.step_source(...,
lang="pandas")` dispatches to `codegen_pandas.step_pandas(step, columns, table, recipe) -> (code, how)`.

### 33.1 A cell

    def node(df):
        # From Filter: price > 10
        return df[df["price"].gt(10).fillna(False)]

- The frame is pyframes' (21.1): Arrow-backed columns of the app's types, the row identity as the index, the display
  order as the order. Generated code keeps the index; a step that makes rows names them as the engine does (Insert rows:
  `+n` after the highest such name). Every new or changed column ends in the engine's type (`.astype(...)` where pandas
  would give another), so the table is the engine's: names, types, identities, order, cells.
- Imports and small helpers a step needs are written inside the cell (a nested `def` with a docstring: `sort_key`,
  `round_half_away`, `read_number`, `edits`, `json_field` ...), so a cell runs as it stands and in script.py. They use
  only `pd`, `np`, `pa` and the standard library.
- The idioms: Filter is a boolean mask (`isin`, `between`, `.str.contains(..., regex=False)`, blanks through
  `isna() | str.strip() == ""`); Sort is `sort_values(..., na_position="last", kind="stable")` with `key=sort_key` for
  text (ignoring case, blank text among the blanks); Deduplicate is `drop_duplicates` / `duplicated(keep=False)`;
  windows are `groupby(...).cumsum / cummax / expanding / rolling / shift / rank / cumcount / transform` over a
  partition number (`ngroup`), after `sort_values` when the step has an order; Fill nulls is `fillna` / `ffill` /
  `bfill` / `transform("mean")`; Bin is `pd.cut` for typed edges; text goes through `.str`, dates through `.dt` and
  `pd.to_datetime(...).dt.to_period(...)`, `pd.DateOffset`, `tz_localize(..., ambiguous=False,
  nonexistent=pd.Timedelta("1h"))`; Extract JSON is `json.loads` per cell; Standardize units is a dict of spellings
  and a dict of factors (offsets for temperatures); Cast type reads text with the import's own patterns
  (`typeparse.number_pattern`, the yes / no words of `locale_words`, the column's date formats, month names, zones,
  day numbers) written into a `read_number` / `read_yes_no` / `read_date` helper, and converts close kinds with
  `astype` (a DOUBLE to a whole number rounds a half to the even number, as DuckDB's cast does).
- Formulas the user typed (Computed column, a Filter's condition, Update, a Case when result that is a formula) are
  DuckDB SQL; their pandas comes from agent formulas' translator `app/codegen_formula.py` (`to_pandas`, `condition`,
  contract 5), never wrapped. Until that module is there those steps say "Typed formulas have no pandas form yet."
- A step pandas cannot write is never silent: its cell is the origin comment and `raise NotImplementedError("<Label>
  has no pandas form here: <reason>")`, entry `how: "none"`, `error` the reason (a regular expression Python's `re`
  cannot read, a date format with `%g` / `%n`, a JSON path with wildcards, a column of nested values).

### 33.2 Measured (tests)

- `tests/verification/code/test_code_steps.py`: every form of the catalog and the wider settings of `MORE` on the
  awkward table, the same without rows and with names holding spaces, quotes and accents (the generated cell is put in
  the step's place and run in the worker; the table must be the engine's).
- `tests/verification/code/test_code_pandas.py`: tables of its own (a German stock list with decimal commas, euro
  amounts, units in the cell and JSON; a Japanese sales list with month ends, New York's clock changes and exact copies;
  temperatures with their unit in another column and zones after the time; French yes / no words, month names,
  percentages and K endings), 99 forms, 13 without rows, and values worked out by hand (26,4 lb = 11.974838568 kg; 98.6
  °F = 37 °C; 0 K = -273.15 °C; 2026-03-08 02:30 New York, skipped, = 07:30 UTC; whole months 31 Jan to 8 Mar = 1).
- `tests/validation/generality/test_pandas_code.py`: on every dataset of the generality battery, steps picked by the
  families of the columns (never by a name), each compared with the engine.

### 33.3 Where pandas gives another table (listed on purpose; each pinned by a test or named here)

- A date moved past the year 9999 (Date add): Python's dates end there, DuckDB's go on to 294247; the cell stops with
  "year ... is out of range" (test `test_a_date_moved_past_the_year_9999_stops_the_pandas`).
- Whole numbers that overflow 64 bits in Arithmetic: the engine gives a blank (TRY), pandas stops with an overflow error.
- Extract JSON: a key written twice gives its last value in pandas (the first in the engine); a trailing comma makes a
  cell no JSON for Python (the engine reads it); very large numbers are written 1.5e+300 (engine 1.5e300).
- Regular expressions run in Python's `re`, not RE2: the usual patterns read the same; a pattern only RE2 reads
  (`\pL`, `\x{2212}`) makes the step say it has no pandas form.
- Text compared ignoring case uses Python's `str.lower`, DuckDB's `lower` for the engine: they differ on a handful of
  characters (the Turkish dotted I).
- Date difference to today reads the clock when the cell runs; the engine reads it when the table is worked out.

## 34. Layout: Horizontal or Vertical (2026-11-18; wins over 23.2 and 24 where they differ)

The owner (16:30): "can map and flow be vertically and horizontally aligned optionally?"; (16:35) "so it can show like
the code workbook view (current) and then the contour view". Read as: Horizontal = today's node graph left to right;
Vertical = an analysis column read top to bottom. Same functions in both; Auger's own look and words.

- The switch: two icons after Map | Flow in the bar (`.dv-layout-switch`, tooltips "Horizontal" / "Vertical"; the
  palette offers "Vertical layout" / "Horizontal layout"). One choice for both views, kept in this browser
  (`auger.data.layout`), default Horizontal. The table below stays docked under the view in both.
- Horizontal: 23.2 and 24 unchanged (the graph left to right; Flow's editor beside it).
- Vertical, Flow (`flow-column.js`): the selected table's chain as a column of cards in the middle of the room, as wide
  as the room less 56 px on each side (`layout-logic.js PAD`: the zoom tools stand upright in the left one), at most
  880 px, at least 320; 36 px between two cards with the "+" on the straight link between them. No editor beside it.
  - start: File, or the formal name of its kind, its settings line and rows; the tables it reads as chips ("Inputs");
    Import settings / Edit open its settings (as before).
  - a step: number, icon, formal name, rows leaving it, on / off; its settings line (or its error). Move earlier / later
    and Delete show on the card pointed at or selected. Edit (or Enter, or a double click) opens its form INLINE under
    the card's line; Save, Cancel or Escape close it, and the cards under it move down while it is open. A step of code
    (pandas / SQL) offers Reset to form and Open in Map instead.
  - a view (Chart, Histogram, Pivot table, Stats, Table, Checks, Note; the boards.js registry): its body inline, as tall
    as `params.height`, else its kind's height, from its kind's least height to 4000 px; the grip under it drags the
    height (Up / Down on the grip: 16 px, with Shift 64 px), saved as `params.height` (no undo step). A body is drawn
    once its card comes within 600 px of the screen.
  - the tables made from a step, from the start or from the whole table (on End) are chips on that card ("Outputs"). A
    click on a chip, or Enter on it, selects that table.
  - a node being added: a dashed card at its place with its form inline.
  - What a pick inside a view does lives in ONE place, `view-picks.js viewPicks(tableId, stepId)`, used by these inline
    views and by the editor of 23.2: a pick selects the view's node and adds nothing; only Keep / Remove, pressed, add
    one Filter right after the view. (The owner, 16:40: a filter from the table preview is for the preview only, saving
    it as a step is a separate action, never automatic. The preview's filter model is rebuilt after this section; it
    changes `viewPicks`, not the views.)
  - Keys on the column: Up / Down the previous / next card; Right / Left walk the chips of the selected card; Enter
    edits (on the start: its settings; on a view: into its body; on a chip: opens its table); Delete / Backspace,
    Alt+Up / Alt+Down (moves), / or A (adds), Escape and 0 as in 23.2.
- Vertical, Map (`map.js`): the cells in one column like a notebook, as wide as the room less 56 px on each side, at
  most 960 px, at least 360; the tables read and made as rows of chips above / under their cell; a view and End are
  small cards as wide as the column; Up / Down walk the cells (Left / Right in Horizontal); the Map bar (language,
  downloads) is a strip above the column instead of standing over the cells.
- The graph in both directions (`flow-layout.js`, pure): `place(graph, {dir})`, dir `right` (default) or `down`: ranks
  top to bottom, lanes left to right, a node in the middle of its lane, a link from the middle of the bottom to the
  middle of the top (several inputs spread 14 px apart). `pipeline(table, tables, {chips: true})`: the chain only; the
  tables read are `start.inputs`, the tables made `node.outputs` of the chain node they hang from. `graph.js`: `dir`
  sets `data-dir` on `.fg` (the ports) and the first node of a first open (`leadOf`: the leftmost, or the topmost);
  `fitLeast` 1 in Vertical (a first open never zooms the column out); `follow` false in Vertical (a card that grows
  above the selected one does not scroll the column). A first open also ends when the view is scrolled away from where
  it was put (by a scroll bar, a key, or code), so a graph that grows later does not jump back.
- Measured (`test_layout.py`, 1440 x 900, Chromium, from the click to the frame after the change): 201 Flow cards,
  Vertical: the switch 0.08 s, a selection 65 ms median, Down 66 ms, a scroll frame 16.7 ms; Horizontal: a selection
  50 ms, a pan frame 16.7 ms. 59 Map cells: a selection 50 ms (Vertical) and 34 ms (Horizontal), scroll frames 16.7 ms.
- Selectors: `.dv-layout-switch [role=radio][aria-label=Horizontal|Vertical][aria-checked]`; `.fg[data-dir=right|down]`;
  `.pp.fv`; `li.fv-card.fg-node[data-id][data-op]` (.is-selected .is-off .is-broken .is-dim .is-view .is-editing
  .is-picked); `.fv-body`, `.fv-grip[role=separator]`, `.fv-form`; `.fv-chips[data-side=in|out] button.fv-chip[data-table]`;
  `li.fv-chip-row[data-for]` (Map).
- Tests: `tests/verification/js/data-layout.test.mjs` (positions, links, bounds, chips, widths and heights in both
  directions; 200 nodes without overlap), `tests/verification/ui/test_layout.py` (the switch in Flow and Map with a join
  pipeline, kept after a reload; the column's inline view, grip, Keep, forms and keys; 200 cards and 60 cells measured;
  screenshots with LAYOUT_SHOTS=<folder>).

## 35. SQL: every node as one DuckDB query (code phase 2026-11-18; agent sqlmode; wins over 21 and 24 where they differ)

The owner (16:25): "the python should be pandas and sql as options, not sql in pandas". The Map's switch pandas | SQL
(section 33 / 24) asks the code routes for `?lang=sql`; this section is the SQL side. The shapes are fixed in
`.build/code-contract.md` 1-4. Modules: `app/codegen_sql.py` (cells, edits, dry run), `app/codegen_sql_script.py`
(a file's reading, script.sql), `app/sqlstep.py` (the step `sql`).

35.1 A step's SQL. One query over `input`: the table just before the step, its columns plus the hidden `__rid` (text,
the row's identity) and `__ord` (its place); `*` includes them. (Since 35.8: `input` holds the table's own columns
only and no SQL Auger writes names a hidden column; the rest of 35.1 to 35.6 holds for SQL saved before that.) The query is the engine's own SELECT for the step
(`steps.compile_step` with the source named `input`), so it gives exactly the engine's rows, identities and order. It is
written with `*` where it keeps columns (`SELECT * EXCLUDE (...)`, `SELECT * REPLACE (...)`, `SELECT *, expr AS "new"`),
ends in `ORDER BY __ord` (wrapped `SELECT * FROM (...) ORDER BY __ord` when it has an order or a limit of its own),
and is set on several lines (`codegen_sql.pretty`: one clause per line, a SELECT list or REPLACE list longer than 80
characters one item per line, subqueries indented; only white space outside quotes changes, which is checked). The
first line is `-- ` + the step's origin ("-- From Filter: kg > 70"); a saved formula it calls is named
in a `-- saved formula f(x) = ...` line (Auger defines it where the query runs). A view: `-- <title>: shows the table as
it is here and changes nothing`, then `SELECT * FROM input ORDER BY __ord`.

35.2 A table's SQL. The engine's SELECT for the table, its inputs named by their table names (`FROM "orders" l LEFT JOIN
"customers" r`), ending in `ORDER BY __ord`, under `-- ` + the table's sentence. An input read at a step (16.4) gets a line
`-- "orders" is read as it leaves the step '...'; an SQL table reads whole tables`, and such a table cannot be saved as
SQL ("... reads a table as it stands at one of its steps; an SQL table reads whole tables." Hint: a Branch). A file's
table: the reading of 35.5 (read only; a file's table is not changed as code). A Python table stays pandas.

35.3 The step `sql` (catalog: step "SQL", group Code, after "Python", one field of kind `sql`, so named values and saved
formulas work in it as in a formula; the kind `sql` is labelled "SQL table" from now on). Params `{"sql"}`; a step edited from a form keeps `"from": {"op", "params"}` (a pandas step made from a form hands
its `from` on). It runs inside the engine like any step (no worker): `WITH input AS (<the table there> ORDER BY __ord)`
around the query. One SELECT or WITH statement that reads only `input` ("A step's SQL reads one table, input ... To
combine tables, add a Join, or an SQL table."). Its rows come in the query's own order; they keep their identity when the
result has a `__rid` filled and different on every row (a query over `input` that keeps `*` does), else they are
numbered 1..n; `__ord` is numbered again from the result's order. Sentence `SQL: <first -- comment>` or `SQL`. Typed SQL
is held to AUGER_CODE_CHARS (as Python is; the message names the number and the setting).

35.4 An SQL table (kind `sql`) whose query names `__ord` (the SQL Auger writes for a table always ends in `ORDER BY
__ord`) reads its tables with `__rid` and `__ord` and keeps the identities the query hands on (the same rule as 35.3);
a query that does not name `__ord` runs exactly as before (a column it calls `__rid` is still a visible `rid`). A form
table saved as SQL keeps `"from": {"kind", "params", "inputs", "at"}`; reset brings back the kind, the settings, the
inputs in their order and the steps they were read at (an input whose step is gone is read whole).

35.5 Routes (C = /api/cases/{case_id}; `lang` "pandas" (left out) or "sql", anything else 400 `The language is "pandas"
or "sql", not '...'.`):

| Route | In | Out |
|---|---|---|
| GET `C/nodes/{nid}/code?lang=` | | every cell in that language (a cell the user wrote keeps its own, `lang` says which) |
| GET `C/nodes/{nid}/steps/{sid}/code?lang=` | | one entry |
| PUT `C/nodes/{nid}/steps/{sid}/code` | `{"code", "lang"}` | state + `"code"`; sql: the step becomes op `sql` |
| POST `C/nodes/{nid}/steps/{sid}/code/reset?lang=` | | state + `"code"` in that language |
| PUT `C/nodes/{nid}/code` | `{"code", "lang"}` | state + `"code"`; sql: the table becomes kind `sql` |
| POST `C/nodes/{nid}/code/reset?lang=` | | state + `"code"` |
| POST `C/nodes/{nid}/code/run` | `{"code", "lang", "at"?, "step_id"?, "limit"?}` | the dry run of 21; sql runs in the engine |
| GET `C/nodes/{nid}/script.sql` | | the table as one DuckDB script (35.6), `application/sql`, a download |

Errors of SQL the user wrote: 400 `{"error": {"code": "sql_error", "message": "The SQL did not run. Line 3: there is no
column called \"peso\"...", "line": 3}}` (the line counted in the user's text; no "Line" when DuckDB names none); nothing
is saved. A dry run answers `{"ok": false, "error", "line", "printed": []}`, or `{"ok": true, "columns", "rows",
"total", "printed": [], "seconds"}`.

35.6 script.sql. Settings first (`SET TimeZone = 'UTC'`, `ieee_floating_point_ops = false`, `preserve_insertion_order`,
`memory_limit` = AUGER_PY_MB, `threads` = at most 2 of AUGER_THREADS), the saved formulas as `CREATE OR REPLACE
MACRO`, then one WITH chain: for each table of the path, in the order they are needed, `"<table>: start"`, one query per
step that runs (`"<table>: step 3"`, over the one before it), the table itself under its own name (cast as the engine
stores it: time zones dropped, enums as text), then `SELECT * EXCLUDE (__rid, __ord) FROM "<table>" ORDER BY __ord`.
A file is read with DuckDB's own reader and the options of its import, each cell as text, as Auger holds it:
`read_csv` (delimiter, quoting, `encoding` 'utf-16' or 'latin-1', the columns that have content, blank lines counted
into the row numbers), `read_parquet` / `read_json_auto` (each value as the text a cell would hold, the names as row 1).
The reading is compared once with the cells Auger holds (the first AUGER_SCRIPT_SAMPLE_ROWS rows; a comparison past
AUGER_READ_SECONDS is noted in the script as not compared). A file DuckDB cannot read the same way (a workbook or a
Numbers file, pasted text, an encoding DuckDB has not got, lines Auger repaired or left out), a table with Python, and a
table that reads data Auger keeps for itself are read from the table's CSV export instead, and the script says so where
it does ("Export it from Auger as CSV (Download) into the folder of this script as <name>.csv"), typed back to the
table's own types. Tested: `tests/validation/generality/test_sql_script.py` (every regular generality dataset: a filter,
a computed column, a sort and a Group by, run with the duckdb package, byte for byte the app's CSV export).

35.7 Tests: `tests/verification/code/test_code_sql.py` (every step form and the wider settings, with no rows and with
wild names: the generated SQL saved as op `sql` gives the engine's table, identities and order; reset the same again),
`test_code_sql_tables.py` (every kind of table saved as an SQL table and reset), `test_code_sql_api.py` (the routes).

35.8 Plain SQL, no hidden column (clean-up wave 2026-11-18; agent sqlclean; wins over 35.1 to 35.7 where they differ).
The owner asked for plain SQL a person would write. No SQL cell, no SQL table Auger writes and no script.sql names
`__rid`, `__ord` or any other internal name (one with two underscores in front).

- `input`, what a step's SQL reads, holds the table's own columns only, in the table's order. The engine keeps row
  identities and order around the query by itself (`app/sqlcarry.py`): it reads the query with DuckDB's parser and,
  where the query takes its rows from `input` one for one (filters, sorts, new columns, windows, QUALIFY, LIMIT,
  DISTINCT ON, a join whose first table is `input`, `input` beside rows of its own with UNION ALL), lets the query
  hand on each row's identity and place from a copy of `input` that has them; every `*` there leaves them out.
- The rule: a query without ORDER BY keeps the input's order (its rows in the order of the rows they come from, rows
  that come from none after them, as DuckDB gives them); a query with ORDER BY keeps its own, and rows that tie stay in
  the input's order. A row keeps the identity of the row of `input` it comes from; a row that comes from none (a
  group, a VALUES row) or from a row already given out (UNNEST made it twice) gets a new identity "+n", counted on
  from the highest "+n" of `input`, as Insert rows does. So a cell edit or a Delete rows after an SQL step that
  filters still finds its rows.
- SQL saved before this (it names `__rid` or `__ord`) still builds the old way of 35.3 / 35.4: its `input` and
  tables then hold them (`sqlcarry.legacy`). The add menu's SQL step starts as `SELECT *\nFROM input\n`.
- An SQL table (35.4) that names neither reads its tables with their own columns and numbers its rows (1.3); the
  SQL Auger writes for a table orders its rows itself, so it gives the form's cells in the form's order.
- What Auger writes (`app/sqlplain.py`): the engine's own SELECT, made plain. Its working names lose their
  underscores (`__lo` becomes `lo`, made unique against every name the query holds); what only made identities is
  left out; where the rows' order matters (a window ordered by place, a sort that keeps ties in place, a join, a
  group), the rows of what the query reads are numbered first, `FROM (SELECT *, row_number() OVER () AS row_no FROM
  input)`, and the query ends in its order (`ORDER BY "units" DESC NULLS LAST, row_no`, or `ORDER BY row_no`), with
  `row_no` left out of what it gives (`SELECT * EXCLUDE (row_no)`). A query that only filters and computes columns is
  written as it is: `SELECT * FROM input WHERE ...`. A file's reading names a row's number in the file `file_row`.
- Rows named by identity: Delete rows and Edit cells name the rows by their place where the step reads them, as the
  table stands now (`WHERE row_no NOT IN (3, 5)`, `CASE row_no WHEN 2 THEN ... END`); a comment line says so. Insert
  rows is `SELECT * FROM input UNION ALL SELECT ... FROM (VALUES ...)`.
- Drawn from identity (listed on purpose): Random number, Sample and Generate ID (random) draw from each row's identity
  in the form; SQL does not see it, so their SQL draws from the row's place there (`md5(CAST(row_no AS VARCHAR) ||
  ':seed')`) and gives other rows or numbers unless the identities are the places; a comment line in the cell says so.
- script.sql: the same SQL, one block per step over the block before it; a step's SQL as the user wrote it reads
  `WITH input AS (SELECT * FROM "<the block before>")` (it runs as written: DuckDB keeps the order of a filter or
  of new columns by itself; after a window or a join without ORDER BY its order may differ from Auger's); the last
  line is `SELECT * FROM "<table>";`. A table DuckDB cannot read offline - a workbook or a Numbers file (DuckDB reads
  them only with an extension it downloads, and then not cell for cell), pasted text, an encoding DuckDB has not got,
  lines Auger repaired, a table or a step in Python, data Auger keeps for itself - is read from a Parquet copy that
  Auger writes (`app/sqlbundle.py`): the table before its steps, or as it leaves its last Python step, every type kept
  (whole numbers past 64 bits go as text and are cast back), and the steps after it follow as SQL. A spot another
  table reads before that point gets a copy of its own. GET `C/nodes/{nid}/script.sql` then answers a .zip
  (`application/zip`, `<table>_<stamp>.zip`) holding `script.sql` and those `.parquet` files; without such a table it
  answers script.sql alone, and `?format=sql` always does. The page's "Download .sql" is that route.
- Tests: `tests/verification/code/test_sql_clean.py` (a Swedish ferry log: every step form saved as SQL gives the
  engine's cells, order and identities, with no internal name; every kind and its script.sql scanned; a Japanese stock
  list for the rules of `input`; a recipe saved with the old SQL; rows by place after a sort; a Portuguese workbook
  through a .zip run offline with the duckdb package, extensions off; long whole numbers through Parquet), and the
  tests of 35.7 and `tests/validation/generality/test_sql_script.py`, moved to these shapes.

## 36. pandas: formulas, every kind of table and script.py (code phase 2026-11-18; agent formulas; wins over 21 and 24 where they differ)

36.1 Formulas. What a user types (Computed column, a Filter's condition, Case when, Set values ...) is a DuckDB
expression; in the pandas view it is translated, never wrapped: `app/codegen_formula.py`. DuckDB's own parser reads it
(`json_serialize_sql`), DuckDB types every part of it (DESCRIBE on an empty table of the same columns; the parts of a
lambda through stand-in columns), and each part becomes pandas: operators (`/` by zero is blank; `//` and `%` cut
towards zero as DuckDB does, helpers `int_divide` / `remainder`), AND / OR / NOT with SQL's three values, CASE as
`case_when` (a blank condition counts as no), CAST / TRY_CAST (`astype` between close kinds, `cast_as` reading text as
DuckDB does), IN / NOT IN (a blank in the list or the value gives a blank), BETWEEN, IS NULL, LIKE / ILIKE
(`startswith` / `endswith` / `contains` / `fullmatch`), COALESCE (`fillna`), windows (`groupby(...).transform` for a
total over a group, else the helper `over`), INTERVAL arithmetic (`pd.Timedelta`, whole months through `months_after`),
quoted names, literals of every type (dates as `pd.Timestamp(...).date()`, exact decimals as `decimal.Decimal`), saved
formulas (their body written in) and named values. Every function of GET /api/functions has a pandas form except
`list_zip` (its records have no field names), which is refused by name: "No pandas for list_zip." The result always has
the engine's type (`.astype(...)` where pandas would give another) and is a Series on the frame's index, also for a
formula that reads no column. Helpers (`app/codegen_formula_kit.py`) are plain Python copied into the cell.
`app/pyframes.frame` now writes zero under every blank of a whole-number, date or moment column (DuckDB leaves any bits
there, and pandas' checked Arrow arithmetic took them for an overflow).

36.2 Every kind of table (`app/codegen_pandas_tables.py`, dispatched from `codegen.base_source`): Join is `merge` on
the key texts of `joins.key_sql` (exact or loose; a blank key matches nothing), how left / inner / outer / right / cross,
Keep matching / non-matching rows as an `isin` mask, as-of through `pd.merge_asof`, < <= > >= as every pair the keys
allow filtered (the rows without a match added back for Left / Right / Full), one match per row by the second table's order; Union is `pd.concat` with the columns lined up and cast to the
type they share; Group by is `groupby(...).agg(name=(column, function))` over the dimensions translated from
`dims.dim_sql` (date grains, ranges); Pivot is the same per across value; Unpivot is `melt` kept in row order; Lookup is
`Series.map` of a dict of first matches; Explode, Transpose, Count values, Describe, Relate, Generate series and Empty
table have plain pandas of their own. Identities and order are the engine's (a group's md5 of its key texts, `l-r` for a
join, `i:` for a union). Subtotals are the groups of every level summarized again and stacked (GROUP BY ROLLUP);
empty groups are a cross join of what each dimension can take (every period of a date grain, 0-23, the seven days, every
range) merged with the groups; a Pivot's totals and percentages come from the groups and the summary of every row. An
SQL table stays SQL in both languages (35). A Group by with both subtotals and empty groups, an as-of join on text and
Explode of a column of records as JSON are pandas too since 46 (they raised NotImplementedError before).

36.3 A file's table (`app/codegen_pandas_script.py`): `read_cells` of `app/pyread.py` - Auger's reading of CSV / TSV
(any encoding and separator), workbooks (python-calamine), Numbers (numbers-parser), Parquet (pyarrow) and JSON (the
json module, typed as DuckDB's reader types it: ISO moments, record fields) without DuckDB - then the rows of the import
(not the header, first to last) and its columns; the import's types are the Cast type step after it. The code is used
only once that reading, run in the worker, gives the very table the app holds (as 21.4); otherwise the cell says
"Auger read <file> in a way this code cannot repeat".

36.4 script.py is pure pandas: pandas and pyarrow (python-calamine for a workbook, numbers-parser for a Numbers file),
the reader of 36.3 at its top, `guard_memory(AUGER_PY_MB)` (looked at many times a second and once more at the end),
one block per table and step. DuckDB is written in only when Python the user wrote calls `sql()`. A step or table
written in SQL cannot run in it: its block raises NotImplementedError and names script.sql.

36.5 Where pandas gives another value (on purpose): `list_distinct` / `list_intersect` keep the first place of each
value (DuckDB has an order of its own); `uuid()` and `to_json` give text (VARCHAR) where the engine has UUID / JSON; a
number function outside its domain (the square root of -1) gives a blank where the engine refuses the formula;
`random()`, `uuid()` and the clock functions give other values on every run.

36.6 Tests: `tests/verification/code/test_code_formula.py` (every insert of the formula box, 164 operators / literals /
nested formulas and every yes / no formula as a mask, on a made-up table with blanks in every column, against DuckDB;
saved formulas and values; refusals by name), `test_code_tables.py` (every kind, without rows, wild names, at a step,
wider settings), `test_code_files.py` / `test_code_limits.py` (files read by the pandas reader), `test_code_pandas_script.py`
(a cp1252 CSV, JSON, Parquet and a workbook through a union, a formula, a filter, a loose join, a group and a lookup;
script.py run where `import duckdb` fails gives the app's rows), and the battery's `script` stage on every dataset.

## 37. Preview filters: chips and Save as step (clean-up wave 2026-11-18; agent preview; wins over 12.2, 16.5, 19.8, 32 and 34 where they differ)

The owner (16:40): "make sure the filters applied in the table preview are only for the preview, there should be an
option to save to transforms above, but that should NOT be automatic".

- Every filter made from the data narrows ONLY the table below: the column filter (Keep / Remove), the bars of a header's
  small chart, picked cells, the cell menu (Keep / Remove a value or the picked cells), the column facts (ticked values,
  a picked range), the palette's Find value, and Keep / Remove on a pick inside a view (Chart, Histogram, Pivot table,
  Table, Checks; beside the graph and inline in the Vertical column: `view-picks.js`), which also selects the view's
  node. The pipeline, the recipe and the undo history do not change; nothing is saved to the EDA.
- Each becomes a CHIP `{id, where, mode: keep | remove, cols, groups}`: `where` is a Filter of SPEC 2.1 (the rows
  picked; a Remove chip keeps the other rows). A Keep of cells in several columns is one chip per column; a Remove of
  them one chip (NOT (a AND b)). Neighbouring bars of one column are one band (`mergeBands`, the same rows). An equal
  chip is not added twice.
- The bar under the preview's head (`.dt-filters`, "Preview filters"), only while there are chips: a filter icon, the
  chips (the column in bold, then the formal operator and the values: In, Not in, =, ≠, ≥, <, Between a AND b, Is null,
  Is not null, Contains, NOT (...); three values and "+N", every value in the tooltip; text in single quotes when a comma,
  a quote, a bracket or an edge space would mislead), "1,204 of 24,034" (the rows shown of the rows leaving the selected
  node), Save as step and Clear all. A click on a chip of one column opens that column's filter; its x removes it.
- Chips belong to a table and to the browser tab (sessionStorage `auger.preview.filters`, key `<EDA id>/<table id>`):
  a reload keeps them, another tab or browser does not see them. They are never written into the recipe.
- They follow the selected node: a chip applies where every column it reads is there with the same kind (number, date,
  yes / no, text); elsewhere it is drawn dashed and muted (`.is-off`, `aria-disabled`, tooltip "No column x here" or
  "x: another type here") and is not sent. Until the columns at a newly selected node are known the grid waits: no rows
  are read without the chips that apply.
- The chips that apply are ANDed into the `filter` of every read of the table below (rows, profile and so the header
  charts, values, aggregates and the footer, the column facts, an export of the rows shown); `state.js viewFilter`
  mirrors them.
- Save as step (icon plus): ONE `filter` step right after the selected node (End: at the end; Start: first), which is
  then selected; the chips it was made of go, chips that did not apply there stay. Params: every chip a Remove ->
  `{where: its where | {any: [...]}, mode: "remove"}`; else `{where: the AND of each chip's condition, mode: "keep"}`, a
  Remove chip as its negation (In <-> Not in, = <-> !=, Is null <-> Not null, Contains <-> Not contains, else
  `{not: where}`), nested ANDs flattened. One Undo takes it back like any step.
- The column filter starts from the last chip of its column (`data-edits` = the chip's id) and Keep / Remove change that
  chip; Delete filter removes it. Its values and bars are those of the rows at the selected node. The header's filter
  button is filled while a chip that applies reads the column.
- The search box stays a search: its line ("312 of 24,070: any column contains "x"") has Keep / Remove, pressed, which
  make a Filter step of the search alone.
- Map: the same bar under the cells; the step Save as step adds shows as a cell.
- Still steps when pressed: Keep / Remove of columns in the Stats view (keep_columns / drop_columns) and Merge into...
  (map_values): they are not row filters.
- Code: `js/views/data/chip-logic.js` (pure; `tests/verification/js/data-chips.test.mjs`), `preview-filters.js` (the
  store, `usePreviewFilter`, `useMirror`, `saveAsStep`, `<PreviewFilters>`), `css/preview-filters.css`; hooks in
  `preview.js`, `column-filter.js`, `view-picks.js`, `menus.js`, `panel-column.js`, `toolbar.js`. Browser tests
  `tests/verification/ui/test_filters.py` (a made-up market table: recipe, history and log unchanged after every filter,
  counts worked out in Python, Save as step params, Undo) and the helper `tests/verification/ui/chips.py`.
- Selectors: `.dt-filters`, `.dt-chip[data-chip][data-col]` (`.is-off`), `.dt-chip .ui-chip-main`, `.dt-chip .ui-chip-x`
  ("Remove filter <words>"), `.dt-filters-n`, `[data-act=save-step]`, `[data-act=clear-filters]`.

## 38. CRUD everywhere: several at once, copies, the trash (clean-up wave 2026-11-18; agent crud; wins over 4, 12.5, 19 and 25 where they differ)

The owner, 17:35: "for the EDAs, there should be option to select all and delete, or duplicate. For any CRUD, throughout
the app, there should be CRUD". The inventory (what exists for every kind of object, before and after) is
`.build/crud.md`. One pattern everywhere: a list has a box per row, a select-all box at its head (ticked when all are, a
dash when some are), Shift+click ticks a run, and while rows are ticked a bar "N selected" · Duplicate · Delete · ×
(`ui/bulk.js` BulkBar). The list's keys: Cmd/Ctrl+A ticks every row shown, Cmd/Ctrl+D duplicates the ticked rows (else
the row the keyboard is on), Delete / Backspace deletes them, Escape lets go. No sentences: icons, labels, counts; a
question names what goes and how many. Pure logic: `js/crud-logic.js` (tests `tests/verification/js/crud.test.mjs`).

### 38.1 EDAs and the trash (`app/trash.py`, `app/cases.py`, `views/home.js`, `views/home-list.js`, `js/eda-actions.js`)
- A delete moves the EDA's folder, whole, to `DATA_DIR/trash/<id>` with `.trash.json` {"id", "name", "deleted"}; DELETE `C`
  does the same. It goes for good `AUGER_TRASH_DAYS` (30, 1 to 36,500) days later: every read of the trash removes
  what is older. A new EDA never takes the id of one in the trash; a restored EDA keeps its id.
- Routes (plain JSON; several at once is all or nothing, an id that is not there refuses the whole call with 404):
  - POST `/api/cases/delete` `{"ids"}` -> `{"deleted": [{"id","name","deleted"}]}` (to the trash)
  - POST `/api/cases/duplicate` `{"ids"}` -> `{"cases": [{"id","name","updated"}]}`: a full copy of each folder under a
    new id, "<name> copy" (then "copy 2" ...), files, recipe, history and documents included (POST `C/duplicate` for one)
  - GET `/api/trash` -> `{"cases": [{"id","name","updated","tables","rows","deleted","until"}], "days"}`, newest deletion first
  - POST `/api/trash/restore` `{"ids"}` -> `{"cases": [...]}`; POST `/api/trash/delete` `{"ids"}` -> `{"deleted": n}` (for good)
- The start page: Import · New EDA; a search box (every word, without case or accents); the list (box, Name, Tables,
  Rows, Changed, a menu: Open, Rename (F2), Duplicate (Cmd/Ctrl+D), Export as zip, Delete); a click on a column's name
  sorts by it (text a to z first, numbers and moments largest first; kept in this browser, `auger.home.sort`). Deleting
  ticked rows asks once ("Delete 3 EDAs", the names); a row's own Delete asks nothing. Every delete's toast has Undo
  (Cmd/Ctrl+Z on the start page too), which restores. Under the list, "Deleted" with its count (shown only when the trash
  holds any; open or closed kept in this browser, `auger.home.deleted`): the same kind of list (Name, Tables, Rows,
  Deleted; the tooltip of the date says until when and names the setting) with Restore and Delete permanently on every
  row and for the ticked rows; Delete permanently always asks. The palette: Select all EDAs, Duplicate / Delete N EDAs,
  Deleted.
- Inside an EDA, the EDA menu of the top bar: Rename, Duplicate (opens the copy), Export as zip, EDAs, Delete (to the
  trash; back to the start page, the toast has Undo).
- Selectors: `.home-list[aria-label=EDAs] li.home-row[data-id]` (`.is-picked`) `.home-check input`, `.home-cols .crud-all`,
  `button.home-sort[data-sort=name|tables|rows|updated][aria-sort]`, `.home-search input`, `.home-tools .crud-bar
  [data-act=duplicate|delete|clear]`, `.home-nomatch`, `section.home-deleted > .home-deleted-top > button.home-deleted-head
  [aria-expanded] .home-deleted-n`, `.home-trash li.home-row [data-act=restore|forever]`, `.home-deleted .crud-bar
  [data-act=restore|forever]`, `dialog.crud-confirm h2 / li.crud-name / [data-act=confirm]`, `[data-act=eda-duplicate]`,
  `[data-act=eda-delete]`.

### 38.2 Inside an EDA (`app/crud.py`, `app/api/crud.py`): every call is ONE undo step and answers the state
- POST `C/nodes/delete` `{"ids","cascade"?}` -> `"removed"`; 409 `has_dependents` with `dependents` (the tables built from
  them that were not picked) without cascade. Label "Deleted 2 tables and 1 table built from them".
- POST `C/nodes/duplicate` `{"ids"}` -> `"ids"`: each table with its steps and checks as "<name>_copy"; a copy of a table
  that reads another picked table reads that one's copy, at the copy of the same step. Label "Duplicated 2 tables".
- POST `C/nodes/{nid}/steps/delete` `{"steps"}`: a table made at a removed step now starts at the nearest step above
  that stays. POST `C/nodes/{nid}/steps/duplicate` `{"steps"}` -> `"copied","step_ids","report"`: copies in table order
  right after the last of them, settings and on / off kept (view nodes and Python / SQL cells too); a copy that does not
  work where it lands is left out and named in "report"; nothing is saved when none fits.
- Named values: POST `C/values/duplicate` `{"names"}` -> `"names"`, POST `C/values/{name}/duplicate` -> `"name"`,
  POST `C/values/delete` `{"names"}` (refused while one is used, naming where).
- Saved formulas: POST `C/functions/duplicate`, POST `C/functions/{name}/duplicate`, POST `C/functions/delete` (refused
  while a table or another formula calls one, unless that formula goes too), PATCH `C/functions/{name}` `{"name"}`:
  every call (outside quotes, any case) in tables, steps, checks and other formulas moves to the new name.
- Saved steps: POST `C/saved-steps/duplicate`, POST `C/saved-steps/{name}/duplicate` ("<name> copy"),
  POST `C/saved-steps/delete`, PATCH `C/saved-steps/{name}` `{"name"}`.
- Checks: POST `C/nodes/{nid}/user-checks/duplicate` `{"ids"}` -> `"ids"`, POST `C/nodes/{nid}/user-checks/{check_id}/duplicate`
  -> `"check_id"` (after the last check; AUGER_CHECKS_MAX holds), POST `C/nodes/{nid}/user-checks/delete` `{"ids"}`.
- Copies are named "<name>_copy", then "_copy_2" ..., within the setting that bounds the name.
- Tests: `tests/verification/crud/test_crud_api.py` (made-up Finnish library and Portuguese harvest tables).

### 38.3 On the page (`views/data/table-ticks.js`, `node-ticks.js`, `tool-ticks.js`, `actions.js`, `clipboard.js`)
- List of tables: a box in place of the kind's icon (on hover; on every row while any is ticked), Cmd/Ctrl+click or
  Shift+click a row ticks it instead of opening it; the select-all box and, while ticked, the compact bar (icons) in the
  pane's head. Deleting asks only when tables that were not ticked are built from the ticked ones, naming every table
  that goes. Palette: Select all tables, Duplicate / Delete N tables. Selectors: `li.dv-list-row[data-depth]` (`.is-picked`)
  `> label.dv-list-tick input`, `.dv-list.is-ticking`, `.dv-tables-top .crud-all`, `.dv-tables-top .crud-bar [data-act]`.
- The graph: nodes picked with Cmd/Ctrl+click and Shift+click (clipboard.js); Cmd/Ctrl+A picks every node (Flow, both
  layouts); with two or more picked a bar over the graph (`.crud-graph-bar`). Cmd/Ctrl+D duplicates the picked nodes,
  else the selected one (Flow and Map); Delete on a picked node removes all picked nodes (`actions.removeStep`); Escape
  lets go. Switching Flow / Map lets go of the picks. Palette: Select all nodes, Duplicate node(s), Delete N nodes.
- Values and Saved formulas dialogs: a box per row, `.crud-tools` (select-all and the bar) over the list, a Duplicate
  icon per row (`[data-act=value-duplicate]`, `[data-act=formula-duplicate]`); a formula's name can be changed in its
  form (the calls move). Apply saved steps: Rename (`[data-act=steps-rename]`) and Duplicate (`[data-act=steps-duplicate]`)
  beside Delete (saved steps have no list, so no boxes). The Checks view: Duplicate per check (`[data-act=check-duplicate]`).
- Browser tests: `tests/verification/ui/test_crud.py` (screenshots with CRUD_SHOTS=<folder>).


## 39. Free positions, Auto arrange, the layout per view and node names (2026-11-18; agent drag; wins over 23, 24, 34 and 38 where they differ)

The owner, 18:25: "Can I also drag nodes around and position? And then have it auto arrange button"; 18:28: "I should also
be able to name each node"; 18:45: "the flow show run vertically for sure, no node movements", then chose "Vertical is
fixed" and that Flow opens Vertical.

### 39.1 The layout per view (`layout.js`)
- One choice per view, kept in this browser: `auger.data.layout.flow` (default `vertical`) and
  `auger.data.layout.map` (default `horizontal`), `LAYOUT_DEFAULTS`. The switch (`.dv-layout-switch`) and the palette's
  "Vertical layout" / "Horizontal layout" change the view that shows only. `useLayout(view?)`, `getLayout(view?)`,
  `setLayout(value, view?)` take the view that shows when none is named. The old one-for-both key is not read.
- The Vertical layout is fixed: cards and cells cannot be dragged and are not reordered by dragging (Move earlier / later
  on a card stay as they are); there is no Auto arrange. Dragging and Auto arrange exist in the Horizontal layout only.
- Browser tests written for Flow's graph start with Flow Horizontal (`tests/verification/ui/conftest.py` FLOW_HORIZONTAL,
  set only when no choice is kept); `new_page(fresh=True)` is a browser that chose nothing.

### 39.2 Free positions (`app/arrange.py`, `app/api/arrange.py`; page `arrange-logic.js` (pure), `arrange.js`, `graph.js`)
- Kept in the recipe beside the table, per view: `nodes[nid].positions = {"flow": {key: {"x", "y"}}, "map": {...}}`, whole
  px. A key is a node of the graph (`flow-layout.js pipeline`): `start`, `end`, a step id, `in:<n>` (the n-th table read),
  `out:<table id>:<k>` (a table made from this one, the k-th time it reads it: it stays when other tables go). No part
  of the table's hash (engine._hash reads kind, params and the steps' op and params): moving builds nothing. Undo and
  redo restore them with the recipe (unlike the tables pane's `pos` and `note`, which are carried over).
- PUT `C/nodes/{nid}/positions` `{"view": "flow" | "map", "positions": {key: {"x", "y"}}, "moved"?: [keys]}` -> state:
  the places of that view, whole; `{}` or null is the automatic layout. ONE undo step, label "<table>: Moved 2 nodes
  (Flow)" / "<table>: Auto arrange (Map)" (`moved` only counts for the label); the same places again add none. Refused
  with 400, by name: a view that is not flow or map, a key that is not a node of this table, a place that is not
  `{"x", "y"}` numbers, a field other than view / positions / moved, and a place further than AUGER_CANVAS_PX
  (100,000 px; "A node can be placed at most 100,000 px (AUGER_CANVAS_PX) from the start of the canvas.").
- On the page (Horizontal Flow and Map): a press on a node that moves 4 px picks it up (Map: a cell by its head; a view,
  a table or End anywhere; never on a button, a box, a switch or the code). The node, its links and their "+" follow the
  pointer frame by frame on the 8 px grid without rendering the graph; nodes picked with Cmd/Ctrl+click or Shift+click
  (clipboard.js) go together when one of them is dragged. On the drop every node of the view is saved where it stands
  (on the grid), shown at once; a refusal puts them back. The dropped node stays on screen where it was let go: the
  canvas scrolls by what the new bounds moved it, and a graph less tall than the room is moved up or down within the room
  instead of jumping to its new middle (until Fit or the next first open). The click that ends a drag selects nothing. A
  drop has no toast; Cmd/Ctrl+Z takes it back.
- Where a node stands (`arrange-logic.js arrange(geo, saved)`): a node with a saved place stands there; a node without
  one (added since) stands between its two neighbours on the chain when that is free, else where the automatic layout
  puts it from the node it hangs from (the step before it; the start for a table read; the node a made table hangs
  from), else left of the next one, else its automatic place; when all of those are taken, the first of them a row (node
  height + gap) down, then up, then a column to the right: never within 8 px of another node. A saved place of a node
  that is gone is ignored. Links and "+" are drawn from where the nodes stand; a "+" whose link's middle falls on a node
  moves along its link to the nearest point on none. Bounds cover every node, so Fit (0) shows moved nodes; the arrow
  keys walk the nodes where they stand.
- Auto arrange: an icon button beside Fit in the canvas tools (`.fg-tools [data-act=arrange]`, "Auto arrange", disabled
  while nothing was moved), the key L, and the palette's "Auto arrange" (while something was moved): the table's places
  of that view go (PUT with `{}`), ONE undo step with a toast and Undo.
- Measured (`test_arrange.py`, Chromium, 1440 x 900): 201 nodes in Flow, one dragged in 60 pointer moves: frame median
  16.7 ms, 95th percentile 16.7 ms, worst 16.8 ms.

### 39.3 Node names (`app/arrange.py`, page `node-names.js`)
- A step (a view too) may carry the person's name: `step.name`, white space and line breaks tidied to one line, 1 to
  AUGER_NAME_TABLE_CHARS characters (the setting that bounds a table's or a step's name); none = the formal name.
  No part of the hash: renaming builds nothing. A duplicated step keeps it.
- PUT `C/nodes/{nid}/steps/{sid}/name` `{"name": text | null}` -> state; "" or null takes it off. ONE undo step, label
  `<table>: Renamed step 2 to "<name>"` / `<table>: Took the name "<name>" off step 2`. Refused: not text ("A node's name
  is text."), too long ("That name is too long. Keep it under 60 characters (AUGER_NAME_TABLE_CHARS).").
- On the page: a double click on a node's title (Flow in both layouts, Map, the editor's head), F2 on the selected node
  (the bar's F2 renames the table only while no step is selected on the graph), the node's menu (a right click on a step
  or view node: Rename, then Edit node, Turn off / on, Move earlier / later, Split in two, Delete node) and the palette's
  "Rename node" open a box in place of the title: Enter or leaving it saves, Escape keeps the old name, an empty box goes
  back to the formal name. The node shows the name with the formal name of its operation small beside it (`.nn-formal`;
  a view: its kind, "Histogram"); when both do not fit, the name keeps the room. The same name heads the Map cell, the
  vertical card, the editor and the table below ("after 2 · <name>").
- script.py: a named step's block reads `# ---- <table>, step 2: <name> (<formal name>)` and its function is named after
  it (`def <identifier>(df)`, called as `<table> = <identifier>(<table>)`). script.sql: the step's query is
  `"<table>: <identifier>"` (the last step's query is the table itself) and starts with the comment `-- <name>`. The
  identifier (`arrange.identifier`): NFKC, lower case, letters of any script, digits and "_" (other characters become
  "_"), "step_" before a leading digit, "_step" after a keyword, a builtin or a name the script already defines, then
  "_2", "_3" ... when taken; an empty one is "step".
- Selectors: `.nn` (`.nn-formal`), `input.nn-edit`, `[role=menu][aria-label=Node] [data-act=rename]`, `.fg[data-drag]`,
  `li.fg-node.is-dragging`, `[data-edge-at=<link key>]` (a "+"), `.fg-tools [data-act=arrange]`.
- Tests: `tests/verification/arrange/test_arrange_api.py` (made-up Polish bakery and Korean tea tables: places, Auto
  arrange, refusals, names, identifiers, both scripts run), `tests/verification/js/data-arrange.test.mjs` (places merged
  with the automatic layout, new nodes, deleted nodes, keys of made tables, snapshot, moveBy, a "+" off a node, 200
  nodes), `tests/verification/ui/test_arrange.py` (Turkish orders and customers: Flow Vertical / Map Horizontal in a fresh
  browser, no drag in Vertical, drag / reload / undo / several / Auto arrange by button, L and palette, new and deleted
  nodes, Fit, Map, 200 nodes measured, names everywhere and in both scripts; screenshots with ARRANGE_SHOTS=<folder>).

## 40. The bottom dock: Table | Code (2026-11-18; agent dock; wins over 24 and 37 where they differ; 39 is agent drag's)

The owner, 2026-11-18 18:50: "for the code nodes there should be a way to open it in the bottom tab where the preview
table is, perhaps a tab between code and table? ... that way I can see more of it easily". Page: `views/data/dock.js`
(the dock), `dock-store.js` (its state), `dock-logic.js` (pure; tests `tests/verification/js/data-dock.test.mjs`),
`css/dock.css`; browser tests `tests/verification/ui/test_dock.py` (screenshots with DOCK_SHOTS=<folder>). No route of
its own: the Code tab uses the Map's reads and saves (24.6, `.build/code-contract.md`).

- Two tabs, Table and Code, start the head of the dock (`.dk-tabs`, kit Tabs) in Flow and Map, in both layouts. The
  choice is one per browser (`auger.data.dock`, default Table). The dock keeps its own height (the frame's pane,
  dragged and kept as before); the Table tab stays drawn while Code shows, so its rows, scroll, picks and chips wait.
  Escape on the tabs or anywhere in the Code tab puts the keyboard back on the selected node of the graph.
- Table: the preview of 37 (the rows leaving the selected node), or the rows of a run ("Run · <name>", 24.2).
- Code: the selected node's code in the dock's whole width and height, with the Map cell's editor, colouring and keys
  (`code-editor.js` with `fill`: Tab / Shift+Tab, Enter, Cmd/Ctrl+Enter runs, Cmd/Ctrl+S saves, Escape leaves).
  - A code node (a step of op `python` or `sql`, a table of kind `python` or `sql`): editable in its own language,
    with its badge ("pandas" / "SQL", `.dk-lang`, filled when the switch shows the other one).
  - A form node (any other step, and the start of a table made by a form: Join, Group by ...): its generated code in
    the language of the switch "pandas | SQL". The switch is the Map's (one per EDA, `code-store.js` useLang) and is
    also in this head (`.dk-switch`). Saved, the node becomes a code node exactly as in Map: PUT `steps/{sid}/code`
    `{code, lang}` for a step, PUT `C/nodes/{id}/code` for a form table, PATCH `params.code` / `params.sql` for a
    Python / SQL table. Reset (`can_reset`) brings the form back and drops the node's drafts in both languages.
  - A file's start: its read, read only. End: the table's whole code (`script` of GET `C/nodes/{id}/code`), read
    only. A view (chart, histogram ...): "No code".
  - Head: the tabs, the node's icon and name (the user's name for the node when it has one, else the formal name of the
    form its code came from, else the catalog's: "Filter", "Join", "Python", "SQL"), the badge, the unsaved mark, the
    rows leaving it; Read only, the switch, Discard, Reset, Save, Run. Under the code: what it printed and the
    one-line error ("Line 3: ..."), its line marked. A run's state is kept per node, as a Map cell keeps it.
  - Drafts are the Map's (`auger.map.drafts.<EDA id>[.sql]`, 24.6): a draft typed in the dock shows in the Map
    cell and back, survives Flow / Map and a reload, and Discard drops it in both.
  - Run tries the code (POST `code/run` with `lang` for a step, POST `C/nodes/preview` for a table's start), switches
    to the Table tab and shows the rows there under "Run · <name>" until another node is selected, the table changes
    or Clear. Nothing is saved. Saving closes Flow's form of that step (it is code now).
- Open code (`[data-act=open-code]`, icon `code`): on a code node in Flow (the editor's head in Horizontal, the card
  in Vertical, a code table's start), beside Reset to form and Open in Map. It selects the node, shows the Code tab
  and puts the keyboard in its code. The palette offers "Open code" (or "Show table" while Code shows).
- Selectors: `.dk-tabs [role=tab]`; `.dk-pane[data-tab=table | code]` (the hidden one has `hidden`);
  `.dk-code[data-show=code | form | file | view | end][data-id=<step id> | start | end][data-lang]`; `.dk-head`
  `.dk-title` `.dk-lang` `.dk-switch` `.dk-unsaved` `.dk-rows` `.dk-readonly`; `[data-act=discard | reset | save |
  run]` inside `.dk-code`; `.dk-code .ce-input`; `.dk-out`, `.dk-error`.

## 41. Few words: labels, numbers, buttons (2026-11-18; agent words; wins over earlier sections where they differ)

The owner: "make sure to desloppify too. There is still alot of unecessary text/summaries". The inventory of every
string, with keep / shorten / remove, is `.build/words.md`.

- Counting: words are runs holding a letter; numbers are not words; a value put into a text counts as one.
- Limits, tested (`tests/qa/test_word_limits.py`, `tests/verification/ui/test_words.py`): a string the page shows
  (text, label, title, placeholder, aria-label, toast) has at most 8 words; a refusal, message and hint together, 16; a
  node's settings line (`.pb-sum`, the editor's `.fe-sentence`, a card's line) and the import dialog's row census
  (`.ds-note`) 16, with no verb; an import note 12, without what it quotes from the file. Longer only when the test's
  `ALLOWED` names the string and says why (today: the key list a screen reader reads on the tables graph).
- Never: "you can", "this will", "note that", "please", an exclamation mark, a teaser that trails off with "...".
  A menu item that opens a form may end in "…".
- Filters in words (`app/filters.py describe_filter`, `js/views/data/panel-logic.js describeFilter`) use the formal
  operators of the Filter form and the chips: `region In ("North", "South")`, `units > 30`, `d ≥ 2026-03-01`,
  `name Contains "x"`, `code Regex "^A"`, `x Is null`, `price Between 1 AND 5`, `AND`, `OR`, `NOT (...)`; a blank value
  is `Null`; an In list shows 5 values, then `+N` (`SHOWN_VALUES`). Two columns compared: `end_date > due_date` (the
  old words chosen by a column's name, "is after", are gone: nothing reads a column's name). A histogram band:
  `weight ≥ 10 AND < 20`.
- A Filter step's sentence is `Filter: <condition>`, or `Filter: Remove <condition>` in mode Remove; its node line is
  the condition alone. The editor's head line drops the name the head already shows.
- Import: the row census is `13 rows = 2 title + 1 header + 6 data + 1 totals + 1 footnote + 2 blank.` plus, when they
  apply, `No header row.`, `Totals row 11 = sum of a and b.`, `b: sum 330, totals row 600.`, `2 blank columns
  dropped.`, `1 line with a stray quote read unquoted.`. The column names are not listed (the dialog shows them). Notes
  are one line each and only when something was changed or left out: `x.csv: header row 4; skipped above: "…"`,
  `x.csv: 1 footnote line skipped: "…"`, `x.csv: totals row 11 (Razem) removed`, `x.csv: hidden sheet skipped: Notes`,
  `x.csv: text sheet "Read me" skipped: "…"`, `x.csv: step "…" left out (fails here)`; type notes say the count and
  what was read (`a: 3 of 10 filled cells are not numbers: "N/A" x3; read as blank.`), no advice.
- Refusals name the cause in one line; the hint, when there is one, names the next action in a few words ("Cast it to
  a number first."). Explanations ("It may have been renamed or removed in an earlier step.") are gone.
- Tooltips only on icon-only buttons (Keep / Remove, Save as step, Reset, Fit, Tidy carry none). The step form's
  preview says what changed ("1 of 6 rows removed"), not the rows left, which the node already counts.

## 42. Closing the clean-up wave (2026-11-18; agent finish; wins over earlier sections where they differ)

- Reading order: sections 23 to 25 are the frame; 27 to 41 change it (27 no practice data, 28 locale, 29 limits are
  settings, 30 files of any language, 31 polish, 32 and 37 filtering from the data, 33 and 36 pandas, 34 and 39 the
  layout and free positions, 35 SQL, 38 CRUD, 40 the bottom dock, 41 few words). Where two disagree the later wins.
- Charts' words: `app/charts.py say(value, "currency")` writes no currency sign, like the page's `formatters`
  (render.js): "1.2M", "-41.2k". A sign is written only by the page, from the column's own currency (28).
- script.py's read check (`codegen._verified`): when the comparison of Auger's table with what the reading code gives
  runs out of DuckDB memory, the cell says the check could not be made and names AUGER_MEMORY, instead of saying
  the file was read "in a way this code cannot repeat".
- Limits the page sends: a run of a cell asks for AUGER_CODE_RUN_ROWS_MAX rows (`LIMITS.CODE_RUN_ROWS_MAX`, was a
  fixed 500); the table below asks for blocks of 200 rows, fewer when AUGER_PAGE_MAX is lower (`grid.js`).
- The pandas Cast type of several columns with month or day names of different languages (`in_english`) takes each
  column's names as arguments; one helper serves every column of the cell.

## 43. The rename to Auger (2026-11-18; agent rename; wins over earlier sections where they differ)

The app was called Crossdock; every name of it is Auger now. What changed, and what still reads the old name:
- Settings: `AUGER_<NAME>` (`app/config.py`, `docs/SETTINGS.md`). `app/setting_names.py` reads `AUGER_<NAME>` first and
  `CROSSDOCK_<NAME>` when the new one holds no text, so the new name wins when both are set. When any `CROSSDOCK_*`
  variable is set, the app (at start, on stderr) and the launcher print one line: `Old setting names in use, still
  read: CROSSDOCK_DATA -> AUGER_DATA, CROSSDOCK_THREADS -> AUGER_THREADS (not used: AUGER_THREADS is set). Rename them
  to the new names.` A refusal of a value read from an old name names it as `CROSSDOCK_<NAME> (now AUGER_<NAME>)`;
  every other message names `AUGER_<NAME>`. A script.py written since reads only `AUGER_PY_MB`, `AUGER_THREADS`,
  `AUGER_FILES`.
- Requests: a request that is not a GET carries `X-Auger: 1`; `X-Crossdock: 1` is still accepted (403 without either).
- The browser: kept choices are `auger.*` (theme, `auger.split.*`, `auger.data.*`, `auger.map.lang.<EDA id>`,
  `auger.map.drafts.<EDA id>[.sql]`, `auger.sheet.size`, sessionStorage `auger.preview.filters`). On every load
  `js/storage-names.js` (main.js imports it first) moves each `crossdock.*` key of localStorage and sessionStorage: the
  value is copied when the new key is missing (a value under the new name wins), then the old key is removed.
  `index.html`'s theme script reads `auger.theme`, else `crossdock.theme`.
- Docker: compose project, service and container `auger`, image `auger:local`, the test image `auger:test`
  (`AUGER_TEST_IMAGE`), `AUGER_UID` / `AUGER_GID`; the data folder is mounted at `/data` from
  `${AUGER_DATA:-${CROSSDOCK_DATA:-./data}}`, port 127.0.0.1:8321 as before.
- Launcher: `./auger`; `./crossdock` runs `./auger` with the same arguments. `./auger up` stops and removes a container
  named `crossdock` (and its network `crossdock_default`) after the build and before it starts `auger`, with one line
  that names the data folder it had (nothing is lost: the data is the bind-mounted folder); `down` removes it too;
  `status` names it, running or stopped. The image `crossdock:local` is left in place.
- Saved EDAs: `recipe.json`, `case.json` and the other files hold no old name. A raw table's comment in `db.duckdb`
  is marked `"by": "auger.readers"`; one marked `"crossdock.readers"` (written before the rename) is still read.
- Internal names: logger `auger`, temporary folders `auger-*`, the code namespace `__auger__`, the read's reject tables
  `auger_rejects` / `auger_reject_scans`.
- `tests/qa/test_no_old_name.py` fails on any "crossdock" (any case) in `app/`, the launchers, `compose.yaml`,
  `Dockerfile`, `.dockerignore`, `docs/` (not `docs/design/`), `tools/` and `tests/`, except the lines of its allow list,
  each with its reason.

## 44. The settings file, the container's size, Settings (2026-11-18; agent settings; wins over 29 and 43 where they differ)

The owner: "eventually I would like environment configs for ram and such too". docs/SETTINGS.md ("The settings file",
"Container") is the reference; this is the contract.
- `auger.env` at the project folder (`AUGER_ENV_FILE`, in the shell, names another) holds `NAME=value` lines; it is
  git-ignored. `auger.env.example` (committed) lists every setting of docs/SETTINGS.md commented out with its default
  and a short label; `tools/settings_doc.py --write` writes it from `app/config.py` (LIMITS, DEFAULTS) and
  `app/settings_table.py` (PLAIN); `tests/qa/test_settings_doc.py` fails when it differs. The commented examples that
  were in `compose.yaml` are gone.
- `./auger` reads the file for every command but `test`. A shell variable wins over the file (a blank one does not).
  A line that is not `NAME=value` or names no setting of the example: one line `<file> line N: ...`; `up` and `local`
  stop, the other commands go on. Values are taken as written (no expansion).
- `./auger up`: the Colima VM's size from `colima list --json` (a running profile, `default` first; a stopped VM sizes
  nothing).
  `AUGER_CONTAINER_MEMORY` (default 3/4 of the VM's MiB, written `<MiB>m`) and `AUGER_CONTAINER_CPUS` (default the VM's
  CPUs) become compose's `mem_limit` / `cpus` (`${...:-0}`: 0 is no limit, so no Colima means no limit). A limit larger
  than the VM, unreadable, below 512m, or CPUs not above 0: one line naming the setting (and `colima stop; colima
  start --memory N --cpu N` when the VM is too small), nothing built or started. Not set: `AUGER_MEMORY` = container
  MiB / 2 (`<n>MiB`), `AUGER_PY_MB` = container MiB / 3; source `derived`. `AUGER_WORDS` / `AUGER_UNITS` inside the
  data folder are handed over as `/data/<path>`, outside it refused in one line.
- compose reads the settings through `env_file: - path: ${AUGER_ENV_FILE:-auger.env}, required: false`. `up` writes a
  copy with every `AUGER_*` in force (the file, the shell on top, the derived values; not the launcher's own DATA, PORT,
  UID, GID, NO_OPEN, ENV_FILE, FILES) to a temporary folder, points `AUGER_ENV_FILE` at it for compose and removes it
  afterwards. compose's `environment:` holds only `AUGER_DATA: /data` and `AUGER_PORT: "8321"` (they win over the
  file); the published port is `127.0.0.1:${AUGER_PORT:-8321}:8321`.
- `AUGER_SOURCES` ("KEY:source ..."), written by the launcher for `up` (in the copy) and `local`: `shell`,
  `auger.env` (the file's name), `derived`, `compose.yaml` (DATA, PORT in the container). A setting it does not name
  is `default`; without `AUGER_SOURCES` (no launcher) a set one is `environment`. `local` drops the container settings.
- `./auger settings` prints `setting  source  value` for every setting of the example (the default as the example
  writes it when nothing sets it; `-` for none), then the Colima VM's size with `colima stop; colima start --memory N
  --cpu N`, then the settings file; it runs `colima list` only and changes nothing. Exit 1 when the file or the size
  has a problem (said on stderr).
- `GET /api/settings` answers the limits the app runs with (docs/SETTINGS.md): `{"values": {name: value}, "limits":
  [{"name", "setting", "value", "default", "low", "high", "unit", "bounds", "page"}], "settings": [{"name", "setting",
  "value"}]}`; the page reads `values` once at start (`js/limits.js`). It adds `"table"`: `[{"setting", "value", "source", "default"}]` for every setting the app reads
  (DATA, PORT, THREADS, MEMORY, MAX_UPLOAD_MB, PY_SECONDS, PY_MB, WORDS, UNITS, CONTAINER_MEMORY, CONTAINER_CPUS, then
  every limit); a `derived` or `compose.yaml` value is its own default. The start page's header has a gear (`.home-settings`, label
  "Settings") that opens a dialog "Settings" with that table (`.settings-table`: Setting, Value, Source, Default;
  a row whose source is not `default` has class `settings-set`); read only, no prose (`js/views/settings-view.js`,
  rows from `js/settings-rows.js`, `css/settings.css`, icon `gear`).
- Tests never touch the project's `./data`: `tests/conftest.py` points `AUGER_DATA` (and its old name when set) at a
  session temporary folder before the app is imported, and `tests/data_guard.py` fails the run at its end (exit
  1, one line per change) when `./data` or the folder the caller's data setting named changed (entries, sizes,
  modification times).

## 45. The Metric view (2026-11-18; agent metric; wins over 16 where they differ)

The owner (2026-11-18 23:00): "make a metric node, it should be able to show one or more metrics as cards". A sixth
kind of view (16.1): the step `view` with `"type": "metric"`, label "Metric" (search words: kpi, scorecard, big number,
card, headline number, metric card, key figure). It shows the rows that flow into it, changes nothing and stays out of
every hash and plan, as every view. No dashboard page was asked for and there is none.

### 45.1 The spec (`app/metrics.py`; checked on the way in by `steps.view_params`)

`{"metrics": [metric, ...]}`, at most `AUGER_METRIC_CARDS` (20) metrics; more is refused with "A Metric view shows at
most 20 metrics (AUGER_METRIC_CARDS); this one has 21." An empty spec is a new view: `{"metrics": [{"agg": "count"}]}`
(one card, the count of rows). A metric is one of:

- `{"id"?, "name"?, "agg", "col"?, "p"?, "weight"?, "by"?, "with"?, "sep"?, "where"?, "format"?}`: an aggregation of
  the list a Group by offers (`measures.AGGS`; the catalog entry carries them as `"numbers"`, the same options as the
  Group by's aggregations without "Percent where"), worked out by `measures.part_sql`, so a sum or a count of no rows
  is 0 and a count of a text column leaves blank cells out. `where`: a DuckDB boolean formula; only the rows where it
  holds are aggregated (its FILTER clause).
- `{"id"?, "name"?, "formula", "format"?}`: a DuckDB aggregate expression over the rows, as typed:
  `sum(revenue) / count(DISTINCT customer)`. Its conditions go inside it (`sum(x) FILTER (WHERE ...)`); a `where`
  beside a formula is refused.
- `format`: `{"style": "number" | "percent" | "currency" | "compact", "decimals": 0 .. AUGER_PLACES_MAX | null,
  "currency": text | null}`; left out, the value as the page writes any number.
- `name`: left out, the formal default of `measures` NAMING 2 (`count`, `sum_units`, `mean_price`,
  `count_distinct_region`, `p25_price`, `weighted_mean_x_by_w`) or `formula`, made unique among the view's metrics
  (`sum_units_2`); two given names that are the same (ignoring case) are refused. `id`: the page's key of a card.

Refused on the way in: another shape, unknown keys, an aggregation not in the list, a column that is not a text, a
format that is not one of the four, decimals out of range (naming AUGER_PLACES_MAX), two names alike. Formulas,
conditions and names are kept as typed (the page saves a draft while it is typed; a pause changes nothing in the box).
The error of that card when it is read: no column picked yet, an empty formula, a formula or condition that is not one
expression or reads a table, a column that is not there, a formula that does not aggregate.

A rename of a column before the view moves the names in its spec (`catalog.moved_view` -> `metrics.moved`): `col`,
`weight`, `by`, `with`, and the column references inside `where` and `formula` (`metrics.rename_sql`: DuckDB's parser
finds them; texts in quotes, function names and the arguments of a lambda stay; the rest of the formula stays as
typed; a new name is written bare when it can be, else in double quotes).

### 45.2 The values

`POST C/nodes/{nid}/metric {"spec", "at"}` -> `{"rows", "metrics": [{"id", "name", "value", "type", "family", "col",
"error"}]}`. `at` is the view's own step id (the rows flowing into it). `spec` is checked as on the way in (the page
sends the list it shows, also while it is being edited). One DuckDB query works out every metric that binds
(`SELECT count(*), m0, m1 ... FROM` the table at that step); a metric that cannot be worked out has `"error"`: one
short line ("The column "x" no longer exists in sales.", "Pick a column to calculate with.", "The formula does not
work: ...") and `"value": null`, and the others are still worked out. A query that fails while it runs is run again
one metric at a time to tell which one failed.

### 45.3 On the page (`views/data/board-metric.js`, `metric-logic.js` (pure), `css/metric.css`)

- The node's body is a grid of cards as wide as the room: the name small, the value large, nothing else (no trends,
  no colours that judge; a value that is no value reads "Null"; a card that cannot be worked out shows its error
  line). Vertical Flow: inline in the node, as tall as its height. Horizontal Flow: the node shows the names in its
  line, the editor beside the graph shows the cards (as every view). A card's menu: Copy value (a number as a box
  takes it back: no groups, the locale's decimal mark).
- Values are written in the browser's locale (`metricText`): Number (decimals fixed, or kept: two places from 1 up,
  three significant digits under 1, whole numbers whole), Percent, Currency (the currency typed, else the column's
  own, else the amount alone), Compact (`Intl` compact: 1.2M, 1,2 Mio.).
- Edit (the node's bar) opens the list of metrics under the cards: name, Aggregation | Formula, the aggregation and
  its column (and percentile, weight, by, with, separator as the aggregation needs), Where… (the app's formula
  editor), the formula (the same editor), the format. Rows are reordered by dragging their grip (or Alt+Up /
  Alt+Down on it, or Move up / Move down in the row's menu), duplicated (a given name gets `_2`) and removed from the
  row's menu; Aggregation / Formula in the bar add one at the end (not past AUGER_METRIC_CARDS, which the bar names).
  A change is saved 400 ms after the last one; the cards are read again 300 ms after it.
- Selectors: `.bd-metric[data-ready]`, `article.mt-card[data-id][data-name]` (`.is-error`, `.is-blank`), `.mt-label`,
  `.mt-value[data-value]`, `.mt-error`, `.mt-card-menu` (`[data-act=copy-value]`), `[data-act=edit-metrics]`,
  `[data-act=metric-add]`, `[data-act=metric-add-formula]`, `li.mt-row[data-id]`, `.mt-grip`, `.mt-row-menu`
  (`[data-act=metric-duplicate | metric-up | metric-down | metric-remove]`), `[data-act=metric-where]`.

### 45.4 Code (`app/metrics_code.py`)

- Map shows the Metric node as a read-only cell (`li.mc[data-op="view.metric"]`): pandas, `def node(df)` returning a
  `pd.Series` of the metrics, one plain pandas line each (`len(df)`, `df["units"].sum()`, a condition as
  `rows = df[mask]` through the formula translator; a formula over aggregates works out each aggregate on the rows
  into `parts`, then the formula over them); or SQL, one `SELECT <aggregates> FROM input` (plain, 35.8: the order the
  First / Last / List aggregations read is `row_no`). A metric that cannot be worked out is a comment line naming why;
  one with no pandas form makes the pandas cell raise NotImplementedError naming it (the SQL cell has it). Its code
  cannot be changed (a view) and Run does nothing on it.
- `GET C/nodes/{nid}/script.py` downloads the whole path to that table, from the files of the EDA, as one Python file
  that runs on its own (`text/x-python`, attachment `script.py`).
- `GET C/nodes/{nid}/script.py?at=<the view's step id>` and `GET C/nodes/{nid}/script.sql?at=<step id>`: the scripts
  end on that view: script.py prints the metrics and saves them as one row (`python script.py out.csv`), script.sql's
  last statement is the view's SELECT over the query that holds the table there. `at` naming another step: 400;
  a step that is not there: 404. The cell's head has `.py` and `.sql` (`[data-act=metric-script | metric-script-sql]`).

## 46. Generated code a person would write (2026-11-19; agent codetidy; wins over 21, 33, 36 where they differ)

- A pandas cell (Map, the Code tab, the entries of `GET C/nodes/{nid}/code`) is `def node(...)`: the origin comment,
  the imports the operation reads, the operation, `return`. The helpers it calls come after the function, at the top
  level of the cell, each once, and only when the operation (or a helper it calls) calls them. Python looks a name up
  when `node` runs, so the cell runs on its own: the worker runs the whole cell, then calls `node`. A helper that reads
  a module gets the import inside itself; an import nothing in `node` reads is not written. A helper stays inside
  `node`, above the operation, only when it reads a name `node` itself makes (none of the app's helpers do). Code:
  `app/codegen_tidy.py` (`cell`), used by `codegen_pandas.Cell.code` and `codegen_pandas_tables.Code.text`.
- Helpers are short and fitted to the column's type: a column written as DuckDB writes it as text is plain pandas for
  text, whole numbers, dates, decimals, doubles (`map(repr)`) and yes / no; `moment_text` (3 lines) for a date-time;
  the general `as_text` / `text_of` of the formula kit only for lists, records and other types. Table kinds: Join
  and Lookup compare `join_key(text)` (blank text is no key; a number, date or yes / no needs no helper), `loose(text)`
  for a loose match; groups are named by `key_ids(*key_texts)` (the md5 of the key texts). Before: a Join cell
  opened with about 60 lines of `text_of` / `as_text` / `join_key` (defects-finish 12); now a Join of two tables on a
  text key is 19 lines with one 4-line helper, a Group by on a text key 22 with one 5-line helper.
- script.py writes the helpers its blocks share once, under `# ---- helpers the blocks below call`, above the first
  table; a block keeps only the helpers that are its own: one whose text differs between blocks (a reader made from
  one column's settings), or one whose name the user's own Python binds (that one goes back inside its `node`). No
  table variable and no step function takes the name of a helper.
- Three table settings that had no pandas form now have one (36.2): a Group by with both subtotals and empty groups
  (the grid of every combination, rolled up level by level, the summary merged onto it, 0 for a count or a total); an
  as-of join on text or yes / no (each value's place in the order DuckDB compares them, a number `merge_asof` reads);
  Explode as JSON of a record or a map column (no list, so each row stays, its cell as DuckDB's `to_json` writes it:
  `as_json`; a record holding a FLOAT, HUGEINT, INTERVAL, BLOB, TIME or a map inside it says so and has no pandas
  form, as DuckDB writes those in JSON its own way). Lists of numbers and dates are exploded with `as_json` too.
- As-of joins (numbers and dates too) take, of equal rows of the second table, the first in its order, as DuckDB's
  ASOF JOIN does (before: the last).
- `app/codegen.py` holds no `sql("""...""", df=df)` fallback any more (defects-finish 17): `step_source` and
  `base_source` are pandas (`codegen_pandas*`) or SQL (`codegen_sql`), as `codegen_sql.lang_of` allows no other
  language; `_source`, `sql_literal`, `_macros`, `_arguments`, `PANDAS` and the old step emitters are gone. `sql()`
  stays in `app/pyframes.py` for Python the user writes.
- The page sends the language with a reset (`resetStepCode(table, step, lang)`, `resetTableCode(table, lang)`), so
  the answer's code is in the language the switch shows (defects-sqlmode 4).
- Tests: `tests/qa/test_code_tidy.py` (every step form and every kind, wider settings: no helper line before the
  operation, every helper called, no SQL or duckdb in a pandas cell, no internal name in an SQL cell),
  `tests/verification/code/test_code_tidy.py` (values worked out by hand; script.py run without DuckDB).

## 47. Branch, and the page defects of wave 16 (2026-11-19; agent page; wins over 25, 31, 32, 34, 37, 38 and 39 where they differ)

The owner, 2026-11-18 22:55, asked whether Flow can branch (only Split in two on a Filter did) and said "yes" to a plain
Branch on every node.

### 47.1 Branch (`app/branches.py`, `app/api/branches.py`; page `views/data/branch.js`, `branch-logic.js` (pure))
- A branch is a table of the kind `branch` (3.4, 20.3) that reads another table as it leaves one of its nodes: a step
  (`at` = its id), the start (`at` = `start`: the table as read) or End (no `at`: the whole table, later steps flow into
  it). It is made with POST `C/nodes` `{"kind": "branch", "inputs": [{"table", "at"}]}`: ONE undo step, "Added table
  <name>". Its default name is `<table>_branch`, then `_branch_2` ... (was `<table>_rows`). Its sentence says where it
  reads: "Branch of orders at step 3", "Branch of orders at start", "Branch of orders". The engine rebuilds it when a step
  up to `at` changes, never for a later one (tested).
- Where: the node's menu (right click on any node of Flow in both layouts and of Map: Rename, Branch, then the rest; on
  the start and End: Branch), the add menu of the "+" (group Combine: the rows leaving the node before the +), the
  palette ("Branch", synonyms branch from here, fork, continue as a new table; the hint names the node: "step 3 ·
  Sort", "Start", "End") and the key B (the keyboard on the graph, the column, the cells or nothing). The new table is
  selected with its name in the bar's box, selected, to type over (Enter keeps the name typed, Escape the default).
- Shown: a chip under the step in the Vertical column ("Outputs", 34), an output node with its link from the step in
  the Horizontal graph and in Map, the list of tables under its source (25.2). Its icon is `branch`; a branch made by
  Split in two (it starts with a Filter) keeps the filter's. A branch has no settings: no Edit / Settings button.
- Deleting steps that tables read at (a branch, or any table made at a step) asks first, in a short dialog
  (`dialog.br-ask`): its title "Delete step 3 · Sort" (or "Delete 2 nodes"), the count ("2 tables read here") and their
  names; Cancel; "Re-hang on step 2" (or "Start"; Cmd/Ctrl+Enter): the steps go and those tables read the nearest step
  above that stays, as before (DELETE `C/nodes/{nid}/steps/{sid}`, POST `C/nodes/{nid}/steps/delete`); "Delete with 2
  tables": POST `C/nodes/{nid}/steps/delete-with-tables` `{"steps"}` -> the state plus `removed` (table ids): the steps,
  the tables read at them and every table built from those, ONE undo step, "<table>: Removed step 3 and 2 tables".
- Code: the pandas cell of a branch is `def node(df):` with its sentence and `return df` (the frame handed in is the
  source at `at`); its SQL cell reads the source by the name script.sql gives the query holding it there:
  `FROM "orders: step 3"`, `"orders: start"`, a named step's `"orders: <identifier>"`, the table's own name for its last
  step that runs (`branches.at_reference`; a step that is off or a view leaves the rows as the step before it). Any
  table read at a step is named so in its SQL start cell (no sentence about it). script.py and script.sql hold the
  source at that step (`<table>_at_<step>` / the step's query) and give the branch's rows (tested by running both).
- Selectors: `[role=menu][aria-label=Node] [data-act=branch]`, `.dv-ops-item[data-entry="kind.branch"]`, `.dv-bar
  input` (the name box), `dialog.br-ask .br-count`, `[data-act=rehang | delete-tables | cancel]`.
- Tests: `tests/verification/core/test_branch_api.py`, `tests/verification/js/data-branch.test.mjs`,
  `tests/verification/ui/test_page.py` (screenshots with PAGE_SHOTS=<folder>).

### 47.2 The page defects (`.build/defects-finish.md` 10-16, 18)
- The header of a column (`css/page.css`): the filter button (top right) and the menu button (bottom right) show on
  hover / focus / a picked column as before; while they show, the name stops 16 px short of the filter button (a
  filtered column keeps it always); the small chart is always at most the cell's width less 16 px
  (`preserveAspectRatio="none"`: in a column under 96 px its bars are narrower, full height, and do not move under the
  pointer), so no bar is ever under the menu button. Column widths are as before (`grid.js columnWidth`).
- Picked bars of a header chart stay picked when the chart is drawn again from new rows (Clear all of the preview
  filters, a new profile): they go over to the new bars that hold the same values (a value bar to the same value, "the
  rest" to the rest, a range to every new bar whose middle lies in it or that holds its middle, a bar of one value to the
  bar holding it; `grid-bars.js carryPicked`); none: let go. A new
  read of the rows lets go of picked cells only (`clearCells`). Escape lets go of picked bars wherever the keyboard is
  (after an open dialog, menu or popover has closed itself).
- The add menu is up to 1,100 px wide (six columns of 150 px or more), never covers the view's bar (`.dv-bar`) and
  stands whole when it can: beside the row of its "+" above the table at the bottom, else beside it over that table,
  else, in the Vertical column (no node on the +'s line), anywhere under the bar; only then does its list scroll
  (`add-place.js spotFor`).
- Map's bar (pandas | SQL, Download .py / .sql) is a strip above the cells in both layouts.
- A column whose type changes in the same grid (a step switched on or added at the end) gets a width from its first
  profile of the new type (`grid.js` hints per type).
- A long table name in the list goes on to the next line after the marks that join its words (`_ - . /` ..., a `<wbr>`
  after each; `name-breaks.js`) and between a small letter and a capital, never inside a word unless one word is longer
  than the line. The name's text is unchanged (`textContent`); Playwright's `:text-is` does not see through a `<wbr>`:
  tests find a table in the list by its text (`has_text`).
- Races under load: every read of a table (rows, profile, columns, step effects, values, aggregates) goes through
  `step-reads.js readAtStep`, also without `at`; deleting tables is a change that may take things away
  (`changingSteps`): reads on their way are stopped before it is sent, new ones wait for it and are not sent about a
  table that is gone (no 404). A name box's late return of the keyboard to its node leaves it where another box or
  anything else holds it (F2 right after Escape keeps its box).

## 48. Values in any script and language (2026-11-19; agent scripts; wins over 6, 28 and 30 where they differ)

Findings G03-G07 of `.build/generality-blind.md`. Owner: `app/scripts.py` (new), the word data in
`app/locale_words.py`, the date and number rules in `app/typeparse.py`. Tests: `tests/verification/ingest/test_scripts.py`,
the blind battery (`tests/validation/generality_blind`, its G03-G07 marks are gone).

- Digits of any script. `app/scripts.py` builds from Python's unicodedata (never a hand list) every decimal digit of
  Unicode (category Nd: full-width, Arabic-Indic, Persian, Devanagari, Bengali, Thai, Myanmar, Tibetan, mathematical
  ...) and the full-width forms of ASCII (U+FF01-U+FF5E by NFKC) with the ideographic space. `plain(text)` writes them
  as 0-9 and ASCII, one character for one; `plain_sql(x)` is the same in DuckDB (a text of ASCII only passes through at
  the cost of one comparison); `PLAIN_PY` is the same reader for generated pandas (`plain_digits`).
- The Arabic decimal sign ٫ is a decimal sign and the Arabic group mark ٬ a group mark in every column, whatever
  `decimal_comma` says ("١٫٥٠٠" is 1.5 in a table of decimal commas); full-width ． and ， are as ambiguous as . and ,.
- TypeSpec `"scripts": true` reads digits of any script and full-width forms in numbers and dates. infer.py sets it on a
  number or date column some of whose cells write them; the page's Cast type sends it with every number
  (`castSpec`, `typeSpec`, kept when the type changes within its group); a date spec without `formats` reads them
  without it; `"scripts": false` turns that off. It is not implied by `clean`: the reading costs about 1.6 ms of query
  planning per column, which a table of thousands of plain number columns would pay for nothing.
- Shapes write a digit of any script as 9 and full-width forms as ASCII, so a column of ١٢٣ has the shapes of 123. A
  cell typed into the grid, a filter's value and Find value read digits of any script too (`sqlutil.parse_cell`,
  `read_moment`, `rows.search_filter`).
- Numeric dates from rules, not a list of strings: points with spaces and a point after the last part (2026. 3. 25.,
  2026. 03. 25., 25. 3. 2026, the last one day or month first like 25.3.2026); the year first before a month name
  (2026. március 25.); dates written with words between their numbers, from `locale_words.DATE_MARKED` (2026年3月25日,
  2026년 3월 25일, ngày 25 tháng 3 năm 2026), where a marker of one letter may have spaces around it or none
  (2026 年 3 月 25 日); a day name in brackets after the date, ASCII or full-width ("(水)", "（周三）", " (수)", "(Wed)")
  is written "(%a)" in the format and is not checked against the date (the day names of every language and the
  one-letter ones of `WEEKDAY_LETTERS`). Each with the usual times after it.
- Ordinal days: in a format with a month name, the day may carry an ending of `locale_words.ORDINALS` (1st, 2nd, 21st,
  1er, 1ᵉʳ, 1º, 1.º, 1°, 1:a, 1ste). Such an ending after the digits of a day is never read as a name ("st" of "1st" is
  no Czech Wednesday). The words between day, month and year come from `DATE_LINKS` (15 de marzo, 1st of March).
- ISO 8601 week dates: %G %V %u ("2026-W11-3", "2026W113"); a week alone ("2026-W11") is its Monday; a week the year
  does not have (2025-W53) is blank. A column read so has a `week_dates` note: `tago: 40 cells ISO week dates, read as
  days ("2026-W11-3" is 2026-03-11).`
- Words of 14 more languages, one entry per language in each table as for the first 14: Japanese, Chinese, Korean,
  Hindi, Russian, Ukrainian, Arabic, Hebrew, Greek, Romanian, Hungarian, Indonesian, Vietnamese, Thai (yes / no,
  blanks, totals, month and day names, full and short). A name of several words or with points inside (tháng ba,
  มี.ค., كانون الثاني) is read as one phrase. Words are split into letters and marks of any script (the vowel signs
  of Devanagari and Thai belong to their word), and `fold` drops the accents of Latin, Greek and Cyrillic only ("ไม่"
  stays apart from "ไม้"). A Greek word ending in ς is also read with σ. The user's word file takes two more keys:
  `ordinals` and `date_marked` (formats with %Y %m %d).
- Yes/No by its values needs a yes word and a no word of one language (y / n and t / f count as English), or a yes and
  a no word when one of them is the user's own: a column of one word ("da", "Co", "igen", "是") or of words of two
  languages ("da" / "nein") stays text. A column the file declares as yes / no keeps that type.
- pandas (Map, script.py): the Cast type readers do all of the above in plain Python and give, cell by cell, what DuckDB
  gives (`test_scripts.py same_in_pandas`).

## 49. Code pages, the header repeated inside the data, refusals that name their limit (2026-11-19; agent readers; wins over 6, 14 and 30 where they differ)

Owner: `app/code_pages.py`, `app/header_repeats.py`, their parts of `app/readers.py` and `app/ingest.py`. Tests:
`tests/verification/ingest/test_code_pages.py`, `tests/verification/ingest_api/test_readers_gaps.py` (made-up files in
27 language / code page pairs, short and long), the blind battery (G01, G02, G12).
- Encodings (replaces "else Windows-1252" in 6): a text file is UTF-8, UTF-16 or UTF-32 by its byte order mark; UTF-16
  without a mark by its NUL bytes (30% of the first 4 KB, or 5% all on one side and the text readable); UTF-8 when every
  byte reads so. Any other file is read in the code page that reads it best (`code_pages.guess`): every candidate of
  AUGER_CODE_PAGES (default: Windows-1252, 1250, 1251, 1253 to 1258, 874, GB18030, Big5, Shift_JIS, EUC-KR, EUC-JP,
  KOI8-R / U, ISO-8859-2, 5, 7, 9, 8, 6, 13, 4, 10, 15, 16, 3, 14, 11, 1, Mac Roman; UTF-8 itself competes, so a UTF-8
  file with a stray byte stays UTF-8) decodes the lines that hold bytes beyond ASCII (AUGER_CODE_PAGE_SAMPLE_KB), and
  the text is scored: odd characters (undecodable bytes, controls, a sign inside a word, two scripts in one word, a
  letter of another script between a-z letters or alone on a line of a-z words, a small letter then a capital inside a
  word, a word of Latin letters none of which is a-z, a mark on a letter of another script, East Asian characters
  outside the first level of the code page's own standard) count AUGER_CODE_PAGE_ODD_WEIGHT times a letter no language
  of `code_pages.LETTERS` (or of the user's: `"letters": ["áčđŋšŧž"]` in the AUGER_WORDS file, one string of letters
  beyond a-z per language, most frequent first) uses; letters a language uses rarely count part; the order counts
  AUGER_CODE_PAGE_ORDER_WEIGHT. Readings that give the same text are one reading (the earlier name is given).
  Measured: right on all 375 made-up files of 5 rows or more (75 language / code page pairs, two word lists of their
  own); below 5 rows Latin pages that share most letters stay ambiguous (2-row Lithuanian may read as Windows-1252,
  a few rows of EUC-JP kanji only as GB18030); about 0.2 s per file at the default sample.
- Windows-1258 writes Vietnamese tone marks as marks of their own: its text is put in composed form (NFC), a line at a
  time. Bytes an encoding has no character for become U+FFFD; the receipt counts them (`lost_bytes`) and a warning
  says `3 bytes not Windows-1250: shown as �.`.
- The receipt's `encoding` is the label (`Windows-1250`, `GB18030 (GBK)`, `Shift_JIS (Windows-932)`, `UTF-16 LE` ...).
  A drop gives one note for a file read in anything but UTF-8: `mzdy.csv: encoding Windows-1250`; plain ASCII and
  UTF-8 say nothing.
- The import settings (`GET C/files/{fid}/raw?encoding=...` answers `"encoding"`, the one shown, and `"encodings"`,
  every one offered: UTF-8, UTF-16 LE / BE, UTF-32, then AUGER_CODE_PAGES; [] for workbooks and other files) show a
  text file's rows in any of them; `POST C/nodes/{nid}/layout {"encoding": label}` keeps it in the source table's
  settings (`params.encoding`; picking the one the reader found takes it away). The file is then read in it into
  `x.raw_<fid>_<sheet>_e<codec>`, its columns named again (like another sheet), its automatic steps made again; Undo,
  a rebuild from the file (db.duckdb deleted, an EDA from a zip), the rows API and the downloaded pandas code
  (`read_cells(..., encoding="cp1250")`) read the same. script.sql reads such a file from a Parquet copy (DuckDB reads
  UTF-8, UTF-16 and Latin-1 only). Page: a select "Encoding" in the import settings' bar (`.ds-encoding`), text files
  only; changing it shows the rows in that encoding at once, Apply keeps it.
- Header rows repeated inside the data (logs glued together, a report pasted page by page): a row between the first and
  the last data row whose every kept cell equals the cell of a header row (the header row and up to two rows of names
  or units under it), compared as names are made (white space at both ends dropped, runs of white space one space,
  NFC), is no data. Never looked for when the header has fewer than two filled cells; a row equal in some cells only
  stays. The receipt counts them (`repeated_header_rows`; census `208 rows = 1 header + 200 data + 7 repeated
  header.`); the drop removes them with the totals row in ONE automatic Delete rows step and says
  `requests.log: 7 repeated header rows removed`; the import settings find them again for another header row. Text
  files, workbooks (.xlsx, .xls, .ods) and Numbers files alike. At most AUGER_HEADER_REPEATS_MAX are removed; more:
  `x.csv: header repeated over 10,000 times; first 10,000 removed (AUGER_HEADER_REPEATS_MAX)`.
- A file of which no row could be read is refused naming the limit each line went over, the size found and the
  setting: `"wide.csv": no row read: 61 lines of 3,000 fields, over 2,000 (AUGER_FILE_COLUMNS).`, `"x.csv": no row
  read: 2 lines of up to 9,000,000 characters, over 8,000,000 (AUGER_LINE_CHARS).`; both kinds are joined by "; ".
  The receipt keeps them as `rejected_limits` [{"setting", "limit", "unit", "lines", "most", "least"}]. Every line is
  held to AUGER_LINE_CHARS, not only one that runs over a block of the file.
- Old binary Excel (.xls, BIFF8) was already read by python-calamine like any workbook (formats, hidden sheets, the
  header repeated); now tested with files written by `tests/verification/ingest/xls_writer.py`. No package added.

## 50. The code editors: Monaco (2026-11-19; agent editor; wins over 24.1, 24.2, 24.5, 24.6 and 40 where they differ)

The owner, 2026-11-18 22:40: "make ALL code block IDEs like viz code, not like a word doc". Every place code is shown
or typed is one component, `views/data/code-editor.js` (`<CodeEditor>`, the props the Map cell's editor had: value /
onChange, lang, rows / fill, errorLine, readOnly, label, onRun, onSave, onEscape, onFocus, innerRef), now Monaco, the
editor of VS Code (MIT, vendored: docs/ARCHITECTURE.md 6). Map cells (pandas and SQL), the dock's Code tab, the SQL
sheet, read-only generated code (a file's read, End's whole code, a form node's code before it is edited) and the
formula boxes of the forms (Computed column's Expression and its More columns, Set values' "this formula", Case
when's "A formula", the Saved formulas dialog). Nothing is loaded from the internet.

- Keys, as in VS Code: Cmd/Ctrl+Enter runs (a formula box: applies its form), Cmd/Ctrl+S saves, Escape gives the
  keyboard back (a Map cell and the dock: to the graph) once no suggestion list, find bar, parameter hint or snippet
  is open; Cmd/Ctrl+F find and replace, Cmd/Ctrl+/ comments the lines (`#` / `--`), Alt+Up / Down moves lines,
  Shift+Alt+Down copies them, Alt+click and Cmd/Ctrl+D add cursors, Ctrl+Space suggests, folding (Python by
  indentation), brackets and quotes close and match, Enter keeps the indent (Python: one stop more after a line
  ending in ":", one less after return / pass / raise / break / continue), Tab / Shift+Tab indent. A read-only editor
  and a formula box let Tab move on. Ctrl/Cmd + wheel over a cell still zooms the canvas.
- Colours: the app's (`--code-bg`, `--ink`, `--tk-k` keywords, `--tk-s` strings, `--tk-c` comments, `--tk-n`
  numbers, `--tk-q` "quoted names" and {named values}, `--code-select`), light and dark, made again when the theme
  changes (`code-theme.js`); the app's mono font, 12.5 / 18 px. Grammars (`code-grammar.js`): Python with the
  keywords of the Python that runs the code; DuckDB SQL with DuckDB's keywords (reserved ones in any case; the
  unreserved ones, which are also column names such as year or name, and type names only in capitals).
- Completion while typing and on Ctrl+Space, and hover (`code-complete.js`, `code-columns.js`), from no list kept by
  hand: the columns coming into the node (a step: the columns route of docs/API_ADDITIONS.md at the step before, or start; a
  table's start: its inputs' columns; the SQL sheet: every table's), quoted for the language (pandas
  `df["a \"b\""]`, SQL and formulas `"a ""b"""`; inside a quote already typed, the name fits that quote and the
  quote is closed once); after `df.` pandas' DataFrame and Series members; DuckDB's functions with every form; the
  formula catalog (GET `C/functions`, saved formulas with their arguments) in formula boxes, its insert as a snippet
  whose arguments are tab stops; SQL also the tables it reads (`input` in a step). Hover: a column's type, a
  function's forms and description, a formula function's words and example.
- GET `/api/editor/words` -> {"python": {"keywords", "builtins"}, "pandas": {"DataFrame", "Series": [{"name", "kind",
  "signature", "doc"}]}, "duckdb": {"keywords": [{"name", "category"}], "types", "functions": [{"name", "type",
  "forms", "description", "examples"}]}, "versions"}: read from `keyword`, `builtins`, `pandas`, `inspect` and
  `duckdb_keywords()` / `duckdb_types()` / `duckdb_functions()` of an in-memory database (an EDA's macros are not in
  it), made once per process (`app/editor_words.py`, `app/api/editor.py`).
- The last error (a run or a refused save): its line gets `.ce-mark` (in the numbers `.ce-gmark`), a red underline,
  and its message on hover; `.ce[data-error-line]`.
- A formula box (`single`): one line high (28 px, like the form's fields) and growing to 6 lines, no line numbers;
  Enter applies the form (`onSubmit`, else the `<form>` it is in) unless a suggestion list is open, Shift+Enter starts
  a line. The function list, Values and the column buttons stay beside it (`functions.js` `FormulaBox`, `FormulaLine`).
- The dock's editor has a minimap that the editor's context menu (and F1) turns on and off, kept in this browser
  (`auger.editor.minimap`); cells have none.
- Speed: before an editor is made the code shows as the same coloured text (`.ce-static`; a formula box in Monaco's
  own colours). A cell becomes an editor when it comes into sight (one IntersectionObserver), while the page is idle
  (requestIdleCallback), and gives its editor back 4 s after it left sight (its text, undo and marks stay); a formula
  box becomes one when clicked or focused; the dock and the SQL sheet at once. Measured (`tests/verification/ui/
  test_editor.py`, `test_map.py`): 200 cells open in about 4 s (the code of 200 steps from the server; 3 editors
  made in sight, 21 after scrolling through), a key typed is drawn in about 33 ms (two frames), a scroll frame about
  16 ms; 60 cells: open 1.1 s, selecting a cell 50 ms to the second frame after it, a key 33 ms, a pan frame 17 ms;
  of ten formula boxes only the one clicked is made, in about 80 ms.
- When Monaco's files cannot be loaded (a missing file, a script error, or nothing within 20 s) every editor is the
  textarea editor of before (`code-plain.js`, `data-engine="plain"`), with its keys and colours.
- Selectors: `.ce[data-lang][data-engine=static | monaco | plain][data-label][data-error-line]` (`.is-single`,
  `.is-fill`, `.is-readonly`, `.has-error`); `.ce-input` is what takes the keyboard (the coloured text before Monaco,
  Monaco's textarea after, the plain editor's textarea); `.ce-mark`, `.ce-gmark`; Monaco's widgets in `.ce-overflow`
  (a dialog's own when the editor is in one; on the canvas inside the cell, so they zoom with it). The `.ce` element
  carries `ceApi` {value(), set(text), focus(), live(), editor(), selection(), select(from, to)} for tests and tools;
  browser-test helpers in `tests/verification/ui/code_box.py`. Tests: `tests/verification/js/data-code-complete.test.mjs`,
  `tests/verification/code/test_editor_words.py`, `tests/verification/ui/test_editor.py`.

## 51. Memory at scale (2026-11-19; agent memory; wins over 21 and 35 where they differ)

Numbers, and what `AUGER_MEMORY` covers and what it does not: docs/SETTINGS.md "Memory".

1. **Tables in memory are written.** DuckDB keeps a table it has just made in memory, not movable, until a checkpoint.
   `app/memory.py relieve(cur)` writes them (CHECKPOINT) once DuckDB counts more than `AUGER_UNWRITTEN_MB` (64) of
   them; it never fails (a database in memory, or a checkpoint DuckDB refuses while another transaction is open, is
   left for the next table). Called after every table the engine builds (`engine._run`) and every stored Python run
   (`pyrun._realize`). New code that creates tables in an EDA's database calls it too.
2. **Code runs never copy their answer.** `POST .../code/run`: pandas reads the stored run's first rows by their
   position (`rowid < n`, put in order in Python; a column named rowid falls back to `ORDER BY __ord LIMIT n`); SQL
   takes the first rows of `... ORDER BY __ord` from the stream (`fetchmany`) and counts with `count(*)` of the query.
   No TEMP TABLE, no top-n over a wide row (DuckDB's top-n of 3,000 columns held 1.2 GB). A Python run's input reaches
   the worker in batches of `AUGER_BATCH_CELLS` cells (`memory.batch_rows`).
3. **Wide reads go a part at a time.** Stats (`rows.stats_at`) runs `ops_tables.describe_parts` one part after
   another; the Describe table is the parts joined by UNION ALL (one SELECT per `AUGER_PROFILE_COLUMNS` columns, rows
   numbered on). The check of a script's reading code (`codegen._verified`) compares place by place, as many columns
   at a time (`codegen._same_places`), not by one EXCEPT ALL of every column.
4. **No FILTER whose number grows with the data.** Write `count(CASE WHEN c THEN 1 END)` / `sum(CASE WHEN c THEN x
   END)` instead of `count(*) FILTER (WHERE c)` when there is one per column or pair: DuckDB gives every FILTER a chunk
   of all of the query's aggregate inputs (a correlation matrix of 30 columns: 7.1 GB). Done in engine
   `_lost_sql` / `_cells_sql` / `_changes`, `ops_tables.relate_sql` and `transpose_sql`, the readers' totals check, and
   `measures._call` / `part_sql` (every aggregate of a Group by or a Pivot with a condition; list_distinct keeps its
   FILTER, since list() would keep the NULL a CASE makes).
5. **script.py reads a chunk at a time.** app/pyread.py turns rows into Arrow `CHUNK` (65,536) rows at a time, counts a
   workbook's rows instead of keeping them, reads Parquet in batches, and writes a list, an object or a map as DuckDB's
   `to_json` does (a map is an object; keys as text; a decimal of up to 15 digits as a double, a wider one as written;
   doubles positional from 1e-6 to below 1e21; times without trailing zeros; zones as `+00`).
6. Tests: tests/verification/core/test_memory_scale.py, tests/verification/code/test_script_reader_scale.py,
   tests/qa/test_battery_memory.py (both batteries in one process under a bound on its peak resident size and on its
   largest child's).

## 52. Closing wave 16 (2026-11-19; agent finish2; wins over earlier sections where they differ)

- Reading order: 43 the rename, 44 the settings file, the container's size and Settings, 45 the Metric view, 46
  generated pandas (the operation first, its helpers after), 47 Branch and the page defects, 48 values in any script and
  language, 49 code pages, a header repeated in the data and refusals that name their limit, 50 the Monaco editors, 51
  memory at scale. Where two disagree the later wins. Code comments that said "SPEC 44" for Branch or the editors now
  say 47 and 50.
- Routes: `GET C/nodes/{nid}/script.py` (45) and `GET /api/settings` (44) are written in this file now; their lines
  left docs/API_ADDITIONS.md (tests/qa/test_spec_routes.py).
- Column names in the table below (grid.js `fitNames`): the width a column opens with is worked out from the count of
  letters of its name and values (`columnWidth`); a name that width still cuts (wide letters, another script, the
  decimal glyph) is measured once on screen and its column widened by what it lacks, at most to 320 px, kept in the
  column's width hint. A header pointed at, focused, picked or filtered keeps room for its buttons and is not measured
  then; a column sized by hand keeps its width. Test: tests/verification/ui/test_header_names.py.
- Typing (lib.js `isTyping`): a textbox that is not read-only counts as typing, so a key pressed in a code or formula
  box before its editor has started (code-editor.js `ce-static`) reaches no shortcut of the page (a "b" made a Branch)
  and a paste there makes no table. Test: tests/verification/js/typing.test.mjs.
- The import's notes (14: "plain sentences worth showing once"; an encoding that is not UTF-8, the header found below
  line 1, a totals row or repeated headers removed, a limit hit with its setting) reach the screen: after files are
  dropped or picked, the first note is the toast in place of the import's own, keeping its Undo; with more than one,
  "N more" and Show all, which lists them in the dialog "Import". A file that could not be read still comes first
  (its toast's Show all lists the notes after the failures). views/data/index.js `announce`. Test:
  tests/verification/ui/test_import_notes.py.
- The batteries: no stage of tests/validation/generality or tests/validation/generality_blind is marked xfail
  (test_battery.KNOWN, test_long.KNOWN and generality_blind/known.KNOWN are empty).
