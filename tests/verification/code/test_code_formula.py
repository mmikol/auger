"""The formula translator (SPEC 33, app/codegen_formula.py): a DuckDB expression written as pandas.

The engine is the reference. Each formula is run by DuckDB (with the settings the app runs it
with) on a small made-up table that has blanks in every column, and its translation is run by
pandas on the frame the app hands Python code (app/pyframes.py). Both must give the same values,
row by row, and the same type once the engine reads the pandas column back. Formulas the engine
refuses on some rows (the square root of a negative number) are compared on the other rows.

    every insert of the formula box (GET /api/functions: functions.BUILTIN), over columns named
    after its placeholders (text, value, other, whole, category, day, moment, items, items2,
    pairs, record, json)
    operators, CASE, CAST, IN, BETWEEN, IS NULL, LIKE / ILIKE, COALESCE, windows, literals of
    every type, quoted names with spaces and accents, nested formulas
    every yes / no formula also as a mask (condition), where a blank counts as no
    saved formulas and named values of a recipe; refusals that name the function
"""

from __future__ import annotations

import math

import duckdb
import numpy as np
import pandas as pd
import pyarrow as pa
import pytest

from app import codegen_formula as cf
from app import functions, pyframes
from app.errors import UserError
from app.sqlutil import connect

ROWS = """
SELECT * FROM (VALUES
 (1, 'Hello World', 3.5::DOUBLE, 2.0::DOUBLE, 7::BIGINT, 'a', DATE '2026-03-15', TIMESTAMP '2026-03-15 14:30:00', [3, 1, 2]::INTEGER[], [2, 9]::INTEGER[],
  map(['a', 'b'], [1, 2]), {'a': 1, 'b': 'x'}, '{"a": {"b": "c"}}', 12.5::DOUBLE, 3::INTEGER, 19.99::DECIMAL(10,2), TRUE, 'Ünï cödé', 'yes', '2026-03-01', '42'),
 (2, '  a   b ', -1.25::DOUBLE, 0.0::DOUBLE, -7::BIGINT, 'a', DATE '2024-02-29', TIMESTAMP '2024-02-29 23:59:59', [5, NULL, 1]::INTEGER[], []::INTEGER[],
  map(['b'], [5]), {'a': 2, 'b': NULL}, '{"a": {"b": 1}}', -0.5::DOUBLE, -2::INTEGER, 0.10::DECIMAL(10,2), FALSE, 'it''s', 'no', 'bad', ' 7 '),
 (3, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL),
 (4, 'kitten é ß', 10.0::DOUBLE, 4.0::DOUBLE, 0::BIGINT, 'b', DATE '1999-12-31', TIMESTAMP '1999-12-31 00:00:00.5', []::INTEGER[], [1]::INTEGER[],
  map(['a'], [7]), {'a': NULL, 'b': 'y'}, '{"a": 3}', 0.0::DOUBLE, 0::INTEGER, -5.55::DECIMAL(10,2), NULL, 'x"y', 'n', '1999-12-31', 'x'),
 (5, 'World', 2.5::DOUBLE, NULL, 12::BIGINT, NULL, DATE '2026-01-31', TIMESTAMP '2026-01-31 08:00:00', [2, 2]::INTEGER[], NULL,
  map(['z'], [0]), NULL, '{"a": {"b": "d"}}', 100.0::DOUBLE, 7::INTEGER, 1000.00::DECIMAL(10,2), TRUE, '', 'Y', '2026-02-29', '1e3'),
 (6, 'ab', 0.5::DOUBLE, 2.5::DOUBLE, 3::BIGINT, 'b', DATE '2026-03-16', TIMESTAMP '2026-03-16 00:00:00', [9]::INTEGER[], [9, 3]::INTEGER[],
  map(['a', 'c'], [1, 3]), {'a': 5, 'b': 'z'}, '[]', 3.0::DOUBLE, 1::INTEGER, 2.50::DECIMAL(10,2), FALSE, 'ABC', '', '2026-12-31', '-3')
) t(__ord, text, value, other, whole, category, day, moment, items, items2, pairs, record, json, "a b", small, amount, flag, "Ünï", word, datetext, numtext)
"""

EXPRESSIONS = [
    '"a b" * 2', '"a b" + small', "small + 1", "small * small", "small / 2", "small / 0", "small // 2", "small % 2", "amount * 2",
    "amount + 1.5", "amount * 1.1", "amount > 10", "amount + small", '"a b" / small', '-"a b"', "small * 1.609344", "whole * 0.5",
    "value > 2 AND flag", "value > 2 OR flag", "NOT flag", "NOT (value > 2) OR flag IS NULL", "flag IS NOT NULL", "text IS NULL OR text = ''",
    "CASE WHEN value > 3 THEN 'big' WHEN value > 1 THEN 'mid' END", "CASE WHEN value > 3 THEN 1 WHEN value > 1 THEN 2.5 ELSE 0 END",
    "CASE category WHEN 'a' THEN 1 WHEN 'b' THEN 2 ELSE 3 END", "CASE WHEN flag THEN amount ELSE 0 END",
    "CASE WHEN value IS NULL THEN NULL ELSE whole END", 'if(flag, text, "Ünï")', 'coalesce(value, "a b", 0)', "coalesce(text, \"Ünï\", '?')",
    "coalesce(day, DATE '2000-01-01')", "nullif(category, 'a')", "category IN ('a', 'c')", "category NOT IN ('a', 'c')",
    "category IN ('a', NULL)", "category NOT IN ('a', NULL)", "whole IN (7, 12)", "small IN (whole, 1)", "value BETWEEN 1 AND 4",
    "value NOT BETWEEN 1 AND 4", "day BETWEEN '2026-01-01' AND '2026-12-31'", "day > '2026-01-01'", "moment >= DATE '2026-01-01'",
    "moment < '2026-03-15 14:30:00'", "day = moment", "text LIKE 'W%'", "text LIKE '%ld'", "text LIKE '%e%'", "text NOT LIKE '%o%'",
    "text ILIKE 'w%'", "text LIKE 'a_b%'", "text ILIKE '%É%'", "\"Ünï\" = 'it''s'", "\"Ünï\" || '!' || text", "text || 1 || 2.5 || value",
    "text || day", "text || flag", "lower(\"Ünï\") = 'ünï cödé'", "upper(text) <> text", 'length("Ünï") > 3', "CAST(small AS VARCHAR)",
    "CAST(value AS VARCHAR)", "CAST(amount AS VARCHAR)", "CAST(day AS VARCHAR)", "CAST(moment AS VARCHAR)", "CAST(flag AS VARCHAR)",
    "CAST(value AS INTEGER)", "CAST(amount AS INTEGER)", "CAST(amount AS DOUBLE)", "CAST(small AS DOUBLE)", "CAST(small AS DECIMAL(10,3))",
    "CAST(value AS DECIMAL(10,1))", "TRY_CAST(numtext AS INTEGER)", "TRY_CAST(numtext AS DOUBLE)", "TRY_CAST(word AS BOOLEAN)",
    "TRY_CAST(datetext AS DATE)", "TRY_CAST(datetext AS TIMESTAMP)", "CAST(day AS TIMESTAMP)", "CAST(moment AS DATE)",
    "CAST(small AS BOOLEAN)", "CAST(flag AS INTEGER)", "small::BIGINT", "numtext::VARCHAR", "1", "'x'", "NULL", "TRUE", "2.5",
    "DATE '2026-01-01'", "TIMESTAMP '2026-01-01 10:00:00'", "10000000000000000000000", "-7", "day + 7", "day - 1",
    "day - DATE '2026-01-01'", "day - day", "moment + INTERVAL 1 DAY", "moment - INTERVAL 30 MINUTE", "moment + INTERVAL 2 MONTH",
    "day + INTERVAL 1 YEAR", "day + INTERVAL (small) DAY", "year(day) * 100 + month(day)", "date_part('year', moment)",
    "extract(month FROM day)", "date_part('dow', day)", "date_part('isodow', day)", "date_part('week', day)", "date_part('quarter', moment)",
    "date_part('epoch', moment)", "date_diff('day', day, DATE '2026-12-25')", "date_diff('month', day, DATE '2026-12-25')",
    "date_diff('year', moment, TIMESTAMP '2030-01-01 00:00:00')", "date_diff('hour', moment, moment + INTERVAL 5 HOUR)",
    "date_trunc('year', day)", "date_trunc('quarter', moment)", "date_trunc('week', day)", "date_trunc('minute', moment)", "monthname(day)",
    "dayname(moment)", "strftime(moment, '%d/%m/%Y %H:%M')", "last_day(moment)", "epoch_ms(moment)", "time_bucket(INTERVAL 1 MONTH, moment)",
    "time_bucket(INTERVAL 7 DAY, day)", "sum(value) OVER ()", "avg(value) OVER (PARTITION BY category)", "count(*) OVER (PARTITION BY category)",
    "count(text) OVER (PARTITION BY category)", "max(day) OVER (PARTITION BY category)", "sum(value) OVER (ORDER BY day)",
    "sum(value) OVER (PARTITION BY category ORDER BY small ROWS BETWEEN 1 PRECEDING AND CURRENT ROW)", "value - avg(value) OVER ()",
    "value / sum(value) OVER (PARTITION BY category)", "row_number() OVER (ORDER BY value DESC NULLS LAST)",
    "rank() OVER (ORDER BY category NULLS FIRST)", "lag(text, 2, 'none') OVER (ORDER BY small DESC)", "lead(day) OVER (ORDER BY small DESC)",
    "first_value(value) OVER (PARTITION BY category ORDER BY value DESC)", "median(small) OVER (PARTITION BY flag)",
    "count(DISTINCT category) OVER ()", "round(value * 1.5, 2)", "round(amount, 1)", "round(small, -1)", 'abs(small) + ceil(value) - floor("a b")',
    "greatest(small, whole, 5)", "least(day, DATE '2025-01-01')",
    "CASE WHEN regexp_matches(text, '^[A-Z]') THEN upper(left(text, 3)) ELSE lower(text) END", "coalesce(nullif(trim(text), ''), 'blank')",
    "concat(text, '-', small)", "concat_ws('/', text, category, NULL)", "replace(lower(text), 'o', '0') || '#' || CAST(whole AS VARCHAR)",
    "list_contains(items, small)", "len(items) > 1", "items[2]", "items[-1]", "record.b", "record.a + 1", "pairs['a']",
    "json_extract_string(json, '$.a')", "list_transform(items, lambda x: x * small)", "list_filter(items, lambda x: x > small)",
    "list_sum(list_transform(items, lambda x: x + 1))", "\"a b\" > 0 AND (small < 3 OR category = 'b') AND NOT flag",
]  # fmt: skip
CHANGES = ("random", "uuid", "current_")  # values that differ from run to run: only the type is compared
ALIKE = {"JSON": "VARCHAR", "UUID": "VARCHAR", "HUGEINT": "DECIMAL(38,0)"}  # how a type comes back from Arrow (SPEC 33)
OWN_ORDER = ("list_distinct", "list_intersect")  # DuckDB gives these lists in an order of its own


@pytest.fixture(scope="module")
def con() -> duckdb.DuckDBPyConnection:
    con = connect(threads=1)
    con.execute(f"CREATE TABLE rows AS {ROWS}")
    con.execute("CREATE TABLE src AS SELECT * EXCLUDE (__ord), CAST(__ord AS VARCHAR) AS __rid, __ord FROM rows")
    return con


def _columns(con) -> list[dict]:
    return [{"name": row[0], "type": row[1]} for row in con.execute("DESCRIBE src").fetchall() if row[0] not in ("__rid", "__ord")]


def _engine(con, expr: str) -> tuple[list[int], list, str]:
    """(the rows the engine works the formula out on, its values there, its type)."""
    kind = con.execute(f"DESCRIBE SELECT (\n{expr}\n) AS x FROM src").fetchall()[0][1]
    rows = [row[0] for row in con.execute("SELECT __ord FROM src ORDER BY __ord").fetchall()]
    try:
        return rows, [row[0] for row in con.execute(f"SELECT (\n{expr}\n) FROM src ORDER BY __ord").fetchall()], kind
    except duckdb.Error:
        kept = []
        for row in rows:
            try:
                con.execute(f"SELECT (\n{expr}\n) FROM src WHERE __ord = {row}").fetchall()
                kept.append(row)
            except duckdb.Error:
                pass
        assert kept, f"the engine refuses {expr} on every row"
        where = f"__ord IN ({', '.join(map(str, kept))})"
        return kept, [row[0] for row in con.execute(f"SELECT (\n{expr}\n) FROM src WHERE {where} ORDER BY __ord").fetchall()], kind


def _pandas(con, code: str, helpers: list[str], rows: list[int]):
    where = f"__ord IN ({', '.join(map(str, rows))})"
    df = pyframes.frame(con.execute(f"SELECT * FROM src WHERE {where} ORDER BY __ord").to_arrow_table())
    space = {"pd": pd, "np": np, "pa": pa}
    for text in helpers:
        exec(text, space)  # noqa: S102 - the code under test
    space["df"] = df
    found = eval(code, space)  # noqa: S307
    assert isinstance(found, pd.Series) and list(found.index) == list(df.index), "not a Series on the frame's index"
    return found


def _back(series: pd.Series) -> tuple[str, list]:
    """The pandas column as the app reads it back: (DuckDB type, values)."""
    arrow = pa.Table.from_pandas(pd.DataFrame({"x": series}), preserve_index=False)
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")
    return con.execute("DESCRIBE SELECT x FROM arrow").fetchall()[0][1], [row[0] for row in con.execute("SELECT x FROM arrow").fetchall()]


def _alike(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return (math.isnan(a) and math.isnan(b)) or math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_alike(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_alike(a[key], b[key]) for key in a)
    return type(a) is type(b) and a == b


def _same_as_engine(con, expr: str) -> str:
    rows, want, kind = _engine(con, expr)
    code, helpers = cf.to_pandas(expr, _columns(con))
    assert "sql(" not in code and "duckdb" not in code and all("duckdb" not in text for text in helpers)
    got_kind, got = _back(_pandas(con, code, helpers, rows))
    assert got_kind == ALIKE.get(kind, kind), f"{expr}: type {kind} from the engine, {got_kind} from\n{code}"
    if any(word in expr for word in CHANGES):
        return code
    if kind == "HUGEINT":
        got = [None if value is None else int(value) for value in got]
    if any(word in expr for word in OWN_ORDER) and kind.endswith("[]"):
        want, got = ([None if one is None else sorted(one) for one in side] for side in (want, got))
    assert all(_alike(a, b) for a, b in zip(want, got)) and len(want) == len(got), f"{expr}\n  engine: {want}\n  pandas: {got}\n  code: {code}"
    return code


REFUSED = {"list_zip(items, items2)": "list_zip"}  # what has no pandas form: the refusal names it


@pytest.mark.parametrize("insert", [row[3] for row in functions.BUILTIN], ids=[f"{row[2]}:{row[1]}" for row in functions.BUILTIN])
def test_every_function_of_the_formula_box(con, insert: str) -> None:
    if insert in REFUSED:
        with pytest.raises(cf.NoPandas, match=f"No pandas for {REFUSED[insert]}"):
            cf.to_pandas(insert, _columns(con))
        return
    _same_as_engine(con, insert)


def test_the_list_of_functions_is_the_one_the_route_gives(client) -> None:
    listed = client.get("/api/functions").json()
    rows = listed if isinstance(listed, list) else listed.get("functions") or listed.get("items") or []
    inserts = {row["insert"] for row in rows if row.get("group") != functions.SAVED}
    assert inserts == {row[3] for row in functions.BUILTIN}


@pytest.mark.parametrize("expr", EXPRESSIONS)
def test_operators_literals_and_nested_formulas(con, expr: str) -> None:
    _same_as_engine(con, expr)


def _yes_no() -> list[str]:
    con = connect(threads=1)
    con.execute(f"CREATE TABLE rows AS {ROWS}")
    con.execute("CREATE TABLE src AS SELECT * EXCLUDE (__ord), CAST(__ord AS VARCHAR) AS __rid, __ord FROM rows")
    found = []
    for expr in [*EXPRESSIONS, *(row[3] for row in functions.BUILTIN)]:
        try:
            if con.execute(f"DESCRIBE SELECT (\n{expr}\n) FROM src").fetchall()[0][1] == "BOOLEAN" and expr not in REFUSED:
                found.append(expr)
        except duckdb.Error:
            continue
    return found


@pytest.mark.parametrize("expr", _yes_no())
def test_conditions_count_a_blank_as_no(con, expr: str) -> None:
    rows, want, _ = _engine(con, expr)
    code, helpers = cf.condition(expr, _columns(con))
    got = _pandas(con, code, helpers, rows).tolist()
    assert all(isinstance(value, (bool, np.bool_)) for value in got), f"{expr}: a mask holds only True and False\n{code}"
    assert [bool(value) for value in got] == [value is True for value in want], f"{expr}\n{code}"


def test_a_condition_selects_rows(con) -> None:
    code, helpers = cf.condition("value > 1 AND category = 'a'", _columns(con))
    df = pyframes.frame(con.execute("SELECT * FROM src ORDER BY __ord").to_arrow_table())
    kept = eval(f"df[{code}]", {"pd": pd, "df": df})  # noqa: S307
    assert list(kept.index) == ["1"]


def test_column_names_with_spaces_quotes_and_accents(con) -> None:
    columns = [{"name": 'net "price" €', "type": "DOUBLE"}, {"name": "Größe", "type": "INTEGER"}]
    code, helpers = cf.to_pandas('"net ""price"" €" * größe', columns)
    assert code.startswith("(") and 'df["net \\"price\\" €"]' in code.replace("'", '"') or "df['net \"price\" €']" in code
    df = pd.DataFrame({'net "price" €': pd.Series([1.5, None], dtype="double[pyarrow]"), "Größe": pd.Series([2, 3], dtype="int32[pyarrow]")})
    assert eval(code, {"pd": pd, "df": df}).tolist() == [3.0, None] or eval(code, {"pd": pd, "df": df}).isna().tolist() == [False, True]  # noqa: S307
    assert cf.column("a b") == 'df["a b"]' and cf.column('say "hi"', "left") == "left['say \"hi\"']"


def test_saved_formulas_and_named_values_are_written_in(con) -> None:
    recipe = {
        "functions": {"margin": {"args": ["price", "cost"], "expr": "price - cost", "note": ""}, "twice": {"args": ["x"], "expr": "margin(x, 0) * 2"}},
        "values": {"rate": {"kind": "number", "value": 3}, "who": {"kind": "text", "value": "a"}},
    }
    columns = _columns(con)
    code, helpers = cf.to_pandas("twice(value) + margin(value, other) * {rate}", columns, recipe=recipe)
    rows, want, _ = _engine(con, "((value - 0) * 2) + (value - other) * 3")
    got = _back(_pandas(con, code, helpers, rows))[1]
    assert all(_alike(a, b) for a, b in zip(want, got)) and len(want) == len(got), (want, got)
    mask, helpers = cf.condition("category = {who}", columns, recipe=recipe)
    assert _pandas(con, mask, helpers, rows).tolist() == [True, True, False, False, False, False]
    assert cf.result_type("margin(small, small)", columns, recipe) == "INTEGER"


def test_types_the_engine_gives() -> None:
    columns = [{"name": "n", "type": "INTEGER"}, {"name": "d", "type": "DATE"}, {"name": "t", "type": "VARCHAR"}]
    assert cf.result_type("n / 2", columns) == "DOUBLE"
    assert cf.result_type("n // 2", columns) == "INTEGER"
    assert cf.result_type("d + INTERVAL 1 DAY", columns) == "TIMESTAMP"
    assert cf.result_type("str_split(t, ',')", columns) == "VARCHAR[]"
    assert cf.dtype_code("VARCHAR") == "pd.ArrowDtype(pa.string())"
    assert cf.dtype_code("BIGINT") == '"int64[pyarrow]"'
    assert cf.dtype_code("DECIMAL(10,2)") == "pd.ArrowDtype(pa.decimal128(10, 2))"
    assert cf.dtype_code('STRUCT(a INTEGER, "b c" VARCHAR[])') == 'pd.ArrowDtype(pa.struct([("a", pa.int32()), ("b c", pa.list_(pa.string()))]))'
    assert cf.dtype_code("MAP(VARCHAR, DOUBLE)") == "pd.ArrowDtype(pa.map_(pa.string(), pa.float64()))"


def test_a_constant_formula_is_a_column_too() -> None:
    columns = [{"name": "n", "type": "INTEGER"}]
    code, helpers = cf.to_pandas("'fixed'", columns)
    df = pd.DataFrame({"n": pd.Series([1, 2, 3], dtype="int32[pyarrow]")}, index=["a", "b", "c"])
    found = eval(code, {"pd": pd, "pa": pa, "df": df})  # noqa: S307
    assert found.tolist() == ["fixed"] * 3 and list(found.index) == ["a", "b", "c"]


@pytest.mark.parametrize(
    ("expr", "named"),
    [("bar(n, 0, 10, 20)", "bar"), ("list_zip([n], [n])", "list_zip"), ("(SELECT 1)", "subquery"), ("printf('%d', n)", "printf")],
)
def test_what_has_no_pandas_form_is_refused_by_name(expr: str, named: str) -> None:
    with pytest.raises(UserError) as caught:
        cf.to_pandas(expr, [{"name": "n", "type": "INTEGER"}])
    assert isinstance(caught.value, cf.NoPandas) and named in caught.value.sentence() and "\n" not in caught.value.sentence()


def test_a_formula_that_does_not_fit_the_columns_is_the_engines_error() -> None:
    with pytest.raises(UserError) as caught:
        cf.to_pandas("missing_column + 1", [{"name": "n", "type": "INTEGER"}])
    assert not isinstance(caught.value, cf.NoPandas)
