#!/usr/bin/env python3
"""How long a user waits on a big table: one generated csv of N rows x 15 columns, dropped and
worked on through the HTTP API (TestClient, the app's default 4 database threads unless
AUGER_THREADS says otherwise). Not a test: run it by hand and read the table.

    ~/.claude-env/bin/lightly .venv/bin/python -m tests.validation.speed [1000000 2000000]

Every line is one request as the views send it; "again" is the same request a second time (what
the user pays when coming back). Anything over 2 s is marked with "<<".
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

import duckdb

from app import cases
from app.config import settings
from tests.validation.kit import Desk

LIMIT_S = 2.0
LATE = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}, "better": "lower"}
COLUMNS = """
    'O' || lpad(CAST(i AS VARCHAR), 8, '0') AS order_id,
    CAST(DATE '2025-01-06' + CAST(i * 364 // {n} AS INTEGER) AS VARCHAR) AS order_date,
    CAST(DATE '2025-01-06' + CAST(i * 364 // {n} + 1 + (i * 7919) % 4 AS INTEGER) AS VARCHAR) AS ship_date,
    'Region ' || CAST((i * 31) % 5 + 1 AS VARCHAR) AS region,
    'WH-' || CAST((i * 17) % 8 + 1 AS VARCHAR) AS warehouse,
    'Carrier ' || chr(CAST(65 + (i * 13) % 6 AS INTEGER)) AS carrier,
    CASE (i * 11) % 3 WHEN 0 THEN 'Ground' WHEN 1 THEN 'Express' ELSE 'Freight' END AS service,
    'Product ' || CAST((i * 101) % 40 + 1 AS VARCHAR) AS product,
    'C' || lpad(CAST((i * 7907) % 5000 AS VARCHAR), 5, '0') AS customer,
    CAST(1 + (i * 37) % 48 AS VARCHAR) AS units,
    CAST(round(0.5 + ((i * 6151) % 4000) / 100.0, 2) AS VARCHAR) AS weight,
    '$' || CAST(round(4 + ((i * 3571) % 90000) / 100.0, 2) AS VARCHAR) AS cost,
    CASE WHEN (i * 2654435761) % 1000 < 80 + CASE WHEN (i * 13) % 6 = 2 AND (i * 17) % 8 = 3 AND i > {n} * 0.7 THEN 300 ELSE 0 END
         THEN 'yes' ELSE 'no' END AS late,
    CASE WHEN (i * 97) % 50 = 0 THEN 'Cancelled' WHEN (i * 89) % 40 = 0 THEN 'In Transit' ELSE 'Delivered' END AS status,
    'note ' || CAST((i * 48271) % 100000 AS VARCHAR) AS note
"""


def write_files(folder: Path, n: int) -> tuple[Path, Path]:
    big, small = folder / f"orders_{n}.csv", folder / "carriers.csv"
    duckdb.sql(f"COPY (SELECT {COLUMNS.format(n=n)} FROM range({n}) t(i)) TO '{big}' (HEADER, DELIMITER ',')")
    small.write_text("carrier,contract\n" + "".join(f"Carrier {chr(65 + k)},{'Spot' if k == 2 else 'Annual'}\n" for k in range(6)), encoding="utf-8")
    return big, small


def run(n: int) -> list[tuple[str, float, float | None]]:
    lines: list[tuple[str, float, float | None]] = []
    with tempfile.TemporaryDirectory(prefix="auger-speed-") as tmp:
        folder = Path(tmp)
        big, small = write_files(folder, n)
        size_mb = big.stat().st_size / 1e6
        desk = Desk(folder / "data", f"speed {n}")
        settings.DATA_DIR = folder / "data"
        if size_mb > settings.MAX_UPLOAD_MB:  # 2M rows of this width are 243 MB: over the default 200 MB of one upload
            print(f"  {n:,} rows are {size_mb:.0f} MB, more than AUGER_MAX_UPLOAD_MB = {settings.MAX_UPLOAD_MB}: raised to 1024 for this run")
            settings.MAX_UPLOAD_MB = 1024

        def timed(what: str, call, again: bool = True):
            started = time.perf_counter()
            found = call()
            first = time.perf_counter() - started
            second = None
            if again:
                started = time.perf_counter()
                call()
                second = time.perf_counter() - started
            lines.append((what, first, second))
            return found

        try:
            tables = timed(f"import ({size_mb:.0f} MB csv + a 6-row table)", lambda: desk.drop([big, small]), again=False)
            nid, master = tables[big.stem], tables["carriers"]
            assert desk.table(nid)["rows"] == n
            rows = f"nodes/{nid}/rows"
            carrier_c = {"col": "carrier", "op": "=", "value": "Carrier C"}
            timed("first page (200 rows)", lambda: desk.get(rows, offset=0, limit=200))
            timed("page at row 90%", lambda: desk.get(rows, offset=int(n * 0.9), limit=200))
            timed("sort by cost, largest first", lambda: desk.get(rows, offset=0, limit=200, sort=[{"col": "cost", "dir": "desc"}]))
            timed("sort by customer (text)", lambda: desk.get(rows, offset=0, limit=200, sort=[{"col": "customer", "dir": "asc"}]))
            timed("filter carrier = Carrier C", lambda: desk.get(rows, offset=0, limit=200, filter=carrier_c))
            timed("search \"note 4242\"", lambda: desk.get(rows, offset=0, limit=200, q="note 4242"))
            timed("values of product", lambda: desk.get(f"nodes/{nid}/values", col="product"))
            timed("profile", lambda: desk.get(f"nodes/{nid}/profile"))
            timed("checks", lambda: desk.get(f"nodes/{nid}/checks"))
            key = [{"left": "carrier", "right": "carrier"}]
            timed("join preview (carrier master)", lambda: desk.post("join/preview", {"left": nid, "right": master, "on": key}))
            joined = timed("build the join", lambda: desk.post("nodes", {"kind": "join", "inputs": [nid, master], "params": {"on": key}})["id"], again=False)
            timed("first page of the join", lambda: desk.get(f"nodes/{joined}/rows", offset=0, limit=200))
            found = timed("explore (late rate, all columns)", lambda: desk.explore(nid, LATE))
            assert found["rows"]["here"] == n
            timed("explore, drilled into Carrier C", lambda: desk.explore(nid, LATE, path=[carrier_c]))
            split = {"kind": "split", "col": "order_date", "at": "2025-09-15"}
            timed("compare before / after a date", lambda: desk.explore(nid, LATE, compare=split))
            timed("size it (Carrier C)", lambda: desk.size(nid, LATE, [carrier_c], unit_cost=10))
            bar = {"type": "bar", "node": nid, "measure": LATE, "x": {"col": "warehouse"}}
            timed("chart data: bar by warehouse", lambda: desk.post("charts/data", {"spec": bar}))
            line = {"type": "line", "node": nid, "measure": LATE, "x": {"col": "order_date", "grain": "week"}, "series": {"col": "carrier"}}
            timed("chart data: line by week and carrier", lambda: desk.post("charts/data", {"spec": line}))
            saved = timed("export csv (whole table)", lambda: desk.csv(nid), again=False)
            assert saved.count(b"\n") >= n
            timed("export csv (filtered)", lambda: desk.csv(nid, filter=carrier_c), again=False)
        finally:
            cases.close_all()
    return lines


def main() -> None:
    sizes = [int(arg) for arg in sys.argv[1:]] or [1_000_000, 2_000_000]
    results = {n: run(n) for n in sizes}
    names = [what.split(" (")[0] if what.startswith("import") else what for what, _, _ in results[sizes[0]]]
    print(f"\n{'seconds: first / again':<40}" + "".join(f"{n:>14,} rows" for n in sizes) + f"   (database threads: {settings.THREADS})")
    for position, name in enumerate(names):
        cells, slow = "", False
        for n in sizes:
            _, first, second = results[n][position]
            cells += f"{first:>10.2f} /{'' if second is None else f'{second:5.2f}':>6}  "
            slow = slow or first > LIMIT_S
        print(f"{name:<40}{cells}{'  <<' if slow else ''}")


if __name__ == "__main__":
    main()
