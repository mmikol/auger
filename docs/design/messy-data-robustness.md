## 1. Top ideas, ranked

1. **[MVP] Text-first loader, no auto-detection.** Every file lands as text with `_rid` = its row in the original; types are an editable recipe step. (DuckDB's sniffer read a test file with two title lines as one pipe-separated column, silently.)
2. **[MVP] Load receipt.** "5,024 rows = 3 title + 1 header + 5,018 data + 1 totals + 1 footnote. Units sum matches the file's own total." Row counts on every graph edge.
3. **[MVP] Join preview with conservation.** Key uniqueness per side, rows before/after, share of rows and of the main measure matched, left totals before vs after. A changed total is red.
4. **[MVP] "Explained by".** When oddities (blanks, negatives, 10x smaller, day-first dates) sit in one value of another column, the check names it.
5. **[MVP] Title lines and footnotes on a "Read this" card.** "* Reno capacity in cartons (10 units)" is usually the planted trap.
6. **[MVP] Caveats travel.** An unresolved red check follows its column into Explore, charts and the appendix; dismissing it writes an assumption line.
7. **[MVP] Impact in the measure.** Each check states its effect on the main number (the Explore measure, else the first units/cost column); the panel shows the top 5.
8. **[MVP] All-or-nothing rebuild.** Dry run, one transaction, nothing changes on failure.
9. **[MVP] Edit one, fix all.** Editing a cell whose old value recurs offers "apply to all 311 cells that say 'RENO'" as one find/replace rule.
10. **[MVP] Disposable database.** Originals + recipes are the truth; landed text is cached as Parquet.
11. **[LATER]** Per-group reading rules ("day/month where site = MEX-01"); re-attaching edits by key when a corrected file arrives.

## 2. Detailed spec for my lens

"(ran)" = executed on DuckDB 1.5.6 / python-calamine 0.9.1 from `~/Documents/GitHub/crossdock/.venv`, host Mac, 4-18 threads. Nothing ran in Docker.

### Ingest

| Input | Rule |
|---|---|
| Encoding | Fixed ladder: BOM; NUL bytes in ≥30% of the first 4 KB = UTF-16 (BOM-less UTF-16 passes a UTF-8 decode; ran); strict UTF-8; else Windows-1252. No guesser: `charset-normalizer` (in `requirements.in`) called every Windows-1252 sample cp1250, so "São Paulo" became "Săo Paulo" (ran). Transcode in Python: DuckDB's `latin-1` rejected a file with Windows dashes and `windows-1252` needs a downloaded extension (ran). |
| Delimiter | comma, tab, semicolon or pipe: most lines at the modal field count (≥80%) over the first 200 lines. |
| DuckDB read | Explicit only: `auto_detect=false, header=false, all_varchar=true, null_padding=true, store_rejects=true, max_line_size=16MB, columns={...}`; `row_number() OVER ()` as `_rid` (kept file order on 3M rows; 104 MB in 0.4 s; ran). Rejects are listed with line and text. "TOO MANY COLUMNS": widen, reload. A multi-line reject means a stray quote swallowed lines: reload with quoting off. Unwrap `="00123"`. |
| Excel | `iter_rows()` keeps true row numbers (default `to_python()` trims leading empty rows/columns; ran); cells become text, same loader. Whole numbers arrive as `1200.0`: drop the `.0`. Formats are lost: 94.5% arrives as 0.945, `#N/A` as blank (ran). Hidden sheets listed, unticked. |
| Merged cells | `merged_cell_ranges`: header, repeat across; vertical in body, repeat down; horizontal, keep left. |
| Blank rows/columns | Dropped, counted. Blocks split by a blank column or 2+ blank rows: load the larger, warn. |
| Day-number dates | 32,874-55,153 under a date-like header: `DATE '1899-12-30' + floor(x)` (`CAST` rounds 45231.75 up; ran). |

### Header, title, footer

W = modal filled-cell count of the first 200 rows. Header = first of the first 50 non-blank rows with the top score (minimum 4): `3*[filled≥0.7W] + 2*(text share) + [all distinct] + 2*(share of columns that are text here but ≥80% numbers/dates in the next 20 rows) - 2*[a cell>60 chars]`. None: "no header", Column A, B... A second text row under a merged or gappy one gives `Upper - Lower`; a row of ≥60% unit words is appended ("Weight (kg)"). Rows above = title; sparse text rows after the last row with filled≥0.5W = footnotes.

No dialog: load on the guess, then a banner "Header guessed on row 4. Change".

### Column names

Label = original text. Field name: no accents, lowercase, symbols to `_`, empty to `column_f`, leading digit gets `c_`; reserved words get a trailing `_` (`from to end case order group in table limit` are reserved; ran); dedupe ignoring case (`"Site"` and `"SITE"` collide even quoted; ran). Rename changes the label only, so steps never break. Generated SQL quotes every identifier and writes `AS "alias"` (bare `share`, `year` fail to parse; ran).

### Types

Full column, no sampling (3 patterns on 3M rows: 0.2 s; ran). Trim; blank words (`NA N/A #N/A NULL none - ?`) become blank, counted. Decide by pattern, never by `TRY_CAST` alone: it reads '12.7' as integer 13, '1e3' as 1000, '0x1F' as 31, 'nan' as NaN (ran).

| Type | Accept |
|---|---|
| Identifier (text; tested first) | a leading zero; 16+ digits; header ends `id no code key zip sku #`; or all one length ≥6 and ≥90% distinct. Never a measure. |
| Number, money, percent | `[+-]?\d{1,15}` with optional comma groups and decimals; optional `$ USD CAD MXN R$ €`; `(1,234.50)` and trailing `-` negative; `K/M` multiplies; `%` divides by 100. BIGINT or DOUBLE + display format. |
| Date, date-time | pattern picks the family, then `try_strptime(v, [formats])`; demand a 4-digit year (`%Y` accepts '24' as year 24; ran) |

Fit among non-blank cells: 100% apply; 95-100% apply, misfits blank + stray-cells check; 60-95% stay text with a hint. Decimal comma is decided per column.

**Day or month first.** A = rows with first part >12, B = second part >12. Only B: month/day. Only A: day/month. Both: red "written two ways" + explained-by. Neither: fewest negative gaps against other date columns, then month/day, logged as an assumption.

**Time zones.** Not `%Z` (PST parses, PDT returns blank; ran): take the trailing token by pattern, own fixed-offset table. Numeric offsets via TIMESTAMPTZ then `AT TIME ZONE 'UTC'`; a direct cast to TIMESTAMP silently drops the offset (ran). Store plain TIMESTAMP: returning TIMESTAMPTZ to Python fails without `pytz`, which `requirements.in` lacks (ran).

### Checks on every table

R = "changes your numbers", A = "worth a look", N = note. Odd rows O are "explained by" label column c when values with `count(O and c=v)/count(c=v) ≥ 95%` cover ≥90% of O.

| Check | Lvl | Found by | Says | Fix (recipe step) |
|---|---|---|---|---|
| Mixed units/scale | R | unit words in cells (`regexp_extract(v,'^[-+$]?[\d,.]+\s*(.*)$',1)`, 2+ distinct); a unit/currency column with 2+ values; per label value `median`, `quantile_cont` 0.1/0.9: median ≥8x or ≤1/8 of the rest, no p10-p90 overlap; a rate mixing 0-1 and 1-100 | "capacity at site = Reno runs about 10x below every other site. Probably a different unit." | conditional update `capacity*10 where site='Reno'` + assumption |
| Exact copies | R | `GROUP BY` all columns `HAVING count(*)>1` | "214 rows are exact copies; they add 3,100 units (1.8%)." | dedupe |
| What one row is | N, A | `count(DISTINCT ...) = count(*)`: single columns, then pairs/triples of the 6 best candidates | "One row per order_id + line." / "96 order_ids repeat." | dedupe, keep latest by date |
| Several spellings | A | fingerprint (lowercase, no accents/punctuation, sorted words), `GROUP BY fp HAVING count(DISTINCT v)>1`; unique word-subset (RENO in Reno NV); `jaro_winkler_similarity ≥ 0.92` up to 2,000 distinct values. Never when digits differ (DC 1, DC 2) | "site spells one place 3 ways: 'Reno, NV' 4,102, 'Reno NV' 311, 'RENO' 57." | find/replace map to the commonest |
| Stray spaces | auto | `v <> trim(v)`; non-breaking and zero-width characters | "Tidied spaces in 2,310 cells." | trim step at import; case variants only suggested |
| Stray cells (not numbers/dates) | R with digits, else A | raw text where the typed value is blank, `GROUP BY raw` | "units: 23 cells are not plain numbers: '120 cartons' x12, 'TBD' x3. They count as blank." | conditional update "read as 120" / leave blank |
| Totals row | R | label starts total/subtotal, or blank keys, AND value = sum of the other rows within 0.5% in half the number columns | "Row 5,023 is a totals row. Left in, every total doubles." | delete rows (auto when both signals agree); kept as control total |
| Far-out values | A | beyond `q3 + 3*IQR` / `q1 - 3*IQR`; on `ln(x)` when p99/median >20 | "freight_cost: 4 rows far above the rest, 31% of the total." | filter rows / keep ("checked") |
| Rows needing a decision | A | `x<0`; blank share 0.5-60%; label values containing cancel, void, test, deleted, draft; each + explained-by | "delivered_date is blank on 412 rows; all are status = In Transit: unfinished, not missing." / "status = Cancelled: 1,204 rows, 3.8% of units. Decide and note it." | filter / keep; both log an assumption |
| Date coverage and order | A | `generate_series(min,max)` anti-join: gaps ≥3 days; last period <60% of the median period; 1900-01-01, 9999-12-31; after today; date pairs where ≥95% of rows have a ≤ b: the rest | "Nov 2024 stops on the 12th. It will read as a drop." / "Delivered before shipped on 37 rows." | filter; conditional update to blank |
| Mixed time zones | A | trailing tokens: 2+ distinct, or stamped mixed with bare | "ship_time mixes PST 2,310, EST 1,904, none 840." | retype to one zone; bare rows assume a stated zone |
| Lost zeros, squashed numbers | A, R | length histogram (≥90% one length, rest shorter); `^\d(\.\d+)?E\+\d+$` | "zip: 212 values lost leading zeros." / "tracking_no was squashed by Excel (1.23E+11). Don't join on it." | formula `lpad(zip,5,'0')` / none |
| Empty/constant columns | N | `count(DISTINCT v) ≤ 1` | "currency is USD on every row." | remove columns (step to add) |

### Join preview

One query on text keys, a `FULL JOIN` of per-key counts (20 ms on 2M x 350k rows; ran):
- "orders: one row per order_id? No, 96 repeat." Kind: adds no rows / adds rows / **multiplies rows** (red; offers "summarize the right side to one row per key first").
- "Rows 2,000,000 -> 2,000,212. 92.1% of rows found a partner (87.4% of units). 310 blank keys never match."
- Conservation: each left measure summed before vs after; any difference is red.
- Keys are always compared as text: DuckDB evaluates `'00123' = 123` as numbers (true), then the join dies on one 'N/A' key (ran).
- "Would match if": match rate per rung: as is; trim + case; drop punctuation; drop leading zeros; drop trailing `.0`. The first rung reaching 99% is preselected, stored on the join, logged.
- Unmatched: top 20 keys by measure with the nearest partner (`jaro_winkler_similarity ≥ 0.9`; 700M pairs took 1.9 s, so cap at 200 keys; ran).
- The card stays live: "match rate fell to 71%".

### DuckDB (behaviours quoted were run)

- One process, one connection, a cursor per request, one writer lock: two writers replacing a table produced 15,000 "Catalog write-write conflict" errors in 4 s; readers had none. A second process cannot open the file even read-only: one uvicorn worker.
- At connect: `ieee_floating_point_ops=false` (default: 1/0 = infinity, and one NaN makes `sum` NaN) plus `NULLIF(d,0)`; `autoinstall_known_extensions=false`, `autoload_known_extensions=false` (built in: icu, json, parquet; not: excel, encodings, fts); `TimeZone='UTC'`.
- No statement timeout: a watchdog calls `cursor.interrupt()` (0.5 s, cursor reusable); it also cancels superseded queries.
- Paging: always `ORDER BY <sort>, _rid`; without the tiebreak one sorted page query gave 6 different pages in 6 runs.
- `1.5` is DECIMAL, BIGINT times 1.1 comes back as Python `Decimal`, DECIMAL/BIGINT overflow throws: cast formula inputs to DOUBLE. `NOT EXISTS`, never `NOT IN`.
- Rebuild: `DESCRIBE <sql>` on the node and its descendants (binds without running), then `BEGIN; CREATE OR REPLACE TABLE ...; COMMIT` (readers saw old tables until commit). A runtime error aborts: ROLLBACK, nothing changed. Bind errors do not abort, hence the dry run; no savepoints. Descendants failing it keep their old table, marked "needs fixing".
- 2M rows x 20 columns, file-backed, 4 threads: 0.5 s per node. Interrupt a rebuild when a newer change lands.
- Startup self-test runs every SQL function the app uses.

### Persistence

- Case folder: `originals/`, `landing/<sha>.parquet` (all-text rows + `_rid`; 2M rows = 157 MB, read back in 0.5 s; ran), `case.json`, `history/`, and the DuckDB file as a cache: missing or corrupt means rebuild. Keep the named volume `compose.yaml` uses; a Mac folder mount is assumed slow (untested).
- JSON: temp file in the same folder, fsync, `os.replace`; one `.bak`; a revision number so a stale tab gets "This case changed elsewhere. Reload".
- Undo: one recipe snapshot per action in `history/` (cap 200); survives restart.

### Row ids and hand edits

- Source `_rid` = position in the original; the UI shows the real Excel row. Steps never renumber. Join: `left:right`; append: `input:_rid`; unpivot: `_rid:column`; group: the group values; SQL node: no cell edits.
- Edit = `{rid, key values, column, old, new}`, applied by ONE left join: `SELECT t.* REPLACE (CASE WHEN e.has_site THEN e.site ELSE t.site END AS site) FROM t LEFT JOIN edits_wide e ON e._rid = t._rid` (ran). Consecutive edits fold into "Edited 37 cells by hand".
- Upstream changed: row gone, the edit is parked and returns with the row; value underneath differs from `old`, it is not applied: "Needs a look: you changed 'UPSN' to 'UPS', the cell now says 'FDX'".
- Dedupe keeps the lowest `_rid`. Types are frozen in the recipe, never re-inferred.

### Limits

Upload 500 MB; over 200 columns the grid shows 60 plus a picker; cells over 32,767 chars display truncated; any query past 15 s: "Still working. Cancel?"

## 3. Pitfalls and mitigations

1. **Wrong header guess unnoticed.** Receipt prints "Header = row 4: Order ID, Site, ..."; red when header cells look like numbers.
2. **Auto-fixing away the planted trap.** Only four things happen unasked: drop blank rows/columns, tidy spaces, set types, remove a doubly confirmed totals row. Each is a visible, undoable step.
3. **Unfinished last month read as a decline.** Coverage chip on every trend using that date.
4. **Percent arrives three ways** (0.945, '94.5%', 94.5). Stored as a fraction; the mixed-scale check catches the rest.
5. **Fix on the wrong node.** Fixes attach to the earliest node owning the column.

## 4. Cut list

- **Sort as a recipe step**: a view setting; it changes no data and order does not survive joins.
- **`charset-normalizer` as the decider, DuckDB CSV auto-detect, `read_xlsx`, the `excel`/`encodings` extensions**: silent mis-reads, offline risk.
- **DECIMAL money, TIMESTAMPTZ columns**: overflow, `Decimal`/`pytz` surprises.
- **Sampling for checks**: full scans are fast; sampled numbers do not repeat.
- **Incremental updates, table version caches**: rebuild.
- **z-scores, clustering models, phonetic matching**: indefensible in Q&A.
- **Multi-table sheet splitting, PDF/JSON input.**