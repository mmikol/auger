"""Memory at scale (agent memory, 2026-11-18; docs/SETTINGS.md "Memory").

What keeps the app's memory bounded when tables are wide (thousands of columns) or long (millions of rows),
whatever the data is. Nothing here looks at names or values: only at what DuckDB says it holds and at the
number of columns and rows.

DuckDB keeps a table it has just made in memory (its tag IN_MEMORY_TABLE) until it writes it into the
database file at a checkpoint, and cannot move such a table out of memory to make room for a query. It
writes on its own only once its log passes 16 MB, which a table of few rows and many columns never does: a
table of 3,000 columns and 60 rows holds about 72 MB that DuckDB counts and about 4 times as much that it
does not (measured, .build/progress-memory.md). So `relieve` writes those tables after Auger makes one,
once they hold more than AUGER_UNWRITTEN_MB; written, the same table holds about 11 MB and can be moved out.

Public API:

    unwritten_mb(cur) -> float          MB of tables DuckDB holds in memory only
    relieve(cur) -> bool                write them into the database file when they hold more than
                                        AUGER_UNWRITTEN_MB; True when it did. Never fails: a checkpoint
                                        refused because another transaction is open is tried again next time
    batch_rows(columns) -> int          rows of one batch handed between DuckDB and Python, so that a batch
                                        holds at most AUGER_BATCH_CELLS cells (at least one row)
"""

from __future__ import annotations

import logging

import duckdb

from app.config import limits

log = logging.getLogger("auger")

_TAG = "IN_MEMORY_TABLE"


def unwritten_mb(cur: duckdb.DuckDBPyConnection) -> float:
    """MB of tables DuckDB holds in memory only (made and not yet written into the database file)."""
    found = cur.execute("SELECT sum(memory_usage_bytes) FROM duckdb_memory() WHERE tag = ?", [_TAG]).fetchone()
    return float(found[0] or 0) / 1e6 if found else 0.0


def relieve(cur: duckdb.DuckDBPyConnection) -> bool:
    """Write the tables DuckDB holds in memory only into the database file (CHECKPOINT) once they hold more
    than AUGER_UNWRITTEN_MB. True when it wrote them. A database in memory has nothing to write to, and a
    checkpoint DuckDB refuses (another transaction is open) is left for the next table: neither is an error."""
    try:
        if unwritten_mb(cur) <= limits.UNWRITTEN_MB:
            return False
        if cur.execute("SELECT path FROM duckdb_databases() WHERE database_name = current_database()").fetchone()[0] is None:
            return False
        cur.execute("CHECKPOINT")
        return True
    except duckdb.Error as error:
        log.debug("checkpoint left for later: %s", error)
        return False


def batch_rows(columns: int) -> int:
    """Rows of one batch handed between DuckDB and Python: at most AUGER_BATCH_CELLS cells, at least one row."""
    return max(1, limits.BATCH_CELLS // max(1, int(columns)))
