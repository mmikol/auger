"""The practice EDA from four files to an answer, over HTTP only: the nodes of the browser journey
(tests/verification/ui/test_journey.py), made with the calls the page makes.

    shipments  Deduplicate, a Histogram whose spellings are merged (Map values), then a Left join with carriers
    joined     Computed column late, Filter Delivered, Stats (8.8% late of 23,493), Pivot table of mean late by
               carrier and origin_dc, its worst cell kept (Filter), a Chart of late by week, Filter since the change
               date, Stats (47.2% of 1,334)
    answer     Group by carrier and origin_dc: one row, Kestrel Logistics x Reno NV, 1,334 rows, mean late 47.2
    code       the since-filter's Python changed to a later date, tried out, saved (a Python step), reset (the
               Filter again, the same rows); the joined table exported as CSV, its script.py run on its own and its
               output compared with the export, cell by cell

It needs nothing but Python's standard library, so the same file runs on the Mac against the published port and
inside a container that has no network at all. Running the downloaded script needs pandas, pyarrow and duckdb: the
Python given by --python (default: this one).

    python journey.py --url http://127.0.0.1:8321 --files tests/fixtures/late_deliveries [--out table.csv]

Every figure is compared with truth.json, which lies next to the four files, or with a count worked out here from
shipments.csv. It prints one JSON object (what it saw and how long each stage took) and exits 0, or stops at the
first figure that is off. `run()` is the same thing for a test to call.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

FILES = ("shipments.csv", "lanes.csv", "carriers.xlsx", "dc_daily.csv")
SPELLINGS = (
    ("carrier", "Kestrel Logistics", ("KESTREL LOGISTICS", "Kestrel Logisitcs")),
    ("carrier", "Summit Parcel", ("Summit parcel",)),
    ("status", "Delivered", ("delivered", "DELIVERED")),
)
CARRIER_KEY = [{"left": "carrier", "right": "Carrier Name"}]
LATE = "if(delivered_date > promised_date, 100, 0)"
PIVOT = {"rows": [{"col": "carrier"}], "across": {"col": "origin_dc"}, "values": [{"agg": "avg", "col": "late"}], "show": "value",
         "total_row": False, "total_col": False}
BY_WEEK = {"plain": True, "type": "line", "x": {"col": "promised_date", "grain": "week"},
           "measures": [{"kind": "agg", "agg": "avg", "col": "late", "name": "Mean late"}]}
GROUP = {"by": [{"col": "carrier"}, {"col": "origin_dc"}], "aggs": [{"agg": "count"}, {"agg": "avg", "col": "late"}]}
LATER = "2026-03-16"  # the date the since-filter's code is changed to, a week after the change date


class Http:
    """A few calls against one running Auger, with the header the app asks of its own page."""

    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")

    def send(self, method: str, path: str, body: bytes | None = None, content_type: str = "application/json") -> bytes:
        request = urllib.request.Request(self.base + path, data=body, method=method, headers={"X-Auger": "1", "Content-Type": content_type})
        try:
            with urllib.request.urlopen(request, timeout=300) as answer:
                return answer.read()
        except urllib.error.HTTPError as error:
            raise AssertionError(f"{method} {path} answered {error.code}: {error.read()[:400]!r}") from None

    def get(self, path: str) -> dict:
        return json.loads(self.send("GET", path))

    def post(self, path: str, body: object = None) -> dict:
        return json.loads(self.send("POST", path, json.dumps(body if body is not None else {}).encode()))

    def put(self, path: str, body: object) -> dict:
        return json.loads(self.send("PUT", path, json.dumps(body).encode()))

    def upload(self, path: str, files: list[Path]) -> dict:
        mark = uuid.uuid4().hex
        parts = [
            f'--{mark}\r\nContent-Disposition: form-data; name="files"; filename="{file.name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
            + file.read_bytes() + b"\r\n"
            for file in files
        ]  # fmt: skip
        return json.loads(self.send("POST", path, b"".join(parts) + f"--{mark}--\r\n".encode(), f"multipart/form-data; boundary={mark}"))


def read_csv(data: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def from_the_file(folder: Path, change: str) -> dict:
    """What the journey must give, worked out from shipments.csv in plain Python: exact copies dropped, spaces
    trimmed, the spellings merged as in SPELLINGS, dates written year-month-day or month/day/year."""
    with open(folder / "shipments.csv", newline="", encoding="utf-8") as file:
        header, *lines = list(csv.reader(file))
    rows = [dict(zip(header, line)) for line in dict.fromkeys(tuple(line) for line in lines)]
    merged = {(col, other): into for col, into, others in SPELLINGS for other in others}
    day = lambda text: datetime.datetime.strptime(text, "%m/%d/%Y").date().isoformat() if "/" in text else text  # noqa: E731
    for row in rows:
        for col in ("carrier", "status"):
            value = " ".join(row[col].split())
            row[col] = merged.get((col, value), value)
        for col in ("ship_date", "promised_date", "delivered_date"):
            row[col] = day(row[col])
    delivered = [row for row in rows if row["status"] == "Delivered"]
    late = lambda found: sum(row["delivered_date"] > row["promised_date"] for row in found)  # noqa: E731
    cell = [row for row in delivered if (row["carrier"], row["origin_dc"]) == ("Kestrel Logistics", "Reno NV")]
    since = [row for row in cell if row["ship_date"] >= change]
    return {
        "rows": len(rows), "delivered": len(delivered), "late_delivered": late(delivered),
        "unmatched_carrier": sum(row["carrier"] == "Local Courier Co" for row in rows),
        "cell": len(cell), "since": len(since), "late_since": late(since),
        "since_later": sum(row["ship_date"] >= LATER for row in cell),
    }  # fmt: skip


def check_table(rows: list[dict], truth: dict) -> None:
    """The exported file is the joined table at its end: Kestrel Logistics from Reno NV, delivered, shipped since the
    change date, with the carrier's columns, and late as often as truth.json says."""
    planted = truth["planted_segment"]
    assert len(rows) == planted["delivered_after"], len(rows)
    assert {row["carrier"] for row in rows} == {planted["carrier"]} and {row["origin_dc"] for row in rows} == {planted["origin_dc"]}
    assert {row["status"] for row in rows} == {"Delivered"} and {row["Carrier Code"] for row in rows} == {"KES"}
    assert min(row["ship_date"] for row in rows) >= planted["from"]
    assert round(sum(row["delivered_date"] > row["promised_date"] for row in rows) / len(rows), 4) == planted["late_rate_after"]
    assert round(sum(float(row["late"]) for row in rows) / len(rows) / 100, 4) == planted["late_rate_after"]


def same_cells(ours: list[dict], theirs: list[dict]) -> int:
    """Two readings of one table agree cell by cell (numbers to 1e-9): the number of cells compared."""
    assert len(ours) == len(theirs) and (not ours or list(ours[0]) == list(theirs[0])), (len(ours), len(theirs))
    compared = 0
    for n, (a, b) in enumerate(zip(ours, theirs)):
        for name in a:
            if a[name] != b[name]:
                try:
                    assert abs(float(a[name]) - float(b[name])) <= 1e-9 * max(1.0, abs(float(a[name]))), (n, name, a[name], b[name])
                except ValueError:
                    raise AssertionError(f"row {n + 1}, {name}: {a[name]!r} against {b[name]!r}") from None
            compared += 1
    return compared


def run_script(script: bytes, folder: Path, python: str) -> list[dict]:
    """The downloaded script, run on its own in an empty folder with the files where it is told to look."""
    with tempfile.TemporaryDirectory() as place:
        (Path(place) / "script.py").write_bytes(script)
        ran = subprocess.run([python, "-I", "script.py", "out.csv"], cwd=place, capture_output=True, text=True, timeout=600,
                             env={"PATH": os.environ.get("PATH", ""), "HOME": place, "AUGER_FILES": str(folder.resolve())})  # fmt: skip
        assert ran.returncode == 0, ran.stderr[-1500:]
        return read_csv((Path(place) / "out.csv").read_bytes())


def run(base: str, folder: Path, out: Path | None = None, python: str = sys.executable) -> dict:
    """Drive the whole journey against the app at `base` with the practice files in `folder`."""
    truth = json.loads((folder / "truth.json").read_text())
    file, planted, change = truth["files"]["shipments.csv"], truth["planted_segment"], truth["period"]["change_date"]
    want = from_the_file(folder, change)
    assert want["rows"] == file["rows_in_file"] - file["exact_duplicate_rows"] and want["delivered"] == truth["delivered_shipments"], want
    assert (want["since"], round(want["late_since"] / want["since"], 4)) == (planted["delivered_after"], planted["late_rate_after"]), want
    http, seconds, began = Http(base), {}, time.perf_counter()

    def stage(name: str, since: float) -> float:
        seconds[name] = round(time.perf_counter() - since, 2)
        return time.perf_counter()

    def state() -> dict:
        return http.get(f"{root}/state?wait=1")

    def node(table: str, op: str, params: dict) -> str:
        """A node at the end of a table's pipeline: the id of its step."""
        before = {step["id"] for step in state()["recipe"]["nodes"][table]["steps"]}
        http.post(f"{root}/nodes/{table}/steps", {"op": op, "params": params})
        return next(step["id"] for step in state()["recipe"]["nodes"][table]["steps"] if step["id"] not in before)

    def rows(table: str) -> int:
        return state()["nodes"][table]["rows"]

    def late_stats(table: str, at: str) -> dict:
        numbers = http.post(f"{root}/nodes/{table}/stats", {"columns": ["late"], "at": at})
        return dict(zip((column["name"] for column in numbers["columns"]), numbers["rows"][0][1:]))

    # four files in
    at = time.perf_counter()
    case_id = http.post("/api/cases", {"name": "Container journey"})["case"]["id"]
    root = f"/api/cases/{case_id}"
    tables = {table["name"]: nid for nid, table in http.upload(f"{root}/files", [folder / name for name in FILES])["recipe"]["nodes"].items()}
    ships = tables["shipments"]
    assert rows(ships) == file["rows_in_file"]
    at = stage("files in", at)

    # shipments: exact copies dropped, the spellings seen in a histogram merged
    node(ships, "dedupe", {})
    assert rows(ships) == want["rows"], rows(ships)
    histogram = node(ships, "view", {"type": "histogram", "spec": {"col": "carrier"}})
    for col, into, others in SPELLINGS:
        bars = {bar["label"]: bar["n"] for bar in http.post(f"{root}/nodes/{ships}/histogram", {"col": col, "how": "values", "at": histogram})["bars"]}
        assert all(name in bars for name in (into, *others)), (col, bars)
        node(ships, "map_values", {"col": col, "map": {name: into for name in others}})
    at = stage("clean", at)

    # a left join with carriers: every shipment kept (an inner join would drop the one carrier not in the list)
    seen = http.post(f"{root}/join/preview", {"left": ships, "right": tables["carriers"], "on": CARRIER_KEY, "how": "left"})
    by_how = seen["result_rows_by_how"]
    assert (by_how["left"], by_how["inner"], by_how["left_only"]) == (want["rows"], want["rows"] - want["unmatched_carrier"], want["unmatched_carrier"]), by_how
    assert seen["relationship"] == "many-to-one" and [miss["key"] for miss in seen["left"]["unmatched"]] == [["Local Courier Co"]]
    table = http.post(f"{root}/nodes", {"kind": "join", "inputs": [ships, tables["carriers"]], "params": {"on": CARRIER_KEY, "how": "left"}})["id"]
    assert rows(table) == want["rows"]
    at = stage("left join", at)

    # late, delivered only: 8.8% of 23,493 overall
    node(table, "formula", {"name": "late", "expr": LATE})
    node(table, "filter", {"where": {"col": "status", "op": "=", "value": "Delivered"}, "mode": "keep"})
    assert rows(table) == truth["delivered_shipments"], rows(table)
    overall = late_stats(table, node(table, "view", {"type": "stats"}))
    assert overall["filled"] == want["delivered"] and abs(overall["average"] - 100 * want["late_delivered"] / want["delivered"]) < 1e-9, overall
    assert round(overall["average"] / 100, 4) == truth["late_rate"]["overall"] and f"{overall['average']:.1f}" == "8.8", overall

    # the pivot and its worst cell, kept
    pivot = node(table, "view", {"type": "pivot", "spec": PIVOT})
    grid = http.post(f"{root}/nodes/{table}/pivot", {"spec": PIVOT, "at": pivot})
    names = [column["name"] for column in grid["columns"]]
    cells = {(row[1], name): row[1 + names.index(name)] for row in grid["rows"] for name in names[1:]}
    worst = max((value, key) for key, value in cells.items() if value is not None)[1]
    assert worst == (planted["carrier"], planted["origin_dc"]), worst
    node(table, "filter", {"where": {"all": [{"col": "carrier", "op": "=", "value": worst[0]}, {"col": "origin_dc", "op": "=", "value": worst[1]}]}, "mode": "keep"})
    assert rows(table) == want["cell"], rows(table)
    at = stage("pivot", at)

    # the chart: % late by week of promised_date, with the jump at the week of the change date
    chart = node(table, "view", {"type": "chart", "spec": {"type": "line", "x": "promised_date", "ys": [{"agg": "avg", "col": "late"}], "grain": "week"}})
    drawn = http.post(f"{root}/charts/data", {"spec": {**BY_WEEK, "node": table}, "at": chart})
    weeks = dict(zip((cat["key"] for cat in drawn["cats"]), drawn["series"][0]["values"]))
    assert change in weeks and max(value for week, value in weeks.items() if week < change) < 10 < 40 < weeks[change], weeks
    at = stage("chart", at)

    # since the change date: 47.2% of 1,334; the answer as a Group by table of one row
    since = node(table, "filter", {"where": {"col": "ship_date", "op": ">=", "value": change}, "mode": "keep"})
    after = late_stats(table, node(table, "view", {"type": "stats"}))
    assert after["filled"] == planted["delivered_after"] and round(after["average"] / 100, 4) == planted["late_rate_after"], after
    answer = http.post(f"{root}/nodes", {"kind": "group", "inputs": [table], "params": GROUP})["id"]
    found = http.get(f"{root}/nodes/{answer}/rows?limit=10")
    assert [column["name"] for column in found["columns"]][:2] == ["carrier", "origin_dc"] and len(found["rows"]) == 1, found
    assert found["rows"][0][1:4] == [planted["carrier"], planted["origin_dc"], planted["delivered_after"]], found["rows"]
    assert abs(found["rows"][0][4] - 100 * want["late_since"] / want["since"]) < 1e-9, found["rows"]
    at = stage("answer", at)

    # the since-filter as Python: a later date tried out, saved, then reset to the form with the very same rows
    hashed = state()["nodes"][table].get("hash")
    code = http.get(f"{root}/nodes/{table}/steps/{since}/code")["code"]  # plain pandas (SPEC 33): a datetime.date literal
    literal = lambda text: "datetime.date({}, {}, {})".format(*(int(part) for part in text.split("-")))  # noqa: E731
    assert literal(change) in code and "sql(" not in code, code
    edited = code.replace(literal(change), literal(LATER))
    tried = http.post(f"{root}/nodes/{table}/code/run", {"code": edited, "step_id": since})
    assert tried["ok"] and tried["total"] == want["since_later"], tried.get("error") or tried["total"]
    assert rows(table) == planted["delivered_after"]  # a run saves nothing
    http.put(f"{root}/nodes/{table}/steps/{since}/code", {"code": edited})
    step = next(step for step in state()["recipe"]["nodes"][table]["steps"] if step["id"] == since)
    assert step["op"] == "python" and step["from"]["op"] == "filter", step["op"]
    assert rows(table) == want["since_later"] and rows(answer) == 1
    assert http.get(f"{root}/nodes/{answer}/rows?limit=10")["rows"][0][3] == want["since_later"]
    http.post(f"{root}/nodes/{table}/steps/{since}/code/reset")
    step = next(step for step in state()["recipe"]["nodes"][table]["steps"] if step["id"] == since)
    assert step["op"] == "filter" and "from" not in step and rows(table) == planted["delivered_after"]
    assert state()["nodes"][table].get("hash") == hashed
    at = stage("code", at)

    # the joined table as a file, and its script run on its own: the same cells
    saved = http.send("GET", f"{root}/nodes/{table}/export?format=csv")
    exported = read_csv(saved)
    check_table(exported, truth)
    if out is not None:
        out.write_bytes(saved)
    script = http.send("GET", f"{root}/nodes/{table}/script.py")
    compared = same_cells(run_script(script, folder, python), exported)
    stage("file and script", at)

    check = http.get("/api/selfcheck")
    assert check["ok"], [line for line in check["lines"] if not line["ok"]]
    return {
        "case": case_id, "table": table, "answer": answer, "rows": want["rows"], "delivered": truth["delivered_shipments"],
        "late_overall": round(overall["average"], 1), "segment_rows": len(exported), "late_after": planted["late_rate_after"],
        "since_later": want["since_later"], "week_of_change": round(weeks[change], 1), "nodes": len(state()["recipe"]["nodes"][table]["steps"]),
        "script_cells": compared, "csv_bytes": len(saved), "selfcheck": check["verdict"], "seconds": seconds,
        "total_seconds": round(time.perf_counter() - began, 2),
    }  # fmt: skip


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8321")
    parser.add_argument("--files", type=Path, required=True, help="the folder of the practice EDA (its four files and truth.json)")
    parser.add_argument("--out", type=Path, default=None, help="keep the exported CSV file here")
    parser.add_argument("--python", default=sys.executable, help="the Python that runs the downloaded script (needs pandas, pyarrow, duckdb)")
    args = parser.parse_args()
    print(json.dumps(run(args.url, args.files, args.out, args.python)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
