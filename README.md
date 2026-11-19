# Auger

A data workbench for one person on this Mac: drop in files, apply operations, look at the rows as charts
and tables. One Docker container, nothing sent anywhere, no internet needed after the first start. It does
no analysis of its own: no suggestions, no findings.

```
./auger up      # builds if needed, starts, opens http://localhost:8321 (the first build needs internet)
./auger down    # stops; your EDAs stay in ./data
```

Also: `status`, `check` (self-check, about a second, touches none of your EDAs), `settings` (every setting,
its value and where it came from), `backup`, `logs`, `local` (no Docker), `test`. `./crossdock` runs `./auger` under the app's name before the rename (Crossdock); settings
named `CROSSDOCK_*` are still read, and Auger names them once at start.

## One screen per EDA

The start page lists your EDAs (`New EDA`, `Import`, open, rename, duplicate, export as `.auger.zip`,
delete). Tick several (or `Cmd+A`) to duplicate or delete them at once; a deleted EDA goes to **Deleted**,
with Undo and Restore, and is removed for good after 30 days (`AUGER_TRASH_DAYS`). Auger ships no data:
every EDA starts from your own files. An EDA's
tables are on the left (`T` hides them); the open table's pipeline is in the middle; the **dock at the
bottom** is always there: its **Table** tab shows the rows as they leave the selected node, its **Code** tab
that node's code. The bar switches between two views of the same pipeline, each laid out **Vertical** or
**Horizontal** (Flow opens vertical, Map horizontal; the choice is kept per view):

- **Flow** (point and click): the file, every operation, chart or view as a node, and End. Vertical is a
  fixed column of cards whose forms and views open in place; Horizontal is a graph whose nodes you can
  drag (**Auto arrange** or `L` puts them back). Joins and unions show the tables they read. `+` on a link
  (or `/`, `A`) opens the add menu; type to find an operation. Double-click a node's title (or `F2`) to name it.
- **Map** (code): the same graph with every node an editable cell in **pandas** or **SQL** (switch in the
  bar). Every code box, formula boxes too, is Monaco, the editor of VS Code (shipped with the app, offline:
  column names completed, find, multi-cursor). `Cmd+Enter` runs the cell on the rows before it and shows the result below, `Cmd+S` saves it. A
  saved cell is a pandas or SQL node in Flow with **Reset to form**. **Download .py** gives the pipeline as
  a pandas script, **Download .sql** as one DuckDB query (a .zip with Parquet copies when a file DuckDB
  cannot read offline, such as a workbook, is involved).

Filtering from the data (the filter button on a column header, its mini chart, picked cells, the cell
menu, Keep / Remove inside a chart or view) narrows only the table at the bottom and shows as chips;
**Save as step** turns the chips into one Filter node. Nothing is added to the pipeline until then.

Saved as it happens. `Cmd+Z` undo, `Shift+Cmd+Z` redo, `Cmd+K` any action, `?` the keys, `0` fits the graph.
Export (bar) saves the table as CSV or Excel; a chart saves as a PNG.

## Operations

The add menu groups them as below; typing also finds one by an older or another tool's name (Excel, SQL,
pandas). `docs/SPEC.md` 22.1 lists every option.

- **Show:** Chart, Histogram, Pivot table, Stats, Table, Checks, Note, Metric (one or more numbers as
  cards: an aggregation or a formula each).
- **Rows:** Insert rows, Delete rows, Filter, Deduplicate, Sort, Top N, Sample, Most frequent.
- **Columns:** Rename columns, Drop columns, Select columns, Reorder columns, Split column, Extract JSON,
  Concatenate, Substring, Contains, Length, Pad, Clean column names, Encode / decode, Text similarity,
  Format number.
- **Clean:** Cast type, Edit cells, Replace, Map values, Trim / case, Fill nulls, Standardize units (for
  example kg and lb in one column to one unit; also "Split value and unit").
- **Calculate:** Computed column, Update, Cumulative sum, Row number, Rolling window, Lag / Lead,
  Difference, Rank, Percent of total, Normalize, Flag outliers, Bin, Date part, Date difference, Date add,
  Format date, Convert time zone, Case when, Arithmetic, Random number, Round, Clip, Generate ID, Row-wise
  aggregate, Describe, Correlation matrix, Value counts.
- **Reshape:** Group by, Pivot, Unpivot, Transpose, Explode.
- **Combine:** Join (Inner, Left, Right, Full outer, Left anti, Left semi, Cross, As-of; picked from a row of
  Venn pictures), Map from table, Union, Generate series, Empty table, Branch.
- **Code:** Python, SQL (steps), Python table, SQL table.
- Aggregations: Count, Sum, Mean, Median, Min, Max, Count distinct, Percentile, Std dev, Variance, Mode, and
  more. Chart types: bar, stacked bar, line, area, scatter, histogram, box, pie, heat map.

## Files

CSV and other delimited text, Excel (`.xlsx .xlsm .xlsb .xls`), OpenDocument (`.ods`), Apple Numbers
(`.numbers`), JSON (`.json .jsonl .ndjson`), Parquet. Pasted cells become a table too. The files you add
are never changed; everything you do is a recipe applied to them.

A text file's encoding is read from its bytes: UTF-8, UTF-16, the Windows code pages 1250 to 1258 and 874,
GB18030, Big5, Shift_JIS, EUC-KR, EUC-JP, KOI8-R / -U, ISO-8859 and Mac Roman. The import names it when it
is not UTF-8 ("encoding Windows-1250"); **Encoding** in the import settings picks another. Digits of other
scripts (١٢٣, １２３, १२३), dates such as 2026年3月25日 or 2026-W11-3, and a header repeated inside the data
are read too.

## Where your work lives

`./data`, one folder per EDA under `data/cases`; deleted EDAs wait in `data/trash`. It survives `down`, `up`
and a rebuild. `./auger backup` (after `down`) copies everything to `backups/`; one EDA moves as a
`.auger.zip` from its menu. `AUGER_DATA=/some/folder ./auger up` keeps the data elsewhere (not in a
folder iCloud syncs).

## Settings and limits

Every limit is a setting read at start from a `AUGER_*` variable; a message that reports a limit names
the number and the setting. Write them in **`auger.env`** (copy `auger.env.example`, which lists every one
commented out with its default); a variable set in the shell wins over the file. `./auger settings` and
Settings (the gear on the start page) show what is in force and where each value came from.
**`docs/SETTINGS.md`** lists them all with their defaults and ranges. The container gets 3/4 of the Colima
VM's memory and all its CPUs (`AUGER_CONTAINER_MEMORY`, `AUGER_CONTAINER_CPUS`; `./auger up` refuses more than
the VM has); of that, DuckDB gets half (`AUGER_MEMORY`) and a Python cell a third (`AUGER_PY_MB`) unless set.
The others: 200 MB per file (`AUGER_MAX_UPLOAD_MB`), threads (`AUGER_THREADS`), a Python cell's 60 seconds
(`AUGER_PY_SECONDS`).
Words Auger recognises in cells (yes / no, blanks, totals, months, weekdays, currencies; 28 languages) can be extended
with a JSON file named by `AUGER_WORDS`, units with `AUGER_UNITS`.

Measured: a CSV of 1 million rows and 15 columns reads in about 2 seconds; a file of 2,000 columns imports
typed in about 10 seconds; an Excel file of 1 million rows takes 5 to 10 seconds and about 1 GB, and saving
it as Excel about 40 seconds, so save CSV. A graph of 200 nodes draws and drags at one frame per 17 ms.

## What is not verified

- A `.numbers` file saved by the Numbers app itself: only files written by the `numbers-parser` library were
  tested. Formula cells read as their values; durations arrive as text.
- Generated pandas equals the engine on every test table, with differences on edge inputs listed in
  `docs/SPEC.md` 33.3 (dates past 9999, 64-bit overflow, some JSON and regular expressions, the Turkish
  dotted I). Explode as JSON of a record holding a FLOAT, HUGEINT, INTERVAL, BLOB, TIME or map has no pandas
  form: its cell says so. In SQL, Random number, Sample and
  Generate ID (random) draw from the row's place and give other numbers than the form (SPEC 35.8).
- A rename of a column does not follow into code that names it (it does into a Metric view).
- A currency sign shows in the table and the charts when the cells of a column write one currency; cells
  only formatted as currency in Excel or Numbers do not give it, and a sign that is no ISO code (kr, zł) is
  placed where the browser's language puts the euro. A pivot's Copy and CSV take its first 1,000 rows and say so.
- Text files of 1 to 3 rows in Latin code pages that share most letters can be read in the wrong one
  (pick it under Encoding); Thai dates in the Buddhist era (2569) stay text.
- Only Chromium and Docker through Colima were tested; the page's number reading was tested in en-US,
  de-DE, fr-FR, en-IN, pt-BR, sv-SE, ja-JP, de-CH, ar-EG and hi-IN.
- Known gaps on unusual files: `.build/generality.md`, `.build/generality-blind.md`; no stage of either
  battery is marked xfail any more.

## Tests

`./auger test tests/qa` (safety, plain words, identity words, offline, tidiness), `tests/verification` (each
part against its description; `ui/` needs Chromium, `container/` Docker, and both say why when skipped),
`tests/validation` (numbers against answers worked out separately), and
`.venv/lib/python3.12/site-packages/playwright/driver/node --test tests/verification/js`.
`tests/verification/ui/test_journey.py` is the definition of done: the practice EDA from files to an answer in
Flow and Map, checked against `tests/fixtures/late_deliveries/truth.json`. That EDA is a test fixture only
(`tests/fixtures/practice.py` makes it through the API); the app has no sample data, and
`tests/qa/test_no_practice.py` fails if any of its names appears in the app. `tests/validation/generality/`
runs 29 made-up datasets of other domains, languages and shapes through every stage, and
`tests/validation/generality_blind/` 36 more written without reading the app (`GENERALITY_SLOW=1` adds one
of 2 million rows and makes the thin set 10 million). `docs/ARCHITECTURE.md` maps the code; `docs/SPEC.md`
is the contract (later sections win: 23 to 25 the frame, 27 to 42 the clean-up wave, 43 to 51 wave 16).
