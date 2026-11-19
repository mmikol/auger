"""GET C/files/{fid}/raw: the rows of a sheet as they are in the file, for the import settings
dialog, with the reader's guess - and a newer request on its lane stops an older one."""

from __future__ import annotations

import threading
import time

from app import cases, ingest, readers
from tests.helpers import SLOW_SQL, Background, add_table, wait_for_lane
from tests.verification.ingest_api.test_ingest_kit import csv_text, drop, new_case, refused, workbook


def raw(client, cid: str, fid: str, **query) -> dict:
    response = client.get(f"/api/cases/{cid}/files/{fid}/raw", params=query)
    assert response.status_code == 200, response.text[:300]
    return response.json()


def test_the_rows_of_carriers_as_they_are_in_the_file(client):
    cid = new_case(client)
    drop(client, cid, "carriers.xlsx")
    found = raw(client, cid, "f1")
    assert set(found) == {"sheet", "rows", "tail", "n_rows", "n_cols", "letters", "guess", "encoding", "encodings"}  # agent readers
    assert (found["encoding"], found["encodings"]) == (None, [])  # a workbook has no encoding to pick
    assert (found["sheet"], found["n_rows"], found["n_cols"], found["letters"]) == (0, 7, 5, ["A", "B", "C", "D", "E"])
    assert [row[0] for row in found["rows"]] == [1, 2, 4, 5, 6, 7, 8]  # the row numbers of the file; row 3 is blank
    assert found["rows"][0] == [1, "Carrier master - exported 2026-04-02", None, None, None, None]
    assert found["rows"][2] == [4, "Carrier Code", "Carrier Name", "Contract Type", "On-Time Target", "Penalty per Late Shipment"]
    assert found["rows"][3] == [5, "KES", "Kestrel Logistics", "Spot / overflow", "0.93", "12.5"]  # text, before any type
    assert found["tail"] == []  # every row is in "rows" already
    assert found["guess"] == {
        "header_row": 4, "first_row": 5, "last_row": None,
        "columns": ["Carrier Code", "Carrier Name", "Contract Type", "On-Time Target", "Penalty per Late Shipment"],
    }  # fmt: skip


def test_another_sheet_a_limit_and_the_last_rows(client):
    cid = new_case(client)
    drop(client, cid, "carriers.xlsx", "dc_daily.csv")
    notes = raw(client, cid, "f1", sheet=1)
    assert notes["sheet"] == 1 and notes["n_rows"] == 3 and notes["n_cols"] == 1
    assert notes["rows"][0] == [1, "Kestrel was added as the overflow carrier for Reno on 2026-03-09."]
    assert notes["guess"]["header_row"] is None and notes["guess"]["columns"] == ["Column A"]

    daily = raw(client, cid, "f2")
    assert daily["n_rows"] == 226 and len(daily["rows"]) == 60 and len(daily["tail"]) == 20
    assert [row[0] for row in daily["rows"]] == list(range(1, 61))
    assert [row[0] for row in daily["tail"]] == list(range(207, 227))
    assert daily["tail"][-1] == [226, "TOTAL", None, "1118400", None, "200174"]

    few = raw(client, cid, "f2", limit=3, tail=2)
    assert [row[0] for row in few["rows"]] == [1, 2, 3] and [row[0] for row in few["tail"]] == [225, 226]
    overlap = raw(client, cid, "f2", limit=225, tail=20)
    assert [row[0] for row in overlap["tail"]] == [226]  # a row is never listed twice
    capped = raw(client, cid, "f2", limit=999999, tail=0)
    assert len(capped["rows"]) == 226 and capped["tail"] == []
    assert raw(client, cid, "f2", limit=0, tail=0)["rows"] == []


def test_the_letters_say_where_each_column_stood_in_the_file(client):
    cid = new_case(client)
    book = workbook({"Data": [["site", None, None, "units", "note"], ["Reno", None, None, 5, "ok"], ["Dallas", None, None, 7, None]]})
    drop(client, cid, ("gaps.xlsx", book))
    found = raw(client, cid, "f1")
    assert found["letters"] == ["A", "D", "E"] and found["n_cols"] == 3  # the columns without any content are left out
    assert found["rows"][1] == [2, "Reno", "5", "ok"]
    wide = csv_text([[f"c{number}" for number in range(30)], list(range(30))])
    drop(client, cid, ("wide.csv", wide))
    assert raw(client, cid, "f2")["letters"][24:] == ["Y", "Z", "AA", "AB", "AC", "AD"]


def test_a_hidden_sheet_can_be_looked_at_without_changing_the_case(client):
    cid = new_case(client)
    book = workbook({"Data": [["k", "v"], ["a", 1], ["b", 2]], "Secret": [["code", "price"], ["X1", 9.5], ["X2", 7.25]]}, hidden=("Secret",))
    before = drop(client, cid, ("book.xlsx", book))
    found = raw(client, cid, "f1", sheet=1)
    assert found["rows"] == [[1, "code", "price"], [2, "X1", "9.5"], [3, "X2", "7.25"]]
    assert found["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": ["code", "price"]}
    after = client.get(f"/api/cases/{cid}/state").json()
    assert after["files"] == before["files"] and after["rev"] == before["rev"]
    assert after["nodes"]["n1"]["hash"] == before["nodes"]["n1"]["hash"]


def test_pasted_cells_have_raw_rows_too(client):
    cid = new_case(client)
    client.post(f"/api/cases/{cid}/paste", json={"text": "a\tb\n1\t2\n"})
    found = raw(client, cid, "f1")
    assert found["rows"] == [[1, "a", "b"], [2, "1", "2"]] and found["guess"]["header_row"] == 1


def test_rows_that_never_came_from_a_file_get_a_guess_made_on_the_spot(client, case):
    add_table(case, "made", ["site", "units"], [["Reno", "5"], ["Dallas", "7"]])
    found = raw(client, case.id, "f1")
    assert found["rows"] == [[1, "site", "units"], [2, "Reno", "5"], [3, "Dallas", "7"]]
    assert found["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": ["site", "units"]}


def test_what_is_not_there_is_refused_in_plain_words(client):
    cid = new_case(client)
    drop(client, cid, "carriers.xlsx", ("empty sheet.xlsx", workbook({"Data": [["a"], [1], [2]], "Blank": []})))
    assert refused(client.get(f"/api/cases/{cid}/files/f9/raw"), 404) == "That file is not part of this EDA."
    assert refused(client.get(f"/api/cases/{cid}/files/f1/raw", params={"sheet": 7})) == '"carriers.xlsx" has no sheet number 7.'
    assert refused(client.get(f"/api/cases/{cid}/files/f1/raw", params={"sheet": "two"})) == "The sheet in the address must be a whole number."
    assert refused(client.get(f"/api/cases/{cid}/files/f1/raw", params={"limit": "-3"})) == "The limit in the address must be a whole number."
    assert refused(client.get(f"/api/cases/{cid}/files/f2/raw", params={"sheet": 1})) == 'The sheet "Blank" of "empty sheet.xlsx" has no cells with content.'
    refused(client.get("/api/cases/c_nosuchid/files/f1/raw"), 404)
    assert refused(client.get(f"/api/cases/{cid}/files/f1/raw", headers={"X-Lane": "fast"})).startswith('"fast" is not a lane.')


def test_a_newer_request_on_the_lane_stops_the_older_one(client, monkeypatch):
    cid = new_case(client)
    drop(client, cid, "dc_daily.csv")
    path = f"/api/cases/{cid}/files/f1/raw"
    quick = readers.raw_rows

    def slow(cur, table, limit=60):
        cur.execute(SLOW_SQL).fetchall()  # runs for more than ten seconds unless it is stopped
        return quick(cur, table, limit)

    monkeypatch.setattr(ingest.readers, "raw_rows", slow)
    older = Background(lambda: client.get(path, headers={"X-Lane": "preview"}))
    wait_for_lane(cases.get(cid), "preview")
    monkeypatch.setattr(ingest.readers, "raw_rows", quick)
    newer = Background(lambda: client.get(path, headers={"X-Lane": "preview"}))
    assert newer.done().result.status_code == 200 and newer.seconds < 3
    assert len(newer.result.json()["rows"]) == 60
    assert older.done().result.status_code == 499 and older.seconds < 5
    assert older.result.json()["error"]["code"] == "cancelled"


def test_a_request_without_a_lane_is_not_stopped_by_one_with_a_lane(client, monkeypatch):
    cid = new_case(client)
    drop(client, cid, "lanes.csv")
    path = f"/api/cases/{cid}/files/f1/raw"
    quick, entered, go_on = readers.raw_rows, threading.Event(), threading.Event()

    def held(cur, table, limit=60):
        entered.set()
        go_on.wait(20)
        return quick(cur, table, limit)

    monkeypatch.setattr(ingest.readers, "raw_rows", held)
    older = Background(lambda: client.get(path))  # no X-Lane: nothing may replace it
    assert entered.wait(10)
    monkeypatch.setattr(ingest.readers, "raw_rows", quick)
    newer = Background(lambda: client.get(path, headers={"X-Lane": "preview"}))
    time.sleep(0.3)  # the newer request waits for the case; it has nobody to stop
    go_on.set()
    assert older.done().result.status_code == 200 and newer.done().result.status_code == 200
    assert older.result.json() == newer.result.json()


def test_reading_a_file_again_is_never_stopped_half_way(client, monkeypatch):
    """The raw table is gone (the database was deleted) and the request that reads the file again is
    replaced by a newer one on its lane: the reading goes on to its end, so the table is there for
    the newer request, and only then does the older request end as replaced."""
    cid = new_case(client)
    drop(client, cid, "dc_daily.csv")
    case = cases.get(cid)
    case.query("DROP TABLE x.raw_f1_0")
    path = f"/api/cases/{cid}/files/f1/raw"
    load, reads, go_on = readers.load_file, [], threading.Event()

    def slow_load(cur, *args, **kwargs):
        reads.append(args[1])
        go_on.wait(20)  # a large file: still being read when the newer request arrives
        return load(cur, *args, **kwargs)

    monkeypatch.setattr(ingest.readers, "load_file", slow_load)
    older = Background(lambda: client.get(path, headers={"X-Lane": "preview"}))
    wait_for_lane(case, "preview")
    first = case._lanes["preview"]
    newer = Background(lambda: client.get(path, headers={"X-Lane": "preview"}))
    deadline = time.monotonic() + 10
    while case._lanes.get("preview") is first and time.monotonic() < deadline:
        time.sleep(0.01)  # until the newer request has taken the lane and waits for the lock
    assert first.cancelled and reads == ["dc_daily.csv"]
    go_on.set()
    assert newer.done().result.status_code == 200 and newer.result.json()["n_rows"] == 226
    assert older.done().result.status_code == 499
    assert reads == ["dc_daily.csv"]  # read once, to the end
