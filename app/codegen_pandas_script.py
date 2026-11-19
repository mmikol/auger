"""A table's path as one pandas file, and a file's table as pandas (SPEC 33).

    source_pandas(case, cur, node, base, said) -> (code, how)
        The code of a file's table: app/pyread.py's read_cells, then the header row, the first and
        last row and the columns of the import. Used only once it gives the very table the app
        holds (codegen._verified, run with that reader); otherwise code that says why it reads
        nothing. The types of the import are the Cast type step after it, as pandas.
    script(case, nid) -> str
        script.py: every table the path goes through, from the files of the EDA to this table, as
        pandas. It needs pandas and pyarrow (python-calamine for a workbook, numbers-parser for a
        Numbers file) and no DuckDB - unless Python the user wrote calls sql(). A step or a table
        written in SQL cannot run in it: its block says so (script.sql runs it).
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import duckdb

from app import code_pages, codegen_tidy
from app.codegen_formula import q

READER = Path(__file__).with_name("pyread.py")
_IN = " " * 4
TEXT = "pd.ArrowDtype(pa.string())"


def reader_text() -> str:
    """The text of app/pyread.py without its opening description."""
    text = READER.read_text(encoding="utf-8")
    tree = ast.parse(text)
    first = tree.body[0]
    if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant):
        text = "\n".join(text.splitlines()[first.end_lineno :])
    return text.strip("\n")


def _checked(code: str) -> str:
    """The code as the check runs it in the worker: this reader in the place of the worker's own,
    reading the same files with the same limits."""
    return "\n".join([
        "_app = read_cells.__globals__",
        reader_text(),
        'FILES.update(_app["FILES"])',
        'SAMPLE, COLUMNS_MAX = _app["SAMPLE"], _app["COLUMNS_MAX"]',
        "",
        code,
    ])  # fmt: skip


def source_pandas(case: Any, cur: duckdb.DuckDBPyConnection, node: dict, base: str, said: str) -> tuple[str, str]:
    from app import codegen, ingest

    p = node["params"]
    entry = case.files.get(p.get("file_id")) or {}
    name = entry.get("name") or "the file"
    sheet = next((listed for listed in entry.get("sheets") or [] if listed.get("index") == p.get("sheet")), {})
    receipt = sheet.get("receipt") or {}
    encoding = p.get("encoding") or receipt.get("encoding") or "UTF-8"  # picked in the import settings, else as read (agent readers)
    codec = {"UTF-8": "utf-8-sig", "UTF-16 LE": "utf-16", "UTF-16 BE": "utf-16", "UTF-32": "utf-32"}.get(encoding) or code_pages.codec(encoding) or "utf-8-sig"
    more = "".join(
        f", {key}={value!r}"
        for key, value, default in (("sheet", p.get("sheet", 0), 0), ("encoding", codec, "utf-8-sig"), ("delimiter", receipt.get("delimiter") or ",", ","))
        if value != default
    )
    raw = ingest.ensure_raw(case, p["file_id"], p["sheet"], p.get("encoding"))
    width = len(cur.execute(f"DESCRIBE {raw}").fetchall()) - 1
    tests = [f'(cells["__rid"] >= {int(p["first_row"])})']
    if p.get("last_row") is not None:
        tests.append(f'(cells["__rid"] <= {int(p["last_row"])})')
    if p.get("header_row") is not None:
        tests.append(f'(cells["__rid"] != {int(p["header_row"])})')
    items = []
    for position, column in enumerate(p["columns"], start=1):
        if column is not None:
            items.append(f"{q(column)}: rows[\"c{position}\"]" if position <= width else f"{q(column)}: pd.Series(pd.NA, index=rows.index, dtype={TEXT})")
    lines = [
        "def node():",
        _IN + said,
        f"{_IN}cells = read_cells({name!r}{more})  # every cell as text, with the number of its row in the file",
        f"{_IN}rows = cells[{' & '.join(tests)}]  # the rows of the table: not the header, from the first to the last",
        f"{_IN}out = pd.DataFrame({{{', '.join(items)}}})",
        f"{_IN}out.index = rows[\"__rid\"].astype(str)  # a row is known by its number in the file",
        f"{_IN}return out",
    ]
    code = "\n".join(lines) + "\n"
    found = "differs" if ingest._original(case, p["file_id"]) is None or entry.get("pasted") else codegen._verified(case, cur, _checked(code), base)
    if found is None:
        return code, "pandas"
    if found.startswith("too big: "):
        why = (
            f"Auger could not check this reading of {name} within its Python limits: {found[9:]} "
            "Raise that setting for Auger, or export the table from Auger and read that file here instead."
        )
    else:
        why = f"Auger read {name} in a way this code cannot repeat. Export the table from Auger and read that file here instead."
    return "\n".join(["def node():", _IN + said, f"{_IN}raise RuntimeError({why!r})"]) + "\n", "none"


def _block_entries(entries: list[dict], name: str) -> list[dict]:
    """Entries a pandas file can run: SQL becomes a block that says so."""
    shown = []
    for entry in entries:
        if entry.get("how") == "user_sql" or (entry.get("lang") == "sql" and entry.get("edited")):
            message = f"{name}: {entry['label']} is written in SQL, which a pandas file cannot run. Download script.sql for this table."
            entry = {**entry, "code": f"def node(*tables):\n{_IN}# {entry['sentence']}\n{_IN}raise NotImplementedError({q(message)})\n"}
        shown.append(entry)
    return shown


def script(case: Any, nid: str, at: str | None = None) -> str:
    """script.py: see the top of this file. `at`: a Metric view of the table; the script then ends on its metrics
    (app/metrics_code.py, agent metric)."""
    from app import arrange, codegen, nodes
    from app.config import limits, settings
    from app.errors import UserError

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
        walked = []  # every table first: the helpers the blocks share are written once, at the top (agent codetidy, SPEC 46)
        for one in order:
            node, base, entries, inputs = codegen._walk(case, one, "pandas")
            if inputs is None or base["error"]:
                raise UserError(f"{node['name']} has a problem, so it cannot be written as a script.", "Fix it first.")
            walked.append((one, node, *_block_entries([base], node["name"]), _block_entries(entries, node["name"])))
        helpers, walked, helper_names = codegen_tidy.script_helpers(walked)
        taken: set[str] = set(helper_names)  # no table or step takes the name of a helper
        variables = {one: codegen._variable(recipe["nodes"][one]["name"], taken) for one in order}
        marks: dict[str, dict[str, str]] = {one: {} for one in order}
        for one in order:
            node = recipe["nodes"][one]
            for source, spot in zip(node["inputs"], node.get("at") or [None] * len(node["inputs"])):
                if spot is not None and spot not in marks[source]:
                    marks[source][spot] = codegen._variable(f"{variables[source]}_at_{spot}", taken)
        if at is not None and at not in marks[nid]:  # agent metric: the rows that flow into the Metric view
            marks[nid][at] = codegen._variable(f"{variables[nid]}_at_{at}", taken)
        blocks, files, wrote = [], [], []
        for one, node, base, entries in walked:
            if node["kind"] == "source":
                files.append((case.files.get(node["params"].get("file_id")) or {}).get("name"))
            spots = node.get("at") or [None] * len(node["inputs"])
            arguments = [f"{marks[source][spot] if spot is not None else variables[source]}.copy()" for source, spot in zip(node["inputs"], spots)]
            entries = arrange.named_entries(entries, recipe["nodes"][one]["steps"], taken)  # a step's own name: its comment and function (agent drag)
            wrote += [entry["code"] for entry in (base, *entries) if entry.get("how") == "python"]
            blocks += codegen._blocks(node["name"], variables[one], base, entries, arguments, marks[one])
        named = sorted({name for name in files if name})
        needs_sql = any("sql(" in text or "duckdb" in text for text in wrote)
        head = [
            f'"""{target["name"]} - a table of the EDA {case.name!r}, written by Auger as pandas.',
            "",
            "Run it with pandas and pyarrow installed (python-calamine too when a file is a workbook,",
            "numbers-parser when it is an Apple Numbers file" + (", duckdb for the Python of your own that calls sql()" if needs_sql else "") + "):",
            "",
            "    python script.py              prints the table",
            "    python script.py out.csv      also saves it (.csv or .parquet)",
            "",
            f"It may use {settings.PY_MB:,} MB of memory (Auger's setting when it was written); set AUGER_PY_MB (megabytes)",
            "to change that. It stops itself beyond that memory.",
            "",
            f"It reads {', '.join(named) if named else 'no files'}{' from the folder of this script, or from the folder named by AUGER_FILES' if named else ''}.",
            "Every block defines a function and applies it; a block is the code of one table or one step. A table is",
            "a DataFrame whose index is the identity of each row and whose order is the order of the rows.",
            '"""',
            "",
            "import os",
            "import sys",
            "",
            "import numpy as np",
            "import pandas as pd",
            "import pyarrow as pa",
            "",
        ]
        if needs_sql:
            head += ["# ---- sql(), which Python of your own in this file calls (the same code Auger runs it with)", codegen._prelude(), ""]
        head += [
            "# ---- reading the files as Auger reads them",
            reader_text(),
            "",
            f"COLUMNS_MAX = {getattr(limits, 'FILE_COLUMNS', 2000)}  # columns of a Parquet or JSON file read, as Auger reads them (AUGER_FILE_COLUMNS)",
            "",
            "# ---- how much of this computer it may use (see the top)",
            f"guard(os.environ.get('AUGER_PY_MB') or {settings.PY_MB}, os.environ.get('AUGER_THREADS') or {min(2, settings.THREADS)})"
            if needs_sql else f"guard_memory(os.environ.get('AUGER_PY_MB') or {settings.PY_MB})",
            f"FILES.update({{name: os.path.join(os.environ.get('AUGER_FILES') or os.path.dirname(os.path.abspath(__file__)), name) for name in {named!r}}})",
            "",
        ]
        if helpers:  # agent codetidy: what several blocks call, written once
            head += ["# ---- helpers the blocks below call", helpers, "", ""]
        tail = [
            f"result = {variables[nid]}",
            "",
            'if __name__ == "__main__":',
            f"{_IN}print(result)",
            f"{_IN}if len(sys.argv) > 1 and sys.argv[1].endswith('.parquet'):",
            f"{_IN}{_IN}import pyarrow.parquet",
            "",
            f"{_IN}{_IN}pyarrow.parquet.write_table(pa.Table.from_pandas(result, preserve_index=False), sys.argv[1])",
            f"{_IN}elif len(sys.argv) > 1:",
            f"{_IN}{_IN}result.to_csv(sys.argv[1], index=False)",
            "",
        ]
        if at is not None:  # agent metric: the metrics of that view, printed and saved as one row
            from app import metrics_code

            block, tail = metrics_code.pandas_end(case, nid, at, marks[nid][at])
            blocks.append(block)
        return "\n".join(head) + "\n" + "\n".join(blocks) + "\n" + "\n".join(tail)
