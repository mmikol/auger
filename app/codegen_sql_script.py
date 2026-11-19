"""script.sql (.build/code-contract.md 1, SPEC 35): a table and every table its path goes through as one
DuckDB script, one WITH chain from the files of the EDA, and the SQL of a file's table in the Map view.

A file is read the way Auger read it, with DuckDB's own readers: read_csv (the delimiter, quoting and
encoding of the import, every cell as text), read_parquet and read_json (each value as the text a cell
would hold). The reading is checked once against the cells Auger holds (the first
AUGER_SCRIPT_SAMPLE_ROWS rows); a file DuckDB cannot read the same way (a workbook, a Numbers file,
pasted text, an encoding DuckDB does not know, lines Auger repaired) is read instead from a Parquet copy
Auger writes into the .zip it gives with the script (app/sqlbundle.py), and the script says so where it does.

    source_cell(case, cur, node, said) -> (code, how)     the SQL of a file's table before its steps
    script(case, nid) -> str                              script.sql
    bundle(case, nid) -> (script.sql, copies)             and the Parquet copies it reads (app/sqlbundle.py writes them)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import duckdb

from app import arrange, engine, functions, nodes, pyrun, readers, sqlstep, steps
from app.case import Case
from app.config import limit_said, limits, settings
from app.errors import UserError
from app.ops_base import StepCtx
from app.sqlutil import ORD, RID, lit, qi, time_limit

_IN = " " * 4
_RUNS_MAX = 200  # gaps in the numbering of a file's rows written out in the script (blank lines); more: read from the export
_ENCODINGS = {None: None, "UTF-8": None, "UTF-16 LE": "utf-16", "UTF-16 BE": "utf-16", "Windows-1252": "latin-1"}


def _chars(text: str) -> str:
    """SQL for a text of characters, the ones that cannot be seen written as chr(n)."""
    plain = "".join(char for char in text if char.isprintable() and char not in "'\\" and ord(char) < 128)
    other = [char for char in text if char not in plain]
    return " || ".join([lit(plain), *(f"chr({ord(char)})" for char in other)])


def _blank_row(names: list[str]) -> str:
    """SQL that is true for a row whose cells hold nothing but blanks and rule characters (readers._NOTHING)."""
    joined = f"concat_ws('', {', '.join(names)})" if len(names) < 50 else "concat_ws('', *COLUMNS(*))"
    return f"trim(coalesce({joined}, ''), {_chars(readers._NOTHING)}) = ''"


class _NoRead(Exception):
    """A file this script cannot read as Auger did; the message says why, in a few words."""


def _shift(cur: duckdb.DuckDBPyConnection, raw: str) -> str:
    """SQL for the number of a row in the file (Auger's __rid) from its place `k` among the rows with
    content: k plus the blank lines above it."""
    runs = cur.execute(
        f"SELECT min(k), shift FROM (SELECT {RID} - row_number() OVER (ORDER BY {RID}) AS shift, row_number() OVER (ORDER BY {RID}) AS k FROM {raw}) "
        "GROUP BY shift ORDER BY 1"
    ).fetchall()
    if len(runs) > _RUNS_MAX:
        raise _NoRead("it has blank lines in more places than this script writes out")
    if len(runs) <= 1:
        return f"k + {runs[0][1] if runs else 0}"
    cases = " ".join(f"WHEN k >= {start} THEN {shift}" for start, shift in reversed(runs[1:]))
    return f"k + CASE {cases} ELSE {runs[0][1]} END"


def _cells_csv(cur: duckdb.DuckDBPyConnection, entry: dict, sheet: dict, raw: str, path: str) -> str:
    receipt = sheet.get("receipt") or {}
    if receipt.get("rejected_rows") or receipt.get("repaired_rows"):
        raise _NoRead("Auger left out or repaired some of its lines")
    encoding = receipt.get("encoding")
    if encoding not in _ENCODINGS:
        raise _NoRead(f"DuckDB does not read the encoding {encoding}")
    kept_count = len(cur.execute(f"DESCRIBE {raw}").fetchall()) - 1
    positions, _ = readers._notes(cur, raw, kept_count)
    width = max([kept_count + int(receipt.get("blank_cols_dropped") or 0), *positions])
    delim = receipt.get("delimiter") or readers._ONE_COLUMN
    fields = [f"f{number}" for number in range(1, width + 1)]
    options = [
        f"delim = {_chars(delim)}", "header = false", "all_varchar = true", "null_padding = true", "auto_detect = false",
        "quote = '\"'", "escape = '\"'", "parallel = false",
    ]  # fmt: skip
    if _ENCODINGS[encoding]:
        options.append(f"encoding = {lit(_ENCODINGS[encoding])}")
    options.append("columns = {" + ", ".join(f"{lit(name)}: 'VARCHAR'" for name in fields) + "}")
    picked = ", ".join(f"{qi(fields[position - 1])} AS c{number}" for number, position in enumerate(positions, start=1))
    return (
        f"SELECT {picked}, {_shift(cur, raw)} AS {RID} FROM (SELECT *, row_number() OVER () AS k "
        f"FROM read_csv({lit(path)}, {', '.join(options)}) WHERE NOT ({_blank_row([qi(name) for name in fields])}))"
    )


def _cells_records(cur: duckdb.DuckDBPyConnection, raw: str, path: str, parquet: bool) -> str:
    """The cells of a Parquet or JSON file as readers._spool_rows makes them: the names as row 1."""
    if parquet:
        source, numbered = f"read_parquet({lit(path)}, file_row_number = true)", "file_row_number + 2"
        described = [row for row in cur.execute(f"DESCRIBE SELECT * FROM {source}").fetchall() if row[0] != "file_row_number"]
    else:
        source, numbered = f"read_json_auto({lit(path)}, sample_size = -1)", "row_number() OVER () + 1"
        described = cur.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()
        lists = [name for name, kind, *_ in described if kind.startswith("STRUCT") and kind.endswith("[]")]
        if len(lists) == 1 and cur.execute(f"SELECT count(*) FROM (SELECT 1 FROM {source} LIMIT 2)").fetchone()[0] == 1:
            source = f"(SELECT s.* FROM (SELECT unnest({qi(lists[0])}) AS s FROM {source}))"
            described = cur.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()
    columns = [(name, kind) for name, kind, *_ in described][: int(limits.FILE_COLUMNS)]
    kept_count = len(cur.execute(f"DESCRIBE {raw}").fetchall()) - 1
    positions, _ = readers._notes(cur, raw, kept_count)
    if not columns or max(positions) > len(columns):
        raise _NoRead("its columns are not the ones Auger read")
    names = ", ".join(f"{lit(columns[position - 1][0])} AS c{number}" for number, position in enumerate(positions, start=1))
    texts = ", ".join(f"{readers._as_text(*columns[position - 1])} AS c{number}" for number, position in enumerate(positions, start=1))
    every = ", ".join(f"c{number}" for number in range(1, len(positions) + 1))
    return (
        f"SELECT * FROM (SELECT {names}, CAST(1 AS BIGINT) AS {RID} UNION ALL SELECT {texts}, CAST({numbered} AS BIGINT) AS {RID} FROM {source}) "
        f"WHERE NOT ({_blank_row(every.split(', '))})"
    )


def _cells(case: Case, cur: duckdb.DuckDBPyConnection, node: dict, path: str) -> str:
    """A query that reads the file's sheet into the cells Auger holds for it (c1..cN, __rid). _NoRead when it cannot."""
    from app import ingest

    params = node["params"]
    entry = case.files.get(params.get("file_id")) or {}
    if entry.get("pasted"):
        raise _NoRead("it was pasted, not read from a file")
    sheet = next((listed for listed in entry.get("sheets") or [] if listed.get("index") == params.get("sheet")), {})
    original = ingest._original(case, params["file_id"])
    if original is None:
        raise _NoRead("Auger keeps no copy of the file")
    raw = ingest.ensure_raw(case, params["file_id"], params["sheet"], params.get("encoding"))
    if params.get("encoding"):  # picked in the import settings (agent readers): the file is read in it
        sheet = {**sheet, "receipt": {**(sheet.get("receipt") or {}), "encoding": params["encoding"]}}
    with open(original, "rb") as handle:
        start = handle.read(8)
    if start.startswith(b"PAR1"):
        return _cells_records(cur, raw, path, True)
    name = str(entry.get("name") or "")
    if Path(name).suffix.lower() in readers._JSON_ENDINGS and not start.startswith(b"PK"):
        return _cells_records(cur, raw, path, False)
    if start.startswith((b"PK", b"\xd0\xcf\x11\xe0")):
        raise _NoRead("DuckDB reads the cells of a workbook differently from Auger (numbers and dates as text)")
    return _cells_csv(cur, entry, sheet, raw, path)


def _compared(case: Case, cur: duckdb.DuckDBPyConnection, node: dict, cells: str) -> str | None:
    """None when the reading gives the cells Auger holds (first AUGER_SCRIPT_SAMPLE_ROWS rows),
    else why not. Remembered for the file and the query."""
    from app import ingest

    params = node["params"]
    raw = ingest.raw_table(params["file_id"], params["sheet"], params.get("encoding"))
    known = case.memo.setdefault("sql_read_checks", {})
    key = pyrun._key("sql-read", cells, (case.files.get(params["file_id"]) or {}).get("sha256"), limits.SCRIPT_SAMPLE_ROWS)
    if key not in known:
        names = [row[0] for row in cur.execute(f"DESCRIBE {raw}").fetchall() if row[0] != RID]
        listed = f"{RID}, hash({', '.join(qi(name) for name in names) or 'NULL'}) AS cells"  # a row as one number: a wide file is compared in little memory
        try:
            with time_limit(cur, None, "READ_SECONDS"):
                last = cur.execute(f"SELECT max({RID}) FROM (SELECT {RID} FROM {raw} ORDER BY {RID} LIMIT {int(limits.SCRIPT_SAMPLE_ROWS)})").fetchone()[0] or 0
                cur.execute(f"CREATE OR REPLACE TEMP TABLE __sql_read_check AS SELECT {listed} FROM ({cells}) WHERE {RID} <= {int(last)}")  # the file is read once
                theirs = f"SELECT {listed} FROM {raw} WHERE {RID} <= {int(last)}"
                differ = cur.execute(
                    f"SELECT count(*) FROM ((FROM __sql_read_check EXCEPT ALL {theirs}) UNION ALL ({theirs} EXCEPT ALL FROM __sql_read_check))"
                ).fetchone()[0]
            known[key] = None if differ == 0 else "DuckDB reads its cells differently from Auger"
        except duckdb.InterruptException:
            known[key] = f"not compared with Auger's reading: that took longer than {limit_said('READ_SECONDS')}"
        except duckdb.Error as exc:
            known[key] = "DuckDB cannot read it as Auger did (" + " ".join(str(exc).split())[:160] + ")"
        finally:
            cur.execute("DROP TABLE IF EXISTS __sql_read_check")
    return known[key]


def reading(case: Case, cur: duckdb.DuckDBPyConnection, node: dict, base: str, name: str) -> tuple[str | None, str]:
    """(the SELECT of a file's table before its steps that reads the file by `name`, or None when it
    cannot; a note: why not, or why it was not compared, or "")."""
    from app import ingest

    params = node["params"]
    original = ingest._original(case, params.get("file_id")) if isinstance(params.get("file_id"), str) else None
    try:
        if original is None:
            raise _NoRead("Auger keeps no copy of the file")
        checked = _cells(case, cur, node, str(original))
        why = _compared(case, cur, node, checked)
        raw = ingest.raw_table(params["file_id"], params["sheet"], params.get("encoding"))
        shown = checked.replace(lit(str(original)), lit(name))  # the same reading, of the file by its name in the folder of the script
    except _NoRead as exc:
        return None, str(exc)
    except (UserError, duckdb.Error) as exc:
        return None, "DuckDB cannot read it as Auger did (" + " ".join(str(exc).split())[:160] + ")"
    if why is not None and not why.startswith("not compared"):
        return None, why
    if f"FROM {raw} t " not in base:
        return None, "Auger reads it in a way this script does not know"
    return base.replace(f"FROM {raw} t ", f"FROM ({shown}) t "), why or ""


def source_cell(case: Case, cur: duckdb.DuckDBPyConnection, node: dict, base: str, said: str) -> tuple[str, str]:
    """The SQL of a file's table before its steps, as the Map view shows it (read only)."""
    from app import codegen_sql

    entry = case.files.get(node["params"].get("file_id")) or {}
    name = str(entry.get("name") or "the file")
    query, why = reading(case, cur, node, base, name)
    if query is None:
        return f"{said}\n-- No SQL reads {name} as Auger did: {why}.\n-- script.sql reads this table from a Parquet copy, in the .zip Auger gives with it.\n", "none"
    note = f"-- {why}" if why else ""
    from app import sqlplain

    shown = sqlplain.written(lambda: sqlplain.source(query, [str(name) for name in node["params"].get("columns") or []]))  # agent sqlclean: no hidden name (SPEC 35.8)
    return "\n".join(line for line in (said, note, codegen_sql.pretty(shown)) if line) + "\n", "sql"


# ---------------------------------------------------------------- the whole path


def _plain(columns: list[dict]) -> str | None:
    """The cast the engine makes when it stores a table (engine._plain_type), as a REPLACE list; None when none is needed."""
    items = [
        f"CAST({qi(column['name'])} AS {plain}) AS {qi(column['name'])}"
        for column in columns
        for plain in [engine._plain_type(column["type"])]
        if plain
    ]
    return ", ".join(items) if items else None


def _block(name: str, body: str) -> str:
    inner = "\n".join(f"{_IN}{line}" if line else line for line in body.rstrip("\n").split("\n"))
    return f"{qi(name)} AS (\n{inner}\n)"


def script(case: Case, nid: str, at: str | None = None) -> str:
    """script.sql: every table the path of `nid` goes through, from the files of the EDA. UserError when
    a table on the way has a problem. A table DuckDB cannot read offline is read from a Parquet copy
    (`bundle`; agent sqlclean). `at`: a Metric view of the table, which the script then ends on (agent metric)."""
    return bundle(case, nid, at)[0]


def _parquet_name(name: str, taken: set[str]) -> str:
    stem = re.sub(r"[^0-9A-Za-z_-]+", "_", name).strip("_") or "table"
    candidate, number = f"{stem}.parquet", 2
    while candidate.casefold() in taken:
        candidate, number = f"{stem}_{number}.parquet", number + 1
    taken.add(candidate.casefold())
    return candidate


def _from_copy(file: str, columns: list[dict]) -> str:
    """A table read back from the Parquet copy Auger writes (app/sqlbundle.py): long whole numbers come as text."""
    from app import sqlbundle

    back = [f"CAST({qi(column['name'])} AS {column['type']}) AS {qi(column['name'])}" for column in columns if column["type"] in sqlbundle.AS_TEXT]
    head = f"SELECT * REPLACE ({', '.join(back)})" if back else "SELECT *"
    return f"{head}\nFROM read_parquet({lit(file)})"


def bundle(case: Case, nid: str, at: str | None = None) -> tuple[str, list[tuple[str, str, str, list[dict]]]]:
    """(script.sql, the Parquet copies it reads: [(file, table id, START or step id, columns)]). Plain SQL:
    no hidden or internal name (SPEC 35.8). `at`: a Metric view of `nid`; the last statement is then its SELECT
    (app/metrics_code.py, agent metric)."""
    from app import codegen_sql, sqlplain

    with case.lock:
        recipe = case.recipe
        target = nodes.get_node(recipe, nid)
        order: list[str] = []

        def visit(one: str) -> None:
            if one not in order:
                for source in recipe["nodes"][one]["inputs"]:
                    visit(source)
                order.append(one)

        visit(nid)
        taken = {node["name"].casefold() for node in recipe["nodes"].values()}

        def unique(name: str) -> str:
            candidate, number = name, 2
            while candidate.casefold() in taken:
                candidate, number = f"{name} ({number})", number + 1
            taken.add(candidate.casefold())
            return candidate

        blocks: list[str] = []
        files: list[str] = []
        copies: list[tuple[str, str, str, list[dict]]] = []
        named_files: set[str] = set()
        spots: dict[tuple[str, str], str] = {}  # (table id, step id or START) -> the name of the query that holds the table there
        needed = {(source, spot) for other in order for source, spot in zip(recipe["nodes"][other]["inputs"], recipe["nodes"][other].get("at") or []) if spot}
        formulas: dict[str, Any] = {}
        for one in order:
            raw = recipe["nodes"][one]
            node, inputs, plan = engine.planned(case, one)
            name = raw["name"]
            if inputs is None or plan is None or plan.base is None:
                raise UserError(f"{name} has a problem, so it cannot be written as a script.", "Fix it first.")
            ran = [step for step, _ in plan.steps]
            ran_ids = [step["id"] for step in ran]
            formulas.update(functions.used(recipe, node["params"], ran))
            refs = [qi(spots[(source, spot)] if spot else recipe["nodes"][source]["name"]) for source, spot in zip(node["inputs"], node.get("at") or [None] * len(node["inputs"]))]
            said = f"-- {codegen_sql._one_line(nodes.describe(raw, recipe, case.files))}"
            why, start, copy_at = None, "", None
            if node["kind"] == pyrun.KIND:
                why, copy_at = "it is written in Python, which SQL cannot run", nodes.START
            elif node["kind"] == "source":
                file = str((case.files.get(node["params"].get("file_id")) or {}).get("name") or "")
                with case.db() as cur:
                    query, note = reading(case, cur, node, plan.base, file)
                if query is None:
                    why, copy_at = f"no SQL reads {file} as Auger did: {note}", nodes.START
                else:
                    files.append(file)
                    shown = sqlplain.written(lambda: sqlplain.source(query, [column["name"] for column in plan.columns[0]]))
                    start = "\n".join(line for line in (said, f"-- {note}" if note else "", codegen_sql.pretty(shown)) if line)
            elif node["kind"] == sqlstep.KIND:
                start = _user_table(node, plan.base, inputs, refs, said)
            else:
                with case.db() as cur:
                    code, how = codegen_sql.base_sql(case, cur, node, inputs, plan.base, refs)
                if how == "none":
                    why, copy_at = "it reads data Auger keeps for itself", nodes.START
                start = code
            python = [step for step in ran if step["op"] == pyrun.OP]
            if python:
                why, copy_at = (why or "a step of it runs Python, which SQL cannot run"), python[-1]["id"]
            cut = 0 if copy_at in (None, nodes.START) else ran_ids.index(copy_at) + 1  # the steps that run inside the copy
            if copy_at is not None:
                for spot in [] if copy_at == nodes.START else [nodes.START, *ran_ids[: cut - 1]]:  # what other tables read of it before that point: copies of their own
                    if (one, spot) in needed:
                        place = 0 if spot == nodes.START else ran_ids.index(spot) + 1
                        file = _parquet_name(f"{name} {place}", named_files)
                        copies.append((file, one, spot, plan.columns[place]))
                        here = unique(f"{name}: {'start' if place == 0 else 'step ' + str(raw['steps'].index(ran[place - 1]) + 1)}")
                        blocks.append(_block(here, f"-- {name} as Auger has it there: {file}, in the .zip Auger gives with this script\n{_from_copy(file, plan.columns[place])}"))
                        spots[(one, spot)] = here
                file = _parquet_name(name, named_files)
                copies.append((file, one, copy_at, plan.columns[cut]))
                where = "before its steps" if cut == 0 else f"as it leaves step {raw['steps'].index(ran[cut - 1]) + 1}"
                start = f"-- {name}: {why}. {file} holds it {where}, as Auger has it, in the .zip Auger gives with this script.\n{_from_copy(file, plan.columns[cut])}"
            plain = _plain(plan.columns[-1])
            last = name if len(ran) == cut and not plain else unique(f"{name}: start")
            blocks.append(_block(last, start))
            spots.setdefault((one, nodes.START), last)
            for step in raw["steps"]:
                if step["id"] in ran_ids:
                    position = ran_ids.index(step["id"])
                    if position < cut:  # inside the copy
                        spots.setdefault((one, step["id"]), last)
                        continue
                    final = step["id"] == ran_ids[-1] and not plain  # the last step's query is the table itself
                    here = name if final else unique(arrange.sql_name(step, name) or f"{name}: step {raw['steps'].index(step) + 1}")  # a step's own name (agent drag)
                    if step["op"] == sqlstep.OP:
                        body = _user_step(step, plan.columns[position], name, qi(last))
                    else:
                        body, _ = codegen_sql.step_sql(step, plan.columns[position], name, recipe, qi(last), places=codegen_sql.places(case, plan, position))
                    blocks.append(_block(here, arrange.sql_comment(step, body)))
                    last = here
                spots.setdefault((one, step["id"]), last)  # a step that does not run (off, a view, after one that fails) leaves it as it was
            if last != name:
                cast = f"SELECT * REPLACE ({plain})" if plain else "SELECT *"
                blocks.append(_block(name, f"-- {name}{' as Auger stores it' if plain else ''}\n{cast}\nFROM {qi(last)}"))
        head = _head(case, target["name"], files, [file for file, *_ in copies])
        macros = [
            f"CREATE OR REPLACE MACRO {qi(name)}({', '.join(qi(arg) for arg in args)}) AS ({body});  -- the saved formula {name}"
            for name, (args, body) in formulas.items()
        ]
        final = f"SELECT *\nFROM {qi(target['name'])};\n"
        if at is not None:  # agent metric: the SELECT of the Metric view over the rows that flow into it
            from app import metrics_code

            final = metrics_code.sql_end(case, nid, at, qi(spots[(nid, at)]))
        body = "WITH\n" + ",\n".join(blocks) + "\n" + final
        return "\n".join([*head, *macros, ""]) + body, copies


_NUMBERED = "(SELECT *, CAST(row_number() OVER () AS VARCHAR) AS " + RID + ", row_number() OVER () AS " + ORD + " FROM {})"


def _user_step(step: dict, columns: list[dict], table: str, source: str) -> str:
    """A step's SQL as the user wrote it, over the table before it. SQL written when `input` still held
    __rid / __ord (it names them) gets them here, numbered, and they are left out of what it gives."""
    from app import codegen_sql, sqlcarry

    query = sqlstep.check_query(step["params"].get("sql"))
    said = f"-- {codegen_sql._one_line(steps.describe(step))}: the query as written"
    if sqlcarry.legacy(query):
        select = sqlstep.keep_identity(query, sqlstep.input_sql(StepCtx(_NUMBERED.format(source), columns, table)))
        return f"{said}\nSELECT COLUMNS(lambda c: c NOT IN ('{RID}', '{ORD}'))\nFROM (\n{select}\n)\nORDER BY {ORD}"
    return f"{said}\nWITH input AS (SELECT * FROM {source})\nSELECT *\nFROM (\n{query}\n)"


def _user_table(node: dict, base: str, inputs: list[nodes.Input], refs: list[str], said: str) -> str:
    """An SQL table's query as the user wrote it (the tables it names are the queries of this script
    with those names). One written to name __ord gets its tables numbered (SPEC 35.4)."""
    from app import sqlcarry
    from app.sqlutil import check_select

    query = check_select(node["params"].get("sql"))
    if not sqlcarry.legacy(query):
        return f"{said}: the query as written\n{query}"
    for source, ref in sorted(zip(inputs, refs), key=lambda pair: -len(pair[0].table)):
        base = base.replace(f"FROM {source.table})", f"FROM {_NUMBERED.format(ref)})")
    return f"{said}: the query as written\nSELECT COLUMNS(lambda c: c NOT IN ('{RID}', '{ORD}'))\nFROM (\n{base}\n)\nORDER BY {ORD}"


def _head(case: Case, name: str, files: list[str], copies: list[str]) -> list[str]:
    read = sorted(set(files))
    lines = [
        f"-- {name}: a table of the EDA {case.name!r}, written by Auger as DuckDB SQL.",
        "--",
        "-- Run it with DuckDB from the folder that holds the files it reads:",
        "--     duckdb -c \".read script.sql\"",
        f"-- It reads {', '.join(read) if read else 'no files'}{'; and ' + ', '.join(copies) + ', the Parquet copies Auger puts next to it in the .zip it gives' if copies else ''}.",
        "-- Each table is one or more named queries of the WITH below: where it starts, then one query per step, over the one before it.",
        f"-- It may use {settings.PY_MB:,} MB of memory and {min(2, settings.THREADS)} threads (Auger's AUGER_PY_MB and AUGER_THREADS when it was written).",
        "",
        "SET TimeZone = 'UTC';  -- as Auger keeps time",
        "SET ieee_floating_point_ops = false;  -- a division by zero gives blank, as in Auger",
        "SET preserve_insertion_order = true;",
        f"SET memory_limit = '{settings.PY_MB}MB';",
        f"SET threads = {min(2, settings.THREADS)};",
    ]
    return lines
