"""script.sql with the tables DuckDB cannot read offline (SPEC 35.8, agent sqlclean).

DuckDB reads CSV, Parquet and JSON by itself; a workbook or a Numbers file it reads only with an
extension it would download, and then not cell for cell as Auger does. So script.sql reads such a
table - and a table written in Python, pasted text, a file Auger repaired - from a Parquet copy of it
that Auger writes: the table before its steps (or as it leaves its last Python step), with every type
kept. GET .../script.sql then answers a .zip that holds script.sql and those copies; without such a
table it answers script.sql alone.

    AS_TEXT                       types Parquet does not keep whole (HUGEINT): written as text, cast back in the script
    zipped(case, nid) -> exports.Export     the .zip (or None when the script needs no copy)
"""

from __future__ import annotations

import secrets
import zipfile
from datetime import datetime
from pathlib import Path

from app import engine, exports
from app.case import Case
from app.sqlutil import ORD, lit, qi

AS_TEXT = ("HUGEINT", "UHUGEINT")  # Parquet would keep them as DOUBLE and lose digits


def _items(columns: list[dict]) -> str:
    return ", ".join(f"CAST({qi(column['name'])} AS VARCHAR) AS {qi(column['name'])}" if column["type"] in AS_TEXT else qi(column["name"]) for column in columns)


def write(case: Case, nid: str, at: str, columns: list[dict], path: Path) -> None:
    """The table as it stands at `at` (START or a step id), in its order, as a Parquet file."""
    table = engine.ensure_at(case, nid, at)
    with case.db() as cur:
        exports._run(cur, f"COPY (SELECT {_items(columns) or '*'} FROM {table} ORDER BY {ORD}) TO {lit(str(path))} (FORMAT parquet)", False)


def zipped(case: Case, nid: str, at: str | None = None) -> exports.Export | None:
    """script.sql and the Parquet copies it reads, as one .zip; None when it reads no copy. `at`: a Metric view
    the script ends on (agent metric)."""
    from app import codegen_sql_script, nodes

    text, copies = codegen_sql_script.bundle(case, nid, at)
    if not copies:
        return None
    folder = exports._folder()
    work = folder / f"{case.id}-{secrets.token_hex(6)}"
    work.mkdir()
    path = folder / f"{work.name}.zip"
    try:
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as bundle:  # Parquet is compressed already
            bundle.writestr("script.sql", text)
            for file, one, at, columns in copies:
                part = work / file
                write(case, one, at, columns, part)
                bundle.write(part, file)
                part.unlink()
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:
        for left in work.glob("*"):
            left.unlink(missing_ok=True)
        work.rmdir()
    name = nodes.get_node(case.recipe, nid)["name"]
    return exports.Export(path, f"{exports._file_stem(name)}_{datetime.now().strftime('%Y%m%d_%H%M')}.zip", "application/zip")
