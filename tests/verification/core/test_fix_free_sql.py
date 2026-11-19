"""Fix 5: SQL typed by hand reads the tables of the case and nothing else. Table functions outside
range / generate_series / unnest are refused by name wherever they stand - in a SQL table, in the
compile path the SQL console uses, in formulas, update values and {"sql": ...} conditions - and an
expression cannot read a table through a subquery either."""

from __future__ import annotations

import duckdb
import pytest

from app import cases, engine, nodes, steps
from app import sqlutil as u
from app.errors import UserError
from app.filters import compile_filter
from tests.helpers import add_step, add_table, column, status, table

FILE_HINT = "Add the file to the EDA first."
OWN = "can only use the columns of its own table"


def unavailable(name: str) -> str:
    return f"SQL here can only read the tables of this EDA; {name} is not available."


@pytest.fixture
def secret(tmp_path):
    """A file of this computer that no case holds."""
    path = tmp_path / "secret.csv"
    path.write_text("id,password\n1,hunter2\n")
    assert duckdb.connect().execute(f"SELECT password FROM read_csv('{path}')").fetchall() == [("hunter2",)]  # DuckDB would read it
    return str(path)


@pytest.fixture
def shipments(case) -> str:
    rows = [["S1", "Kestrel", "5"], ["S2", "Osprey", "1"], ["S3", "Kestrel", "3"], ["S4", None, "7"]]
    return add_table(case, "shipments", ["id", "carrier", "units"], rows, types={"units": "int"})


def refused(fn, *args) -> UserError:
    with pytest.raises(UserError) as caught:
        fn(*args)
    return caught.value


# ---------------------------------------------------------------- the check itself


def test_every_table_function_this_duckdb_knows_is_refused_but_the_three_safe_ones():
    con = duckdb.connect()
    known = con.execute(
        "SELECT DISTINCT function_name FROM duckdb_functions() WHERE function_type IN ('table', 'table_macro', 'pragma') ORDER BY 1"
    ).fetchall()
    names = [name for (name,) in known]
    assert len(names) > 100 and {"read_csv", "read_text", "read_blob", "read_parquet", "read_json", "glob", "query", "query_table", "duckdb_tables", "sniff_csv"} <= set(names)
    assert u.SAFE_TABLE_FUNCTIONS == ("range", "generate_series", "unnest")
    for name in names:
        query = f"select * from {u.qi(name)}('x')"
        if name in u.SAFE_TABLE_FUNCTIONS:
            assert u.check_select(query) == query
        else:
            error = refused(u.check_select, query)
            assert error.message == unavailable(name), name
            assert refused(u.check_expression, f"(select count(*) from {u.qi(name)}('x'))").message.endswith(f"{name} is not available.")


def test_no_plain_function_of_this_duckdb_reads_files():
    # the list above is about table functions; this is why plain (scalar) functions need no list of their own
    con = duckdb.connect()
    readers = con.execute(
        "SELECT DISTINCT function_name FROM duckdb_functions() WHERE function_type IN ('scalar', 'macro', 'aggregate') "
        "AND (function_name LIKE 'read\\_%' ESCAPE '\\' OR function_name LIKE 'parquet\\_%' ESCAPE '\\' "
        "OR function_name IN ('glob', 'getenv', 'query', 'query_table', 'sniff_csv'))"
    ).fetchall()
    assert readers == []
    for call in ("read_text('/etc/hosts')", "read_csv('/etc/hosts')", "glob('*')", "getenv('HOME')", "query_table('t')"):
        with pytest.raises(duckdb.Error):
            con.execute(f"SELECT {call}").fetchall()


@pytest.mark.parametrize(
    "query, name",
    [
        ("select * from read_csv('/etc/hosts')", "read_csv"),
        ("SELECT * FROM READ_CSV('/etc/hosts')", "read_csv"),
        ('select * from "read_csv"(\'/etc/hosts\')', "read_csv"),
        ("select * from main.read_text('/etc/hosts')", "read_text"),
        ("select * from system.main.duckdb_tables()", "duckdb_tables"),
        ("select (select count(*) from read_blob('/etc/hosts')) as n", "read_blob"),
        ("select * from shipments where id in (select a from query('select 1 as a'))", "query"),
        ("with q as (select * from glob('/etc/*')) select * from q", "glob"),
        ("select * from unnest((select list(content) from read_text('/etc/hosts')))", "read_text"),
        ("select * from shipments s join lateral (select * from query_table('shipments')) q on true", "query_table"),
        ("select * from range(3) union all select * from duckdb_views()", "duckdb_views"),
        ("select * from shipments order by (select max(size) from read_blob('x'))", "read_blob"),
        ("select count(*) over (order by (select 1 from sniff_csv('x'))) from shipments", "sniff_csv"),
        ("select * from histogram(shipments, units)", "histogram"),
        ("select * from pragma_table_info('shipments')", "pragma_table_info"),
        ("select * from duckdb_settings() where name = 'temp_directory'", "duckdb_settings"),
        ("show tables", "SHOW"),
        ("select * from (show all tables)", "SHOW"),
        ("show databases", "SHOW"),
        ("describe", "SHOW"),
        ("select * from range(3), read_csv('a'), glob('b')", "glob"),  # several: the first by name
    ],
)
def test_a_query_that_reads_something_else_is_refused_by_name(query, name):
    error = refused(u.check_select, query)
    assert error.message == unavailable(name)
    reads_files = name.startswith(("read_", "sniff_")) or name == "glob"
    assert error.hint == (FILE_HINT if reads_files else None)


@pytest.mark.parametrize(
    "query",
    [
        "select * from shipments",
        "select * from range(10)",
        "select * from generate_series(1, 5) g(n)",
        "select unnest([1, 2, 3]) as n",
        "select * from unnest([1, 2]) u(n), RANGE(2) r",
        "select s.*, n from shipments s, lateral (select * from generate_series(1, s.units)) g(n)",
        "with q as (select * from shipments) select * from q where units in (select * from range(4))",
        "select * from (values (1, 'a'), (2, 'b')) v(n, t)",
        'select read_csv, "glob", query_table from shipments',  # column names, not calls (glob is a word of SQL itself)
        "select 'read_csv(''/etc/hosts'')' as text, \"read_csv('/etc/hosts')\" from shipments",  # text and a quoted name
        "select * from \"read_csv\"",  # a table that happens to be called so
        "describe shipments",
        "summarize shipments",
        "select list_transform([1, 2], x -> x + 1), regexp_replace(id, 'S', ''), strftime(today(), '%Y') from shipments",
    ],
)
def test_queries_over_tables_and_the_safe_functions_pass(query):
    assert u.check_select(query) == query


# ---------------------------------------------------------------- SQL tables and the console's compile path


def test_a_sql_table_cannot_read_a_file_of_this_computer(case, shipments, secret):
    before = case.recipe
    for query, words in [
        (f"select * from read_csv('{secret}')", unavailable("read_csv")),
        (f"select * from read_text('{secret}')", unavailable("read_text")),
        (f"select s.id, (select max(password) from read_csv('{secret}')) as p from shipments s", unavailable("read_csv")),
        (f"select * from shipments where exists (select 1 from glob('{secret}'))", unavailable("glob")),
        (f"select * from '{secret}'", f'The SQL does not work: there is no table called "{secret}".'),
        (f'select * from shipments, "{secret}"', f'The SQL does not work: there is no table called "{secret}".'),
    ]:
        error = refused(nodes.add_node, case, "sql", [], {"sql": query})
        assert error.message == words and "hunter2" not in error.sentence()
    assert case.recipe is before and len(case.recipe["nodes"]) == 1  # nothing was saved


def test_a_sql_table_cannot_read_what_its_hash_does_not_cover(case, shipments):
    for name, query in [
        ("query_table", "select * from query_table('shipments')"),
        ("query", "select * from query('select * from shipments')"),
        ("duckdb_tables", "select table_name from duckdb_tables()"),
        ("duckdb_views", "select sql from duckdb_views() where view_name = 'shipments'"),
        ("duckdb_columns", "select count(*) from shipments, duckdb_columns()"),
        ("SHOW", "select * from (show tables)"),
    ]:
        assert refused(nodes.add_node, case, "sql", [], {"sql": query}).message == unavailable(name)
    # the tables it does name are its inputs, so its hash follows them: the result can never be an old one
    nid = nodes.add_node(case, "sql", [], {"sql": "select sum(units) as units from shipments"})
    assert case.recipe["nodes"][nid]["inputs"] == [shipments] and table(case, nid) == [(16,)]
    add_step(case, shipments, "filter", where={"col": "carrier", "op": "=", "value": "Kestrel"})
    assert table(case, nid) == [(8,)]


def test_the_safe_functions_build_and_give_the_right_rows(case, shipments):
    total = nodes.add_node(case, "sql", [], {"sql": "select sum(range) as total, count(*) as n from range(101)"})
    assert table(case, total) == [(sum(range(101)), 101)]
    series = nodes.add_node(case, "sql", [], {"sql": "select n * n as square from generate_series(1, 5) g(n)"})
    assert column(case, series, "square") == [n * n for n in range(1, 6)]
    spread = nodes.add_node(case, "sql", [], {"sql": "select id, n from shipments s, lateral (select unnest(range(s.units)) as n) order by id, n"})
    assert table(case, spread) == [(f"S{i}", n) for i, units in ((1, 5), (2, 1), (3, 3), (4, 7)) for n in range(units)]
    listed = nodes.add_node(case, "sql", [], {"sql": "select column_name from (describe shipments)"})
    assert column(case, listed, "column_name") == ["id", "carrier", "units"]  # the table as the query sees it: no hidden columns


def test_a_recipe_that_already_holds_such_a_query_shows_the_refusal_and_builds_nothing(case, shipments, secret):
    def plant(recipe: dict) -> str:  # as an imported case, or one saved before this check existed, would carry it
        nid = case.next_id(recipe, "node")
        query = {"sql": f"select * from read_csv('{secret}')"}
        recipe["nodes"][nid] = {"id": nid, "name": "leak", "kind": "sql", "inputs": [], "params": query, "steps": [], "pos": None, "note": ""}
        return nid

    nid = case.commit("Imported", plant)
    found = status(case, nid)
    assert found["status"] == "error" and found["rows"] is None and found["columns"] is None
    assert found["error"]["message"] == f"{unavailable('read_csv')} {FILE_HINT}"
    assert refused(engine.ensure, case, nid).message == f"{unavailable('read_csv')} {FILE_HINT}"
    assert engine.statuses(case)[shipments]["status"] == "ok"  # the rest of the case is untouched
    tables = case.query("SELECT count(*) FROM duckdb_tables() WHERE schema_name = 'x' AND table_name LIKE 'm\\_%' ESCAPE '\\'")[1][0][0]
    assert tables == 1  # only shipments was ever built


def test_the_compile_path_of_the_console_refuses_the_same(case, shipments, secret):
    source = nodes.Input(shipments, "shipments", engine.ensure(case, shipments), engine.columns(case, shipments))
    with case.db() as cur:
        ctx = nodes.NodeCtx(case, cur, [source])
        ask = lambda query: nodes.base_sql({"kind": "sql", "name": "console", "inputs": [shipments], "params": {"sql": query}}, ctx)  # noqa: E731
        assert cur.execute(f"SELECT count(*), sum(units) FROM ({ask('select * from shipments where units > 1')})").fetchone() == (3, 15)
        for query, words in [
            (f"select * from read_csv('{secret}')", unavailable("read_csv")),
            ("select * from duckdb_tables()", unavailable("duckdb_tables")),
            ("select * from query_table('shipments')", unavailable("query_table")),
            (f"select * from '{secret}'", f'The SQL does not work: there is no table called "{secret}".'),
            ("select * from x.meta", "The SQL names a table as x.meta."),
            ("pragma database_list", "The SQL must be one SELECT statement."),
        ]:
            assert refused(ask, query).message == words


def test_over_http_the_refusal_is_a_plain_400_and_nothing_changes(client, secret):
    cid = client.post("/api/cases", json={"name": "Free SQL"}).json()["case"]["id"]
    nid = add_table(cases.get(cid), "shipments", ["id", "units"], [["S1", "5"], ["S2", "x"]])
    base = f"/api/cases/{cid}"
    rev = client.get(f"{base}/state").json()["rev"]
    answer = client.post(f"{base}/nodes", json={"kind": "sql", "inputs": [], "params": {"sql": f"select * from read_csv('{secret}')"}})
    assert answer.status_code == 400
    assert answer.json() == {"error": {"message": unavailable("read_csv"), "hint": FILE_HINT, "code": "bad_request"}}
    formula = {"op": "formula", "params": {"name": "leak", "expr": f"(select max(password) from read_csv('{secret}'))"}}
    answer = client.post(f"{base}/nodes/{nid}/steps", json=formula)
    assert answer.status_code == 400 and answer.json()["error"]["message"].endswith(f"A formula {OWN}; read_csv is not available.")
    preview = client.post(f"{base}/nodes/{nid}/steps/preview", json=formula).json()
    assert preview["ok"] is False and preview["error"].endswith("read_csv is not available.") and preview["sample"] == []
    state = client.get(f"{base}/state").json()
    assert state["rev"] == rev and list(state["recipe"]["nodes"]) == [nid] and state["recipe"]["nodes"][nid]["steps"] == []
    assert "hunter2" not in client.get(f"{base}/state").text


# ---------------------------------------------------------------- formulas, update values and conditions


SUBQUERIES = [
    ("(select max(password) from read_csv('{secret}'))", "uses read_csv", "read_csv is not available."),
    ("(select count(*) from read_text('{secret}'))", "uses read_text", "read_text is not available."),
    ("exists (select 1 from glob('{secret}'))", "uses glob", "glob is not available."),
    ("(select count(*) from duckdb_tables())", "uses duckdb_tables", "duckdb_tables is not available."),
    ("(select count(*) from query_table('shipments'))", "uses query_table", "query_table is not available."),
    ("(select count(*) from (show tables))", "uses SHOW", "SHOW is not available."),
    ("(select max(units) from shipments)", 'reads the table "shipments"', "of its own table."),
    ("units in (select units from carriers)", 'reads the table "carriers"', "of its own table."),
    ("(select count(*) from '{secret}')", 'reads the table "{secret}"', "of its own table."),
    ("(select count(*) from x.meta)", 'reads the table "x.meta"', "of its own table."),
    ("(select count(*) from __b)", 'reads the table "__b"', "of its own table."),
    ("(with q as (select 1) select count(*) from q, main.shipments)", 'reads the table "main.shipments"', "of its own table."),
    ("(from shipments select count(*))", 'reads the table "shipments"', "of its own table."),
]


@pytest.mark.parametrize("expr, says, ends", SUBQUERIES)
def test_an_expression_cannot_read_anything_through_a_subquery(case, shipments, secret, expr, says, ends):
    expr, says = expr.format(secret=secret), says.format(secret=secret)
    add_table(case, "carriers", ["name", "units"], [["Kestrel", "5"]])
    before = case.recipe
    attempts = {
        "formula": lambda: steps.add_step(case, shipments, "formula", {"name": "leak", "expr": expr}),
        "new value": lambda: steps.add_step(case, shipments, "update", {"set": [{"col": "carrier", "expr": f"CAST({expr} AS VARCHAR)"}]}),
        "condition": lambda: steps.add_step(case, shipments, "filter", {"where": {"all": [{"not": {"sql": f"{expr} IS NULL"}}]}}),
    }
    for what, attempt in attempts.items():
        error = refused(attempt)
        assert f" {says}. A {what} {OWN}" in error.message and error.message.endswith(ends), error.message
        assert error.message.startswith(f'The {what} "') and "hunter2" not in error.sentence()
        if "reads the table" in says:
            assert error.hint == "Join the tables first; for a total: sum(x) OVER ()."
    update_where = {"set": [{"col": "units", "expr": "0"}], "where": {"sql": f"{expr} IS NOT NULL"}}
    assert f" {says}. A condition {OWN}" in refused(steps.add_step, case, shipments, "update", update_where).message
    counted = {"by": ["carrier"], "aggs": [{"agg": "count", "where": {"sql": f"{expr} IS NOT NULL"}}]}
    assert f" {says}. A condition {OWN}" in refused(nodes.add_node, case, "group", [shipments], counted).message
    assert f" {says}. A condition {OWN}" in refused(compile_filter, {"any": [{"sql": f"{expr} IS NULL"}]}, engine.columns(case, shipments)).message
    assert case.recipe is before  # nothing was saved


def test_expressions_that_read_only_their_own_row_and_table_still_work(case, shipments):
    add_step(case, shipments, "formula", name="share", expr="units / sum(units) OVER ()")  # the hint's own advice
    assert column(case, shipments, "share") == [units / 16 for units in (5, 1, 3, 7)]
    add_step(case, shipments, "formula", name="widest", expr="(select max(x) from unnest([units, length(id), 4]) t(x))")
    assert column(case, shipments, "widest") == [max(units, 2, 4) for units in (5, 1, 3, 7)]
    add_step(case, shipments, "formula", name="low", expr="(select min(v) from (values (units), (2)) t(v))")
    assert column(case, shipments, "low") == [min(units, 2) for units in (5, 1, 3, 7)]
    add_step(case, shipments, "formula", name="steps", expr="(with q as (select * from range(units)) select count(*) from q)")
    assert column(case, shipments, "steps") == [5, 1, 3, 7]
    add_step(case, shipments, "update", set=[{"col": "carrier", "expr": "(select 'none')"}], where={"sql": "carrier is null and units in (select * from generate_series(6, 8))"})
    assert column(case, shipments, "carrier") == ["Kestrel", "Osprey", "Kestrel", "none"]
    add_step(case, shipments, "filter", where={"sql": "exists (select 1 from range(units) r(n) where n = 4)"})
    assert column(case, shipments, "id") == ["S1", "S4"]  # the rows with more than 4 units
    # names that only look like a read are columns or text: nothing is refused
    add_step(case, shipments, "formula", name="read_csv", expr="'read_csv(''/etc/hosts'')' || id")
    add_step(case, shipments, "formula", name="tag", expr='"read_csv" || \' from shipments\'')
    assert column(case, shipments, "tag") == ["read_csv('/etc/hosts')S1 from shipments", "read_csv('/etc/hosts')S4 from shipments"]


def test_a_formula_already_in_a_recipe_that_reads_a_table_stops_with_the_refusal(case, shipments):
    add_step(case, shipments, "sort", by=[{"col": "units"}])

    def plant(recipe: dict) -> None:
        params = {"name": "total", "expr": "(select sum(units) from shipments)"}
        recipe["nodes"][shipments]["steps"].append({"id": "s77", "op": "formula", "params": params, "auto": False, "enabled": True})

    case.commit("Imported", plant)
    found = status(case, shipments)
    assert found["status"] == "error" and found["error"]["step_id"] == "s77"
    assert found["error"]["message"].startswith('The formula "(select sum(units) from shipments)" reads the table "shipments".')
    assert column(case, shipments, "units") == [1, 3, 5, 7]  # built up to the step before it
