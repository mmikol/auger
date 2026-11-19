# Settings

Auger reads its settings from `AUGER_*` environment variables once, when it starts (`app/config.py`). Write them in
the settings file `auger.env` (next section) or set them in the shell; change one, then start Auger again
(`./auger up` or `./auger local`). `./auger settings` prints what is in force; so does Settings (the gear on the start
page).

Until 2026-11-18 the app was called Crossdock and every setting was `CROSSDOCK_<NAME>`. The old names are still read:
`AUGER_<NAME>` first, then `CROSSDOCK_<NAME>`, so the new name wins when both are set. When any `CROSSDOCK_*` variable is
set, the app and the launcher print one line at start that lists the old names in use and their new forms
(`app/setting_names.py`). A script.py downloaded since then reads only the new names.

- A value that is not a number, or is outside its range, stops the start with a message that names the setting; nothing
  is clamped quietly.
- A message that reports a limit names the number and the setting, for example "That took longer than 60 seconds
  (AUGER_BUILD_SECONDS)."
- Where a limit cuts what is shown, the page says so in a short note ("First 1,000 of 5,230 cells
  (AUGER_JSON_SAMPLE_CELLS)").
- `GET /api/settings` lists every limit with its value; the page reads the ones marked "the page reads it too"
  (`app/static/js/limits.js`).

## The settings file

`auger.env`, in the project folder (another file: `AUGER_ENV_FILE`, set in the shell). Copy `auger.env.example`, which
lists every setting below commented out with its default and a short label, to `auger.env` and remove the `#` before
the settings you change. The file is yours: it is left out of git (`.gitignore`) and of the image (`.dockerignore`).

- One `NAME=value` per line; `#` starts a comment line; `export NAME=value`, `"value"`, `'value'` and a comment after
  a value (`NAME=value   # why`) are read too. A value is taken as written: nothing in it is expanded.
- A variable set in the shell wins over the file (`AUGER_PAGE_ROWS=500 ./auger up`); one set to nothing does not.
- `./auger` reads the file for every command but `test` (the tests run with the defaults). A line that is not
  `NAME=value`, or a name that is no setting (a typo), is said in one line with its line number; `up` and `local` stop
  on it, the other commands go on.
- Where each value came from: `default`, `auger.env`, `shell`, `derived` (worked out by `./auger up`, see Container),
  `compose.yaml` (the container's own folder and port), or `environment` (the app was started without the launcher).
  `./auger settings` prints every setting with its source and value, and the Colima VM's size; it changes nothing.
  Settings, the gear on the start page, shows the same from `GET /api/settings` (`"table"`: setting, value, source,
  default).
- `./auger up` hands compose a copy of the file with the shell's values on top (compose.yaml `env_file`, named by
  `AUGER_ENV_FILE`) and removes the copy once the container has started. `docker compose up` run by hand reads
  `auger.env` itself (the shell then does not win, and nothing is derived).

## Container

`./auger up` gives the container a memory and CPU limit (compose `mem_limit`, `cpus`):

| setting | default | what it is |
|---|---|---|
| `AUGER_CONTAINER_MEMORY` | 3/4 of the Colima VM's memory | the container's memory, as compose writes it (`4g`, `4608m`, `4.5GiB`); at least `512m` |
| `AUGER_CONTAINER_CPUS` | the Colima VM's CPUs | the container's CPUs (`2`, `1.5`) |

- The VM's size is read with `colima list --json` (a running profile, `default` first; a stopped one sizes nothing,
  `./auger settings` names it as stopped). A limit larger than the VM
  stops `./auger up` with one line that names the setting and the command that gives the VM more:
  `colima stop; colima start --memory N --cpu N` (memory in GiB). Without Colima (another Docker) the container gets
  no limit unless these are set.
- When `AUGER_MEMORY` is not set, DuckDB gets half the container's memory (`AUGER_MEMORY` = container MiB / 2, as
  `2304MiB`); when `AUGER_PY_MB` is not set, one run of Python gets a third (`AUGER_PY_MB` = container MiB / 3). The
  rest is the app's own. A VM of 6 GiB: container 4,608 MiB, DuckDB 2,304 MiB, Python 1,536 MB. Both say `derived`.
  `./auger local` has no container: there they keep the defaults of the table below.
- `AUGER_WORDS` and `AUGER_UNITS` name files of this computer; the container sees only the data folder, so `./auger
  up` hands them over as `/data/...` when they lie inside it and refuses them in one line when they do not.

## Where things are and how much the app may use

| setting | default | what it is |
|---|---|---|
| `AUGER_DATA` | `./data` (`/data` in the container) | the folder that holds the EDAs |
| `AUGER_PORT` | 8321 | the port the page is served on (this computer only) |
| `AUGER_THREADS` | the smaller of 4 and the number of cores (1 to 64) | threads DuckDB uses for each open EDA |
| `AUGER_MEMORY` | 2GB (`./auger up`: half the container's memory) | memory DuckDB may use for each open EDA, as DuckDB writes it (800MB, 2GB) |
| `AUGER_MAX_UPLOAD_MB` | 200 (1 to 4,096) | megabytes one file may have |
| `AUGER_PY_SECONDS` | 60 (1 to 3,600) | seconds one run of Python code may take |
| `AUGER_PY_MB` | 2048 (64 to 1,048,576; `./auger up`: a third of the container's memory) | megabytes one run of Python code may hold; a downloaded script.py holds itself to it as well |
| `AUGER_FILES` | the script's folder | where a downloaded script.py finds the files it reads (read by the script, not the app) |
| `AUGER_WORDS` | none | a JSON file of your own words (yes / no, blanks, totals labels, months, ordinal endings such as "st", numeric date forms such as "%Y年%m月%d日", alphabets that help tell a file's code page as `"letters": ["ëçħ"]` ...) added to `app/locale_words.py` (keys: SPEC 30, 48 and 49) |
| `AUGER_UNITS` | none | a JSON file of more units for Standardize units, added to `app/units.py` |
| `AUGER_CODE_PAGES` | Windows-1252, -1250, -1251, -1253 to -1258, cp874, GB18030, Big5 (cp950), Shift_JIS (cp932), EUC-KR (cp949), EUC-JP, KOI8-R, KOI8-U, ISO-8859-2, -5, -7, -9, -8, -6, -13, -4, -10, -15, -16, -3, -14, -11, -1, Mac Roman | the code pages a text file that is not UTF-8 (nor UTF-16 / UTF-32) may be in, best first, as names Python knows separated by commas (`windows-1250, iso-8859-2, koi8-r, gbk`); the one that reads the file best is used and named in one import note, and the import settings offer them all (`app/code_pages.py`, SPEC 49). A name Python does not know stops the start. |
| `AUGER_NO_OPEN` | none | `1`: `./auger up` does not open the browser |
| `AUGER_ENV_FILE` | `auger.env` | the settings file `./auger` reads; set in the shell only |

A downloaded script.py uses the `AUGER_PY_MB` and `AUGER_THREADS` (at most 2) the app had when it was written;
set those variables when you run the script to give it more or less. DuckDB inside it gets three quarters of the memory,
and the script stops itself (exit code 3) once it holds more than all of it.

## Memory: what AUGER_MEMORY covers and what it does not

Measured on a Mac (agent memory, 2026-11-18) with the blind battery's file of 3,000 columns x 60 rows, AUGER_MEMORY=1GB,
AUGER_THREADS=2, through its 12 stages (import, filter, computed column, group by, pivot, join, union, export, a code
run of a step in pandas and in SQL). "Resident" is the process's highest resident size (`ru_maxrss`).

**Covered.** `AUGER_MEMORY` is DuckDB's buffer pool for one open EDA: the tables it keeps and what a query sorts,
groups or joins; that part spills to the EDA's `tmp` folder when it does not fit. A query that needs more than the pool
stops with "It needs more memory than the 1GB Auger may use (AUGER_MEMORY)". Each open EDA has a pool of its own, and
`AUGER_OPEN_EDAS` (3) bounds how many are open at once.

**Counted but not movable until written.** A table DuckDB has just made stays in memory until it is written into
`db.duckdb` (a checkpoint), and DuckDB cannot move it out to make room. DuckDB writes on its own only once its log
passes 16 MB, which a table of few rows and many columns never does: a table of 3,000 columns holds 72 MB that DuckDB
counts (and about 4 times as much that it does not: 906 MB of the process before the write, 253 MB after). Auger now
writes such tables once they hold `AUGER_UNWRITTEN_MB` (64); written, the same table holds 11 MB and can be moved out.
After the 12 stages DuckDB counted 609 MB before (the code runs then failed for memory), 90 MB now (they pass).

**Not covered: working memory of one statement over very wide rows.** DuckDB sets aside memory per column and per
thread for each operator, so a statement over thousands of columns needs hundreds of MB however few its rows are
(3,000 columns, measured alone): the first rows of a step's SQL by top-n 1.2 GB, by a sorted stream 466 MB (what
building the step itself takes, so a code run uses that), 50 rows read by their position 71 MB. The first write of a
table of 3,000 columns took 393 MB more. What Auger does about it: code runs read their first rows by position or
from a sorted stream and never copy the answer; Stats and the Describe table read a part of `AUGER_PROFILE_COLUMNS`
columns at a time (1,000 columns: refused before for DuckDB's expression depth, 0.7 s now; 3,000 columns: 3.4 s); and
counts are written as `count(CASE ...)`, not `count(*) FILTER (...)`, because DuckDB gave every FILTER a chunk of all
the statement's inputs, which grew with the square of the columns: a correlation matrix of 30 columns took 7.1 GB
(155 MB now), counts over 1,000 columns 2.9 GB (42 MB), the totals-row check of an 800-column import 795 MB (110 MB),
a Pivot into 240 columns 2.3 GB (25 MB), a Transpose of 200 rows 1.6 GB (38 MB).

**Not covered: Python.** The app itself holds about 170 MB once started. Working out the types of 3,000 columns
held 364 MB of SQL text at its peak, 23 MB now. Each Python run is a process of its own held to `AUGER_PY_MB`; its
input reaches it in batches of `AUGER_BATCH_CELLS` cells (the rows of a wide table no longer come 50,000 at a time). A
workbook sheet is read whole by python-calamine: a sheet whose used range reaches column XFD and row 3,000 takes about
1.6 GB while it is read, because every cell of that range is held.

**Not covered: memory the allocator keeps.** Memory DuckDB gives back stays with the process until the system takes
it: on a Mac the resident size stays at its highest point, so after the 12 stages the app showed 2.35 GB resident (2.86
GB before) while DuckDB held 90 MB; closing the EDA brought its footprint from 1.3 GB down to 0.3 GB. On Linux (the
container) DuckDB uses its own allocator (jemalloc), which hands memory back after a while; that was not measured here.

**script.py.** A downloaded script reads its files a chunk of 65,536 rows at a time into Arrow, no longer every row as
Python text: a CSV of two columns peaked at 452 MB (1,000,000 rows) and 1,154 MB (3,000,000 rows) before, 337 MB and
786 MB now, with the same out.csv. Most of what is left is Cast type turning each cell into a number in Python.

## Limits

<!-- limits:begin (tools/settings_doc.py --write) -->
| setting | default | range | unit | what it bounds |
|---|---|---|---|---|
| `AUGER_BUILD_SECONDS` | 60 | 1 to 3,600 | seconds | one build of a table (a step, a join, a group by) before it is stopped |
| `AUGER_TABLES_KEPT` | 60 | 2 to 10,000 | tables | built tables kept per EDA; the least recently used are dropped and built again when needed |
| `AUGER_READ_SECONDS` | 30 | 1 to 3,600 | seconds | one read (rows, values, profile, charts, SQL, join preview, checks) before it is stopped |
| `AUGER_PREVIEW_ROWS` | 20 | 1 to 1,000 | rows | rows a step's preview shows (the page reads it too) |
| `AUGER_PREVIEW_EXAMPLES` | 5 | 1 to 100 | examples | before / after examples a step's preview gives |
| `AUGER_PREVIEW_POOL` | 1,000 | 10 to 1,000,000 | cells | changed cells per column a preview draws its examples from |
| `AUGER_PAGE_ROWS` | 200 | 1 to 100,000 | rows | rows in one page of the table when the page does not ask for a number (the page reads it too) |
| `AUGER_PAGE_MAX` | 1,000 | 1 to 100,000 | rows | most rows one page of the table returns (the page reads it too) |
| `AUGER_BUILD_WAIT_SECONDS` | 0.4 | 0 to 60 | seconds | how long a change waits for its builds before it answers; the rest shows as building |
| `AUGER_SEARCH_VALUES_MAX` | 3,000 | 10 to 1,000,000 | values | a column with more different values is not searched by Find value |
| `AUGER_SEARCH_SAMPLE_ROWS` | 20,000 | 100 to 10,000,000 | rows | rows read first to tell such columns apart |
| `AUGER_SEARCH_HITS` | 8 | 1 to 1,000 | hits | hits Find value lists when the page does not ask for a number |
| `AUGER_SEARCH_HITS_MAX` | 50 | 1 to 10,000 | hits | most hits Find value lists |
| `AUGER_SEARCH_MIN_CHARS` | 2 | 1 to 20 | characters | characters typed before Find value searches (the page reads it too) |
| `AUGER_VALUES_LISTED` | 200 | 1 to 100,000 | values | values a column's value list (Is in, Not in, the value map) asks for (the page reads it too) |
| `AUGER_VALUES_MAX` | 10,000 | 1 to 1,000,000 | values | most values one value list returns |
| `AUGER_CHART_CATEGORIES` | 50 | 2 to 10,000 | values | values along a chart's axis when the chart names no number; the rest are one bar Other |
| `AUGER_CHART_TOP_MAX` | 200 | 2 to 10,000 | values | most values along a chart's axis (the page reads it too) |
| `AUGER_CHART_BUCKETS` | 400 | 2 to 100,000 | buckets | time buckets or ranges along an axis |
| `AUGER_CHART_SERIES` | 8 | 2 to 100 | series | series of a split chart, Other included; above 8 the page's colours repeat (the page reads it too) |
| `AUGER_CHART_GRID` | 40 | 2 to 1,000 | rows | rows of a heat map, columns of a chart table |
| `AUGER_CHART_MEASURES` | 6 | 1 to 100 | measures | measures one chart shows (the page reads it too) |
| `AUGER_CHART_POINTS` | 2,000 | 10 to 1,000,000 | points | points of a scatter chart; more rows are sampled |
| `AUGER_HIST_BINS` | 20 | 2 to 10,000 | bins | bins of a histogram when it names no number (the page reads it too) |
| `AUGER_HIST_BINS_MAX` | 200 | 2 to 10,000 | bins | most bins of a histogram (the page reads it too) |
| `AUGER_TABLE_VIEW_ROWS` | 20 | 1 to 10,000 | rows | rows a Table view shows when it names no number (the page reads it too) |
| `AUGER_TABLE_VIEW_ROWS_MAX` | 200 | 1 to 10,000 | rows | most rows a Table view shows (the page reads it too) |
| `AUGER_PIVOT_ROWS` | 200 | 1 to 100,000 | rows | rows a Pivot view reads when it names no number |
| `AUGER_PIVOT_ROWS_MAX` | 1,000 | 1 to 100,000 | rows | most rows a Pivot view shows (the page reads it too) |
| `AUGER_HEADER_BARS` | 12 | 2 to 100 | bars | bars of the small chart in a column header (the page reads it too) |
| `AUGER_HEADER_TOP` | 5 | 1 to 100 | values | most common values the small chart of a text column shows; the rest are one bar (the page reads it too) |
| `AUGER_PICKER_OPTIONS` | 200 | 10 to 100,000 | options | options a picker lists before it asks for typing (the page reads it too) |
| `AUGER_PASTE_CELLS` | 5,000 | 1 to 1,000,000 | cells | cells one paste into the table may change (the page reads it too) |
| `AUGER_PIVOT_VALUES` | 60 | 1 to 10,000 | values | different values a Pivot turns into columns |
| `AUGER_PIVOT_COLUMNS` | 240 | 1 to 100,000 | columns | columns a Pivot may make (values x measures) |
| `AUGER_CROSS_JOIN_ROWS` | 5,000,000 | 1 to 10,000,000,000 | rows | rows a Cross join may make |
| `AUGER_JOIN_PREVIEW_CELLS` | 1,000,000 | 1,000 to 1,000,000,000 | cells | cells of a big table a join preview first compares |
| `AUGER_JOIN_SUGGEST_SECONDS` | 0.5 | 0 to 60 | seconds | how long one call for suggested joins keeps starting on pairs of tables |
| `AUGER_JOIN_PAIR_SECONDS` | 2 | 0.1 to 600 | seconds | a pair of tables slower than this to compare is not suggested |
| `AUGER_JOIN_SUGGESTIONS` | 6 | 0 to 1,000 | links | suggested joins drawn at once |
| `AUGER_SEQUENCE_ROWS` | 1,000,000 | 1 to 1,000,000,000 | rows | rows a sequence of numbers or dates may have |
| `AUGER_TYPED_ROWS` | 5,000 | 1 to 1,000,000 | rows | rows typed by hand in one step |
| `AUGER_GAPS_ROWS` | 200,000 | 1 to 1,000,000,000 | rows | rows a Group by with its empty groups may have |
| `AUGER_JSON_SAMPLE_CELLS` | 1,000 | 1 to 10,000,000 | cells | filled cells read to list the keys of a JSON column |
| `AUGER_JSON_KEYS` | 500 | 1 to 100,000 | keys | keys of a JSON column listed |
| `AUGER_JSON_LIST_POSITIONS` | 20 | 1 to 10,000 | positions | positions of a JSON list listed |
| `AUGER_TRANSPOSE_ROWS` | 200 | 1 to 100,000 | rows | rows a table may have to be transposed |
| `AUGER_CORRELATE_COLUMNS` | 30 | 2 to 1,000 | columns | number columns compared pair by pair |
| `AUGER_CASE_WHEN_MAX` | 50 | 1 to 10,000 | conditions | conditions of one Case when step |
| `AUGER_PAD_MAX` | 200 | 1 to 100,000 | characters | length text may be padded to |
| `AUGER_PLACES_MAX` | 12 | 1 to 38 | places | decimal places of Round and of number formats |
| `AUGER_TEXT_LENGTH_MAX` | 1,000,000 | 1 to 1,000,000,000 | characters | length of text a step may make |
| `AUGER_CODE_CHARS` | 200,000 | 100 to 100,000,000 | characters | code typed into one node (the app's own generated code is never refused) |
| `AUGER_CODE_RUN_ROWS` | 50 | 1 to 100,000 | rows | rows a trial run of code hands back when the page does not ask for a number |
| `AUGER_CODE_RUN_ROWS_MAX` | 500 | 1 to 100,000 | rows | most rows a trial run of code hands back |
| `AUGER_PY_RUNS_KEPT` | 40 | 1 to 100,000 | runs | stored runs of Python code per EDA; the least recently used are run again when needed |
| `AUGER_PY_FAILURES_KEPT` | 200 | 1 to 100,000 | runs | failed runs remembered so they are not tried again |
| `AUGER_PY_PRINTED_LINES` | 200 | 1 to 100,000 | lines | lines of print() output kept per run |
| `AUGER_PY_PRINTED_WIDTH` | 2,000 | 10 to 1,000,000 | characters | characters kept of one printed line |
| `AUGER_SCRIPT_SAMPLE_ROWS` | 100,000 | 100 to 1,000,000,000 | rows | rows of a file the check of a script's reading code runs on |
| `AUGER_SQL_ROWS` | 200 | 1 to 100,000 | rows | rows the SQL console shows when it does not ask for a number (the page reads it too) |
| `AUGER_SQL_ROWS_MAX` | 1,000 | 1 to 100,000 | rows | most rows the SQL console shows |
| `AUGER_EXPORT_SECONDS` | 120 | 1 to 36,000 | seconds | one statement of an export before it is stopped |
| `AUGER_UNDO_STEPS` | 100 | 1 to 100,000 | steps | undo steps kept per EDA |
| `AUGER_UNDO_MB` | 20 | 1 to 100,000 | MB | memory the undo steps of one EDA may hold |
| `AUGER_NAME_EDA_CHARS` | 80 | 10 to 10,000 | characters | an EDA's name (the page reads it too) |
| `AUGER_NAME_TABLE_CHARS` | 60 | 10 to 10,000 | characters | a table's or a step's name (the page reads it too) |
| `AUGER_NAME_VALUE_CHARS` | 40 | 10 to 10,000 | characters | the name of a named value or a saved formula (the page reads it too) |
| `AUGER_OPEN_EDAS` | 3 | 1 to 1,000 | EDAs | EDAs whose database is kept open at once; others reopen when used |
| `AUGER_ZIP_ENTRIES` | 5,000 | 1 to 10,000,000 | entries | entries of an EDA file (.zip) that is imported |
| `AUGER_ZIP_FACTOR` | 20 | 1 to 10,000 | times | an imported EDA may unpack to this many times AUGER_MAX_UPLOAD_MB |
| `AUGER_SAVED_STEPS` | 100 | 1 to 100,000 | steps | steps copied or saved at once |
| `AUGER_CHECKS_MAX` | 50 | 1 to 100,000 | checks | checks on one table |
| `AUGER_VALUE_LIST_MAX` | 1,000 | 1 to 1,000,000 | values | values of one named list |
| `AUGER_FORMULA_ARGS` | 10 | 1 to 1,000 | arguments | arguments of one saved formula |
| `AUGER_PROFILE_TOP` | 8 | 1 to 1,000 | values | most common values a column's profile lists |
| `AUGER_PROFILE_BINS` | 12 | 2 to 1,000 | bars | bars of a number column's profile |
| `AUGER_PROFILE_DATE_BUCKETS` | 24 | 2 to 1,000 | bars | bars of a date column's profile |
| `AUGER_PROFILE_BINS_MAX` | 50 | 2 to 10,000 | ranges | most ranges a column is cut into |
| `AUGER_PROFILE_COLUMNS` | 50 | 1 to 10,000 | columns | columns read in one query of a profile, of Stats and the Describe table, and of the check of a script's reading code |
| `AUGER_FILE_COLUMNS` | 2,000 | 1 to 100,000 | columns | columns one row of a text file may have; a wider row is not loaded and is listed in the receipt |
| `AUGER_LINE_CHARS` | 8,000,000 | 1,000 to 1,000,000,000 | characters | characters of one line of a text file; a longer line is not loaded and is listed in the receipt |
| `AUGER_RECORD_CHARS` | 4,000,000 | 1,000 to 1,000,000,000 | characters | characters of one row whose quoted cells run over several lines |
| `AUGER_SNIFF_LINES` | 200 | 2 to 1,000,000 | lines | lines of a text file that decide its delimiter |
| `AUGER_LAYOUT_ROWS` | 250 | 10 to 1,000,000 | rows | rows read from the top of a table to find its header, title lines and merged cells |
| `AUGER_HEADER_ROWS` | 50 | 1 to 100,000 | rows | rows from the top that may hold the column names |
| `AUGER_SHEET_BLOCKS` | 50 | 1 to 100,000 | blocks | blocks of rows one sheet is cut into at gaps of blank rows; with more gaps it is read as one block |
| `AUGER_TOTALS_COLUMNS` | 40 | 1 to 100,000 | columns | number columns added up to confirm a totals row |
| `AUGER_TYPES_SECONDS` | 60 | 1 to 3,600 | seconds | working out the types of one table's columns before the table is added as text |
| `AUGER_RAW_ROWS_MAX` | 1,000 | 1 to 1,000,000 | rows | rows of a file the import settings show from either end |
| `AUGER_FILE_NAME_CHARS` | 200 | 20 to 10,000 | characters | characters kept of a file's name |
| `AUGER_TYPE_FIT_PERCENT` | 95 | 50 to 100 | percent | share of a column's filled cells that must read as a type for the column to get it |
| `AUGER_TYPE_HINT_PERCENT` | 60 | 1 to 100 | percent | share above which a column that stays text is noted as mostly a type |
| `AUGER_TYPE_SHAPES` | 2,000 | 10 to 1,000,000 | shapes | different shapes (digits as 9) of one column's values looked at to propose its type |
| `AUGER_TYPE_CELL_BYTES` | 80 | 16 to 10,000 | bytes | a longer cell is neither a number nor a date |
| `AUGER_ID_LENGTH` | 6 | 2 to 100 | characters | an identifier found by its values alone has this many characters or more, all of one length |
| `AUGER_ID_DISTINCT_PERCENT` | 90 | 1 to 100 | percent | share of an identifier's values (found by its values alone) that are different |
| `AUGER_ID_MIN_VALUES` | 20 | 1 to 1,000,000 | cells | filled cells a column needs before its values alone make it an identifier |
| `AUGER_ID_DIGITS` | 16 | 2 to 100 | digits | digits from which a whole number is kept as text (a number keeps 15 exactly) |
| `AUGER_DATE_FORMATS_MAX` | 60 | 1 to 10,000 | formats | date formats one column may be read with |
| `AUGER_SERIAL_FIRST_YEAR` | 1,990 | 1,900 to 2,100 | year | first year whose spreadsheet day numbers (46096 = 2026-03-15) a date column is taken to hold |
| `AUGER_SERIAL_LAST_YEAR` | 2,050 | 1,900 to 2,100 | year | last such year |
| `AUGER_UNIT_MAP_MAX` | 500 | 1 to 100,000 | spellings | spellings the unit map of one Standardize units step may list |
| `AUGER_UNIT_SPELLINGS` | 200 | 1 to 100,000 | spellings | different unit spellings of a column the Standardize units form lists, most common first |
| `AUGER_UNIT_MENU_PERCENT` | 50 | 1 to 100 | percent | share of a text column's filled cells that must read as a number and a known unit for its menu to offer Standardize units |
| `AUGER_PICK_CELLS` | 10,000 | 1 to 1,000,000 | cells | cells of the table below one pick (click, Shift+click, drag) may hold for Keep / Remove (the page reads it too) |
| `AUGER_TRASH_DAYS` | 30 | 1 to 36,500 | days | days a deleted EDA stays in the trash (Deleted on the start page) before it is removed for good (the page reads it too) |
| `AUGER_CANVAS_PX` | 100,000 | 1,000 to 10,000,000 | px | how far from the start of the canvas a node can be dragged (Flow and Map, Horizontal) (the page reads it too) |
| `AUGER_METRIC_CARDS` | 20 | 1 to 1,000 | metrics | metrics one Metric view shows, each a card (the page reads it too) |
| `AUGER_UNWRITTEN_MB` | 64 | 1 to 1,048,576 | MB | tables DuckDB holds in memory only, not yet written into db.duckdb, before Auger writes them there (they cannot be moved out of memory until then) |
| `AUGER_BATCH_CELLS` | 2,000,000 | 1,000 to 1,000,000,000 | cells | cells of one batch of rows handed between DuckDB and Python (a Python run's input) |
| `AUGER_ID_FILL_PERCENT` | 50 | 1 to 100 | percent | repeating whole numbers under a name that reads as an identifier are quantities when they run from single digits up and their different values are fewer than this share of the whole numbers from the smallest to the largest |
| `AUGER_CODE_PAGE_SAMPLE_KB` | 16 | 1 to 1,000,000 | KB | kilobytes of the lines holding bytes beyond ASCII read to tell the code page of a text file that is not UTF-8 |
| `AUGER_CODE_PAGE_ODD_WEIGHT` | 4 | 0 to 1,000 | times | how much more an odd character (an undecodable byte, a sign inside a word, two scripts in one word) counts against a code page than a letter no language of the text uses |
| `AUGER_CODE_PAGE_ORDER_WEIGHT` | 0.05 | 0 to 100 | points | how much the order of AUGER_CODE_PAGES counts between two code pages that read alike |
| `AUGER_HEADER_REPEATS_MAX` | 10,000 | 1 to 10,000,000 | rows | rows repeating the header removed from one table's data; more stay as data and the import says so |
<!-- limits:end -->
