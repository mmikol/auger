"""The DuckDB settings of SPEC 1.4 are in force on every connection the core opens: the database of
a case (also after it had to be recreated) and the scratch database that only reads SQL text."""

import threading

import duckdb
import pytest

from app import sqlutil
from app.config import settings

NAMES = ("threads", "memory_limit", "autoinstall_known_extensions", "autoload_known_extensions",
         "preserve_insertion_order", "ieee_floating_point_ops", "TimeZone")  # fmt: skip
WANTED = {
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
    "preserve_insertion_order": True,
    "ieee_floating_point_ops": False,
    "TimeZone": "UTC",
}
BEHAVIOUR = (
    "SELECT 1 / 0, 1.5 / 0, 0.0 / 0, sum(v) FROM (VALUES (1.0), (CAST('nan' AS DOUBLE) / 0)) t(v)",
    "SELECT CAST(CAST(TIMESTAMPTZ '2026-03-09 10:00:00+02' AS TIMESTAMP) AS VARCHAR)",
)


def in_force(cur) -> dict:
    return {name: cur.execute(f"SELECT current_setting('{name}')").fetchone()[0] for name in NAMES}


def check(cur, threads: int) -> None:
    found = in_force(cur)
    assert {name: found[name] for name in WANTED} == WANTED
    assert found["threads"] == threads
    limit = cur.execute("SELECT current_setting('memory_limit')").fetchone()[0]
    scratch = sqlutil.connect()
    try:  # DuckDB prints the limit in its own units ("953.6 MiB" for "1GB"): compare with a connection made the same way
        scratch.execute(f"SET memory_limit = '{settings.MEMORY}'")
        assert limit == scratch.execute("SELECT current_setting('memory_limit')").fetchone()[0]
    finally:
        scratch.close()
    # a division by zero is blank, never infinity, and one bad value does not turn a total into "not a number"
    assert cur.execute(BEHAVIOUR[0]).fetchone() == (None, None, None, 1.0)
    assert cur.execute(BEHAVIOUR[1]).fetchone() == ("2026-03-09 08:00:00",)


def test_the_settings_are_in_force_on_every_cursor_of_a_case(case, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")  # whatever the computer's own zone is
    case.close()
    check(case.cursor(), settings.THREADS)
    with case.db() as cur:
        check(cur, settings.THREADS)
    seen = []
    worker = threading.Thread(target=lambda: seen.append(in_force(case.cursor())))  # a request thread
    worker.start()
    worker.join()
    assert seen == [in_force(case.cursor())]


def test_the_settings_follow_the_configuration(case, monkeypatch):
    case.close()
    monkeypatch.setattr(settings, "THREADS", 1)
    monkeypatch.setattr(settings, "MEMORY", "600MB")
    check(case.cursor(), 1)
    assert "572" in case.query("SELECT current_setting('memory_limit')")[1][0][0]  # 600 MB as DuckDB prints it


def test_a_recreated_database_has_the_settings_too(case):
    case.query("CREATE TABLE x.t AS SELECT 1 AS a")
    case.close()
    (case.dir / "db.duckdb").write_bytes(b"this is not a database")
    check(case.cursor(), settings.THREADS)


def test_the_scratch_database_that_reads_sql_text_has_them(monkeypatch):
    sqlutil.check_select("select 1")  # opens it
    with sqlutil._scratch_lock:
        check(sqlutil._scratch, 1)  # it never holds data: one thread is plenty, whatever the configuration allows


def test_no_extension_is_fetched_or_loaded_on_the_side(case):
    with pytest.raises(duckdb.Error) as caught:
        case.query("SELECT * FROM 'https://example.invalid/data.parquet'")  # needs httpfs, which is not built in
    assert "httpfs" in str(caught.value)  # refused for want of the extension, without going out to get it
    loaded = case.query("SELECT extension_name FROM duckdb_extensions() WHERE loaded AND extension_name = 'httpfs'")[1]
    assert loaded == []


def test_connect_can_only_ask_for_fewer_threads(monkeypatch):
    monkeypatch.setattr(settings, "THREADS", 2)
    for asked, got in ((None, 2), (1, 1), (64, 2), (0, 1)):
        con = sqlutil.connect(threads=asked)
        try:
            assert con.execute("SELECT current_setting('threads')").fetchone()[0] == got
        finally:
            con.close()


# ---------------------------------------------------------------- a memory setting DuckDB cannot read

UNREADABLE = ["plenty", "2", "80%", "0", "2GB; DROP TABLE t"]


@pytest.mark.parametrize("value", UNREADABLE)
def test_a_memory_setting_the_database_cannot_use_is_refused_at_start_up(monkeypatch, value):
    from app import config

    monkeypatch.setenv("AUGER_MEMORY", value)
    with pytest.raises(config.BadSetting) as refused:
        config.load()
    message = str(refused.value)
    assert message == (
        f'The memory setting AUGER_MEMORY is "{value}", which the database cannot work with. '
        "Set it to an amount of memory such as 2GB or 800MB (or remove it), then start Auger again."
    )
    assert config.memory_problem(value) == message


@pytest.mark.parametrize("value", ["2GB", "800MB", "512 MiB", "1.5 GiB", " 2gb "])
def test_the_usual_ways_to_write_an_amount_of_memory_are_accepted(monkeypatch, value):
    from app import config

    monkeypatch.setenv("AUGER_MEMORY", value)
    assert config.load().MEMORY == value and config.memory_problem(value) is None
    monkeypatch.delenv("AUGER_MEMORY")
    assert config.load().MEMORY == "2GB"


def test_the_app_does_not_start_with_such_a_setting_and_says_why_without_a_traceback(tmp_path):
    import os
    import subprocess
    import sys

    env = {**os.environ, "AUGER_MEMORY": "plenty", "AUGER_DATA": str(tmp_path)}
    done = subprocess.run([sys.executable, "-c", "import app.main"], env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 1 and done.stdout == ""
    assert done.stderr.strip() == (
        'The memory setting AUGER_MEMORY is "plenty", which the database cannot work with. '
        "Set it to an amount of memory such as 2GB or 800MB (or remove it), then start Auger again."
    )


@pytest.mark.parametrize("value", ["plenty", "80%"])
def test_such_a_setting_never_deletes_the_database_of_a_case(case, monkeypatch, value):
    """Opening failed, the failure was taken for a damaged file, and db.duckdb was deleted - for every case opened."""
    from app.errors import UserError

    case.query("CREATE TABLE x.kept AS SELECT 42 AS a")
    case.memo["engine"] = "remembered"
    case.close()
    size = (case.dir / "db.duckdb").stat().st_size
    monkeypatch.setattr(settings, "MEMORY", value)
    for _ in range(2):
        with pytest.raises(UserError) as refused:
            case.query("SELECT 1")
        assert refused.value.message.startswith(f'The memory setting AUGER_MEMORY is "{value}", which the database cannot work with.')
    assert (case.dir / "db.duckdb").stat().st_size == size and case.memo == {"engine": "remembered"}
    monkeypatch.setattr(settings, "MEMORY", "1GB")
    assert case.query("SELECT a FROM x.kept")[1] == [(42,)]  # the setting corrected, everything is still there


def test_the_api_says_what_is_wrong_with_the_setting(client, monkeypatch):
    from app import cases

    cid = client.post("/api/cases", json={"name": "x"}).json()["case"]["id"]
    cases.get(cid).query("CREATE TABLE x.kept AS SELECT 1 AS a")
    cases.get(cid).close()
    monkeypatch.setattr(settings, "MEMORY", "plenty")
    answer = client.post(f"/api/cases/{cid}/paste", json={"text": "a\tb\n1\t2\n"})
    assert answer.status_code == 400 and "AUGER_MEMORY" in answer.json()["error"]["message"]
    monkeypatch.setattr(settings, "MEMORY", "1GB")
    assert cases.get(cid).query("SELECT a FROM x.kept")[1] == [(1,)]
