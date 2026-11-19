"""The process that runs the Python code of a step or a table (started by `app/pyrun.py`).

    python -I pyworker.py <folder>

The folder holds `job.json` ({"code", "inputs": [file...], "threads", "memory_mb", "files"})
and the input tables as Arrow stream files (visible columns plus `__rid`, rows in order), which
carry every type exactly. The code defines `node`; it is called with one DataFrame per input
(`app/pyframes.py` says what they look like) and its answer is written to `out.arrow` (columns,
`__rid`, `__ord`). `result.json` says
how it went: {"ok", "rows", "printed": [line...]} or {"ok": false, "error", "line", "printed"}.
Nothing of the server is imported here, and the server never runs this code itself.
"""

import importlib.util
import json
import os
import sys
import threading
import time
from pathlib import Path

PRINTED_LINES = 200  # lines of print() output handed back; the job's "printed_lines" (AUGER_PY_PRINTED_LINES) wins
PRINTED_WIDTH = 2000  # characters kept of one line; the job's "printed_width" (AUGER_PY_PRINTED_WIDTH) wins
SOURCE = "<node>"  # the file name the user's code is compiled under: how its lines are found in a traceback


class Problem(Exception):
    """Something about the code or its answer, in words for the user."""


class Console:
    """What stands in for stdout and stderr: keeps the first lines that are printed."""

    def __init__(self, lines=None, width=None):
        self.lines, self.open, self.seen = [], "", 0
        self.most, self.width = int(lines or PRINTED_LINES), int(width or PRINTED_WIDTH)

    def write(self, text):
        self.open += str(text)
        *whole, self.open = self.open.split("\n")
        self.seen += len(whole)
        for line in whole:
            if len(self.lines) < self.most:
                self.lines.append(line if len(line) <= self.width else line[: self.width] + "…")
        if len(self.lines) >= self.most:
            self.open = ""
        return len(str(text))

    def flush(self):
        return None

    def isatty(self):
        return False

    def printed(self):
        """The lines kept; when more were printed, a last line says how many of them are kept and by which setting."""
        if self.seen > self.most:
            return [*self.lines, f"[first {self.most:,} of {self.seen:,} lines (AUGER_PY_PRINTED_LINES)]"]
        return [*self.lines, self.open[: self.width]] if self.open and len(self.lines) < self.most else list(self.lines)


def one_line(text, width=400):
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 1] + "…"


def user_line(exc):
    """The line of the user's code an exception came from, or None."""
    if isinstance(exc, SyntaxError) and exc.filename == SOURCE:
        return exc.lineno
    lines, step = [], exc.__traceback__
    while step is not None:
        if step.tb_frame.f_code.co_filename == SOURCE:
            lines.append(step.tb_lineno)
        step = step.tb_next
    return lines[-1] if lines else None


def last_line(exc):
    """What the last line of a traceback says: the kind of error and its message."""
    if isinstance(exc, SyntaxError):
        return f"SyntaxError: {exc.msg}"
    said = str(exc)
    return f"{type(exc).__name__}: {said}" if said else type(exc).__name__


def as_frame(value, frames):
    """What `node` returned, as a DataFrame."""
    import duckdb
    import pandas as pd
    import pyarrow as pa

    if isinstance(value, pd.DataFrame):
        return value
    if value is None:
        raise Problem("The code returned nothing. End it with a line such as: return df")
    if isinstance(value, pd.Series):
        return value.to_frame()
    if isinstance(value, pa.Table):
        return frames.frame(value)
    if isinstance(value, duckdb.DuckDBPyRelation):
        return frames.frame(value.to_arrow_table())
    if isinstance(value, (list, dict)) and len(value):
        try:
            return pd.DataFrame(value)
        except Exception:  # noqa: BLE001 - whatever pandas says, the answer is the same: not a table
            pass
    kind = type(value).__name__
    raise Problem(f"The code must return a table. It returned {'an' if kind[:1].lower() in 'aeiou' else 'a'} {kind}.")


def plain_column(name, column, exact):
    """A column in a type the app stores: no categories, no time zones. `exact`: the column is
    Arrow-backed, so its type is one the app gave it and is kept; a column pandas made on its
    own keeps time to the microsecond, like every date-time of the app."""
    import pyarrow as pa
    import pyarrow.compute as pc

    kind = column.type
    if pa.types.is_dictionary(kind):
        column, kind = column.cast(kind.value_type), kind.value_type
    if pa.types.is_null(kind) or pa.types.is_large_string(kind) or pa.types.is_string_view(kind):
        return column.cast(pa.string())
    if pa.types.is_timestamp(kind):
        if kind.tz is not None:
            column = pc.cast(column, pa.timestamp("us", "UTC"), safe=False).cast(pa.timestamp("us"))
        elif kind.unit != "us" and not exact:
            column = pc.cast(column, pa.timestamp("us"), safe=False)
        return column
    if pa.types.is_float16(kind):
        return column.cast(pa.float32())
    if pa.types.is_decimal256(kind):
        return column.cast(pa.float64(), safe=False)
    if pa.types.is_duration(kind):
        raise Problem(f'The column "{name}" holds lengths of time, which a table cannot store. Turn it into a number first, for example with .dt.total_seconds().')
    return column


def out_table(df, frames):
    """The answer as the Arrow table that is stored: its columns, then `__rid` and `__ord`."""
    import pandas as pd
    import pyarrow as pa

    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = ["_".join(str(part) for part in name if str(part) != "") for name in df.columns]
    if frames.RID in df.columns:  # an answer that still carries the identity as a column
        df = df.set_index(frames.RID)
    df = df.drop(columns=[name for name in df.columns if name == frames.ORD])
    names = [str(name) for name in df.columns]
    if not names:
        raise Problem("The table the code returned has no columns.")
    df = df.set_axis(names, axis=1)
    repeated = sorted({name for name in names if [other.lower() for other in names].count(name.lower()) > 1})
    if repeated:
        raise Problem(f'The table the code returned has two columns called "{repeated[0]}". Give one of them another name.')
    labels = df.index
    kept = not isinstance(labels, pd.MultiIndex) and labels.is_unique and not labels.hasnans and all(isinstance(label, str) for label in labels)
    rids = list(labels) if kept else [str(number) for number in range(1, len(df) + 1)]
    columns = []
    for name in names:
        try:
            column = pa.Table.from_pandas(df[[name]], preserve_index=False).column(0)
        except (pa.ArrowException, TypeError, ValueError, OverflowError) as exc:
            raise Problem(f'The column "{name}" cannot be stored: its values are not all of one kind ({one_line(exc, 120)}).') from None
        columns.append(plain_column(name, column, isinstance(df[name].dtype, pd.ArrowDtype)))
    table = pa.table(columns, names=names)
    table = table.append_column(frames.RID, pa.array(rids, pa.string()))
    return table.append_column(frames.ORD, pa.array(range(1, len(df) + 1), pa.int64()))


def work(folder, job, console):
    import duckdb
    import numpy as np
    import pandas as pd
    import pyarrow as pa

    spec = importlib.util.spec_from_file_location("pyframes", Path(__file__).with_name("pyframes.py"))
    frames = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(frames)
    frames.FILES.update(job.get("files") or {})
    frames.SAMPLE = job.get("sample_rows")  # only the check of a script's reading code reads a sample of a file
    frames.COLUMNS_MAX = int(job.get("columns_max") or frames.COLUMNS_MAX)  # as the app reads Parquet / JSON (AUGER_FILE_COLUMNS)
    duckdb.execute(f"SET threads = {int(job.get('threads') or 2)}")
    duckdb.execute(f"SET memory_limit = '{int(job.get('memory_mb') or 2048)}MB'")
    duckdb.execute(f"SET temp_directory = '{folder / 'duckdb-tmp'}'")
    tables = [frames.frame(pa.ipc.open_stream(folder / name).read_all()) for name in job["inputs"]]
    scope = {
        "__name__": "__auger__", "pd": pd, "np": np, "pa": pa, "duckdb": duckdb,
        "sql": frames.sql, "frame": frames.frame, "read_cells": frames.read_cells,
    }  # fmt: skip
    exec(compile(job["code"], SOURCE, "exec"), scope)  # noqa: S102 - this process exists to run the user's code
    node = scope.get("node")
    if not callable(node):
        raise Problem("The code needs to start with: def node(df):")
    answer = as_frame(node(*tables), frames)
    table = out_table(answer, frames)
    try:
        with pa.OSFile(str(folder / "out.arrow"), "wb") as sink, pa.ipc.new_stream(sink, table.schema) as writer:
            writer.write_table(table)
    except (pa.ArrowException, TypeError, ValueError) as exc:
        raise Problem(f"The table the code returned cannot be stored ({one_line(exc, 160)}).") from None
    return table.num_rows


def report(folder, result):
    staged = folder / f"result.json.{threading.get_ident()}.part"
    staged.write_text(json.dumps(result), encoding="utf-8")
    staged.replace(folder / "result.json")


def watch_memory(folder, megabytes, console):
    """End this process once it has held more than `megabytes`: the most memory it ever held is
    looked at many times a second (a single very large allocation is seen when it is done)."""
    import resource

    unit = 1 if sys.platform == "darwin" else 1024  # ru_maxrss is in bytes on a Mac, in kilobytes elsewhere
    while True:
        time.sleep(0.05)
        if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit > megabytes * 1e6:
            report(folder, {"ok": False, "error": f"It used more than {megabytes:,} MB of memory (AUGER_PY_MB) and was stopped.", "line": None, "printed": console.printed()})
            os._exit(3)


def main(folder):
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    console = Console(job.get("printed_lines"), job.get("printed_width"))
    sys.stdout = sys.stderr = console
    started = time.monotonic()
    threading.Thread(target=watch_memory, args=(folder, int(job.get("memory_mb") or 2048), console), daemon=True).start()
    try:
        result = {"ok": True, "rows": work(folder, job, console)}
    except Problem as exc:
        result = {"ok": False, "error": str(exc), "line": None}
    except MemoryError:
        result = {"ok": False, "error": f"The code ran out of memory (AUGER_PY_MB is {int(job.get('memory_mb') or 2048):,} MB).", "line": None, "memory": True}
    except BaseException as exc:  # noqa: BLE001 - whatever the code raised is reported, never re-raised
        result = {"ok": False, "error": one_line(last_line(exc)), "line": user_line(exc)}
    result.update(printed=console.printed(), seconds=round(time.monotonic() - started, 3))
    report(folder, result)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
