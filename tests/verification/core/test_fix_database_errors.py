"""Fix 4: a database error that no router put into words is answered like any user error (400, plain
words through sqlutil.db_error), a replaced query keeps its quiet 499, and what is truly unexpected
- also the database's own faults - stays a 500 with a reference."""

from __future__ import annotations

import logging

import duckdb
import pytest

from app import cases, engine
from app.errors import UserError
from app.sqlutil import db_error, time_limit
from tests.helpers import SLOW_SQL, Background, add_table, wait_for_lane


@pytest.fixture
def cid(client) -> str:
    return client.post("/api/cases", json={"name": "Errors"}).json()["case"]["id"]


@pytest.fixture
def effects_path(cid) -> str:
    """A read route whose module call the tests replace with one that fails in the database."""
    nid = add_table(cases.get(cid), "ship ments", ["id", "units"], [["1", "5"], ["2", "x"]])
    return f"/api/cases/{cid}/nodes/{nid}/steps/effects"


def failing_with(monkeypatch, sql: str) -> None:
    monkeypatch.setattr(engine, "effects", lambda case, nid, lane=None: case.query(sql, lane=lane))


RAW = [
    ("SELECT CAST('abc' AS INTEGER)", 'The value "abc" cannot be read as a whole number.', None),
    ("SELECT nope FROM range(3)", 'There is no column called "nope".', None),  # "range" is not close to it: no hint
    ("SELECT rnge FROM range(3)", 'There is no column called "rnge".', 'Did you mean "range"?'),
    ("SELECT * FROM nothere", 'There is no table called "nothere".', None),
    ("SELECT 9223372036854775807 + 1", "A number became too large to work with.", "Cast to a decimal first: CAST(column AS DOUBLE)."),
    ("SELECT (SELECT * FROM range(3))", "More than one row returned by a subquery used as an expression - scalar subqueries can only return a single row.", None),
    ("SELECT sum(range), range FROM range(3)", "It mixes a total (such as sum or count) with values from single rows.", "For a total on every row: sum(x) OVER ()."),
    ("SELECT 1 +", "It stops too early, something is missing at the end.", None),
    # the database's own word for a blank never reaches the reader; a name in quotes is the user's and stays
    ("SELECT upper(NULL, 1)", '"upper" cannot be used with a blank value and a whole number.', "Cast the column first."),
    ("SELECT unnest(CAST(NULL AS INTEGER))", "UNNEST() can only be applied to lists, structs and blank, not INTEGER.", None),
    ('SELECT "NULL".x FROM range(3)', 'There is no table called "NULL".', None),
    ("SELECT range FROM range(3) WHERE sum(range) > 1", "A condition is tried on one row at a time, so it cannot hold a total (such as sum or count).", None),
    ("SELECT range FROM range(3) WHERE row_number() OVER () > 1", "A condition is tried on one row at a time, so it cannot hold a calculation across rows (OVER).", None),
]


@pytest.mark.parametrize("sql, message, hint", RAW)
def test_a_raw_database_error_is_answered_in_plain_words(client, effects_path, monkeypatch, caplog, sql, message, hint):
    with pytest.raises(duckdb.Error) as raw:  # what the database itself says, and what db_error makes of it
        duckdb.connect().execute(sql).fetchall()
    worded = db_error(raw.value)
    assert (worded.message, worded.hint) == (message, hint)
    failing_with(monkeypatch, sql)
    with caplog.at_level(logging.WARNING, logger="auger"):
        response = client.get(effects_path)
    assert response.status_code == 400 and response.headers["content-type"] == "application/json"
    assert response.json() == {"error": {"message": message, "hint": hint, "code": "bad_request"}}
    assert "Traceback" not in response.text and "Error:" not in response.text
    logged = [record for record in caplog.records if "database error on GET" in record.getMessage()]
    assert len(logged) == 1 and logged[0].exc_info and isinstance(logged[0].exc_info[1], duckdb.Error)  # the log knows where


def test_the_same_holds_for_a_call_that_changes_things(client, cid, effects_path, monkeypatch):
    def broken(case, budget_s=None):
        return case.query("SELECT CAST('12 units' AS DOUBLE)")

    monkeypatch.setattr(engine, "statuses", broken)
    response = client.post(f"/api/cases/{cid}/undo")
    assert response.status_code == 400
    assert response.json()["error"] == {"message": 'The value "12 units" cannot be read as a decimal number.', "hint": None, "code": "bad_request"}


def test_a_query_that_runs_out_of_time_says_so(client, effects_path, monkeypatch):
    def slow(case, nid, lane=None):
        with case.db() as cur, time_limit(cur, 0.05):
            return cur.execute(SLOW_SQL).fetchall()

    monkeypatch.setattr(engine, "effects", slow)
    response = client.get(effects_path)
    assert response.status_code == 400
    assert response.json()["error"] == {"message": "That took too long.", "hint": "Narrow it down with a filter first.", "code": "bad_request"}


def test_a_replaced_query_keeps_its_quiet_499(client, cid, effects_path, monkeypatch, caplog):
    failing_with(monkeypatch, SLOW_SQL)
    with caplog.at_level(logging.WARNING, logger="auger"):
        older = Background(lambda: client.get(effects_path, headers={"X-Lane": "preview"}))
        wait_for_lane(cases.get(cid), "preview")
        failing_with(monkeypatch, "SELECT 42")
        assert client.get(effects_path, headers={"X-Lane": "preview"}).status_code == 200
    answer = older.done().result
    assert answer.status_code == 499 and answer.json()["error"]["code"] == "cancelled"
    assert older.seconds < 5 and not caplog.records  # stopped at once, and nothing worth a line in the log


@pytest.mark.parametrize("fault", [duckdb.InternalException, duckdb.FatalException])
def test_the_databases_own_faults_stay_a_500_with_a_reference(client, effects_path, monkeypatch, caplog, fault):
    def broken(case, nid, lane=None):
        raise fault("INTERNAL Error: Attempted to dereference unique_ptr that is NULL!")

    monkeypatch.setattr(engine, "effects", broken)
    with caplog.at_level(logging.ERROR, logger="auger"):
        response = client.get(effects_path)
    error = response.json()["error"]
    assert response.status_code == 500 and error["code"] == "internal" and len(error["ref"]) == 8
    assert error["message"] == "Something went wrong on our side. Your work is safe." and "unique_ptr" not in response.text
    logged = [record for record in caplog.records if error["ref"] in record.getMessage()]
    assert len(logged) == 1 and isinstance(logged[0].exc_info[1], fault)


@pytest.mark.parametrize("unexpected", [RuntimeError("secret /Users/someone"), KeyError("units"), ZeroDivisionError()])
def test_anything_else_unexpected_stays_a_500_with_a_reference(client, effects_path, monkeypatch, caplog, unexpected):
    def broken(case, nid, lane=None):
        raise unexpected

    monkeypatch.setattr(engine, "effects", broken)
    with caplog.at_level(logging.ERROR, logger="auger"):
        response = client.get(effects_path)
    error = response.json()["error"]
    assert response.status_code == 500 and set(error) == {"message", "hint", "code", "ref"} and error["code"] == "internal"
    assert "secret" not in response.text and any(error["ref"] in record.getMessage() for record in caplog.records)


def test_a_user_error_is_untouched(client, effects_path, monkeypatch):
    def refused(case, nid, lane=None):
        raise UserError("Pick a column.", "Any column will do.", code="has_dependents", status=409, dependents=["n2"])

    monkeypatch.setattr(engine, "effects", refused)
    response = client.get(effects_path)
    assert response.status_code == 409
    assert response.json()["error"] == {"message": "Pick a column.", "hint": "Any column will do.", "code": "has_dependents", "dependents": ["n2"]}


def test_the_databases_word_for_a_blank_is_replaced_only_outside_quotes():
    said = db_error(Exception('Binder Error: Table "NULL" has a NULL in \'NULL\' where NULL is not allowed!'))
    assert said.message == 'Table "NULL" has a blank in \'NULL\' where blank is not allowed.'
    assert db_error(Exception("Invalid Input Error: NULLABLE columns stay as they are")).message == "NULLABLE columns stay as they are."


def test_a_sentence_of_the_database_keeps_a_word_it_writes_in_capitals():
    """After "... does not work: " the database's sentence starts small - but never as "gROUP BY"."""
    said = db_error(Exception("Binder Error: GROUP BY clause cannot contain window functions!"), "The filter")
    assert said.message == "The filter does not work: GROUP BY clause cannot contain window functions."
    said = db_error(Exception("Binder Error: Subquery returns 2 columns - expected 1"), "The filter")
    assert said.message == "The filter does not work: subquery returns 2 columns - expected 1."
    assert db_error(Exception("Binder Error: WHERE clause cannot contain aggregates!"), "The filter").message == (
        "The filter does not work: a condition is tried on one row at a time, so it cannot hold a total (such as sum or count)."
    )
