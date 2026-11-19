"""sqlutil: quoting, families, names, JSON encoding, typed cell text, free-SQL checks, error words."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import duckdb
import orjson
import pytest

from app import sqlutil as u
from app.errors import UserError

AWKWARD = ['we"ird', "it's", "two  spaces", "Ünï côdé ✓", "select", "back\\slash", "new\nline", "semi;colon", "%_"]


@pytest.fixture(scope="module")
def cur():
    con = duckdb.connect(":memory:", config={"threads": 1})
    yield con.cursor()
    con.close()


@pytest.mark.parametrize("name", AWKWARD)
def test_identifiers_and_values_survive_quoting(cur, name):
    cur.execute(f"CREATE OR REPLACE TABLE {u.qi(name)} AS SELECT {u.lit(name)} AS {u.qi(name)}")
    assert cur.execute(f"SELECT {u.qi(name)} FROM {u.qi(name)}").fetchall() == [(name,)]
    assert [column["name"] for column in u.columns_of(cur, u.qi(name))] == [name]


@pytest.mark.parametrize(
    "value, expected",
    [
        (None, None),
        (True, True),
        (False, False),
        (12, 12),
        (-7, -7),
        (2**70, 2**70),
        (1.5, Decimal("1.5")),
        (float("nan"), None),
        (float("inf"), None),
        ("", ""),
        (date(2026, 3, 9), date(2026, 3, 9)),
        (datetime(2026, 3, 9, 10, 30, 5), datetime(2026, 3, 9, 10, 30, 5)),
        (Decimal("12.50"), Decimal("12.50")),
    ],
)
def test_literals_come_back_as_the_same_value(cur, value, expected):
    assert cur.execute(f"SELECT {u.lit(value)}").fetchone()[0] == expected


@pytest.mark.parametrize(
    "type_name, family",
    [
        ("VARCHAR", "text"),
        ("BIGINT", "int"),
        ("INTEGER", "int"),
        ("HUGEINT", "int"),
        ("UTINYINT", "int"),
        ("DOUBLE", "decimal"),
        ("FLOAT", "decimal"),
        ("DECIMAL(18,3)", "decimal"),
        ("BOOLEAN", "bool"),
        ("DATE", "date"),
        ("TIMESTAMP", "datetime"),
        ("TIMESTAMP WITH TIME ZONE", "datetime"),
        ("TIMESTAMP_NS", "datetime"),
        ("TIME", "other"),
        ("INTERVAL", "other"),
        ("INTEGER[]", "other"),
        ("STRUCT(a INTEGER)", "other"),
        ("UUID", "other"),
    ],
)
def test_family_of_every_kind_of_type(type_name, family):
    assert u.family(type_name) == family


def test_columns_of_leaves_hidden_columns_out(cur):
    columns = u.columns_of(cur, "SELECT 1 AS a, 'x' AS \"B b\", DATE '2026-01-01' AS d, '1' AS __rid, 1 AS __ord")
    assert columns == [
        {"name": "a", "type": "INTEGER", "family": "int"},
        {"name": "B b", "type": "VARCHAR", "family": "text"},
        {"name": "d", "type": "DATE", "family": "date"},
    ]


def test_blank_means_null_or_only_white_space_for_text(cur):
    values = "(VALUES (NULL), (''), ('  '), (chr(9) || chr(160)), ('a'), (' a ')) t(v)"
    assert cur.execute(f"SELECT count(*) FROM {values} WHERE {u.blank_sql('v', 'text')}").fetchone()[0] == 4
    assert cur.execute(f"SELECT count(*) FROM (VALUES (NULL), (0)) t(v) WHERE {u.blank_sql('v', 'int')}").fetchone()[0] == 1


def test_names_are_unique_ignoring_case():
    assert u.unique_name("units", ["Units", "UNITS_2"]) == "units_3"
    assert u.unique_name("units", ["carrier"]) == "units"
    assert u.unique_name("Straße", ["STRASSE"]) == "Straße_2"
    assert u.find_column([{"name": "Units"}, {"name": "units"}], "units") == {"name": "units"}
    assert u.find_column([{"name": "Units"}], "UNITS") == {"name": "Units"}
    assert u.find_column([{"name": "Units"}], "weight") is None
    assert u.find_column([{"name": "Units"}], None) is None


def test_header_cells_become_usable_names():
    raw = ["Carrier", "carrier", "", "  Ship \n Date ", None, "__rid", "CARRIER", "___", 'Quote "x"']
    assert u.clean_names(raw) == [
        "Carrier", "carrier_2", "column_3", "Ship Date", None, "rid", "CARRIER_3", "column_8", 'Quote "x"',
    ]  # fmt: skip


@pytest.mark.parametrize("bad", ["", "   ", None, 5, "__hidden"])
def test_new_names_must_be_usable(bad):
    with pytest.raises(UserError):
        u.check_new_name(bad)


def test_new_names_are_tidied():
    assert u.check_new_name("  late   days ") == "late days"


def test_cells_take_the_json_shape_of_the_spec():
    row = (
        "text", 7, 2**53 - 1, 2**53, -(2**60), 1.25, float("nan"), float("-inf"), Decimal("2.50"), True,
        date(26, 3, 9), datetime(2026, 3, 9, 14, 5, 59, 999), None, timedelta(days=1), [1, 2],
    )  # fmt: skip
    assert u.cells([row]) == [[
        "text", 7, 2**53 - 1, str(2**53), str(-(2**60)), 1.25, None, None, 2.5, True,
        "0026-03-09", "2026-03-09 14:05:59.000999", None, "1 day, 0:00:00", "[1, 2]",  # the fraction is kept (B11)
    ]]  # fmt: skip


def test_json_response_writes_dates_and_odd_values():
    response = u.json_response({"d": date(2026, 1, 2), "t": datetime(2026, 1, 2, 3, 4), "s": {2, 1}, 3: Decimal("1.5")}, 201)
    assert response.status_code == 201 and response.media_type == "application/json"
    assert orjson.loads(response.body) == {"d": "2026-01-02", "t": "2026-01-02 03:04:00", "s": [1, 2], "3": 1.5}


@pytest.mark.parametrize(
    "family, text, expected",
    [
        ("int", "1,234", 1234),
        ("int", "$12", 12),
        ("int", "(5)", -5),
        ("int", " 42 ", 42),
        ("int", "-7", -7),
        ("int", "3.0", 3),
        ("decimal", "45%", 0.45),
        ("decimal", "1,234.5", 1234.5),
        ("decimal", "($2.50)", -2.5),
        ("decimal", ".5", 0.5),
        ("decimal", "1e3", 1000.0),
        ("bool", "Yes", True),
        ("bool", "n", False),
        ("bool", "TRUE", True),
        ("bool", "0", False),
        ("date", "2026-03-15", "2026-03-15"),
        ("date", "3/15/2026", "2026-03-15"),
        ("date", "3/15/26", "2026-03-15"),
        ("date", "15-Mar-2026", "2026-03-15"),
        ("date", "15-OCT-2026", "2026-10-15"),
        ("datetime", "2026-03-15 14:30", "2026-03-15 14:30:00"),
        ("datetime", "2026-03-15T14:30:05", "2026-03-15 14:30:05"),
        ("datetime", "3/15/2026", "2026-03-15 00:00:00"),
        ("text", " as typed ", " as typed "),
        ("text", "1,234", "1,234"),
        ("other", "anything", "anything"),
    ],
)
def test_typed_cell_text_is_read_for_its_family(family, text, expected):
    assert u.parse_cell(text, family) == expected


@pytest.mark.parametrize("family", ["text", "int", "decimal", "bool", "date", "datetime"])
@pytest.mark.parametrize("nothing", [None, ""])
def test_nothing_typed_is_blank_in_every_family(family, nothing):
    assert u.parse_cell(nothing, family) is None


@pytest.mark.parametrize(
    "family, text",
    [
        ("int", "abc"),
        ("int", "1.5"),
        ("int", "1 2 x"),
        ("decimal", "abc"),
        ("decimal", "nan"),
        ("decimal", "1e999"),
        ("bool", "maybe"),
        ("date", "soon"),
        ("date", "2/30/2026"),
        ("date", "3/15/1826"),
        ("date", "0026-03-15"),
        ("datetime", "2026-03-15 25:00"),
        ("datetime", "noon"),
    ],
)
def test_text_that_does_not_fit_the_column_is_refused(family, text):
    with pytest.raises(UserError) as caught:
        u.parse_cell(text, family, "units")
    assert f'"{text}" is not one' in caught.value.message and 'Column "units"' in caught.value.message


def test_the_refusal_says_what_the_column_holds_and_what_to_do():
    with pytest.raises(UserError) as caught:
        u.parse_cell("abc", "int", "units")
    assert caught.value.message == (
        'Column "units" holds whole numbers; "abc" is not one. '
        "Cast it to Text to type that."
    )


@pytest.mark.parametrize("expr", ["units + 1", "case when a then 1 end", "1 -- note", "upper(x) || 'a;b'", "a in (1, 2)"])
def test_an_expression_is_wrapped_on_its_own_lines(expr):
    assert u.check_expression(expr) == f"(\n{expr}\n)"


@pytest.mark.parametrize(
    "expr, reason",
    [
        ("units *", "stops too early"),
        ("1; drop table x", "single expression"),
        ("1) as a, (2", "typing mistake"),
        ("1 from t", "typing mistake"),
        ("'abc", "quote"),
        ("a /* x", "comment"),
        ("", "empty"),
        (None, "empty"),
        (7, "empty"),
    ],
)
def test_text_that_is_not_one_expression_is_refused(expr, reason):
    with pytest.raises(UserError) as caught:
        u.check_expression(expr)
    assert reason in caught.value.message
    if isinstance(expr, str) and expr:
        assert expr in caught.value.message  # the user's own words are in the message


def test_a_single_select_is_accepted_and_trimmed():
    assert u.check_select("  select * from t ;; ") == "select * from t"
    assert u.check_select("with a as (select 1) select * from a -- note") == "with a as (select 1) select * from a -- note"


@pytest.mark.parametrize("sql", ["select 1; select 2", "drop table t", "", "   ", None, "update t set a = 1", "select from where"])
def test_anything_but_one_select_is_refused(sql):
    with pytest.raises(UserError):
        u.check_select(sql)


def test_table_names_of_a_query():
    assert u.table_names('with t as (select * from "Carrier List") select * from t join SHIPMENTS on true') == {
        "Carrier List",
        "SHIPMENTS",
    }
    with pytest.raises(UserError):
        u.table_names("select * from")


@pytest.mark.parametrize(
    "sql, names",
    [
        ("select 1", set()),
        ("select * from a join b using (id)", {"a", "b"}),  # these four cannot be bound without the tables
        ("select * from a natural join b", {"a", "b"}),
        ("select * from a asof join b on a.t >= b.t", {"a", "b"}),
        ("select * from a unpivot (v for k in (p, q))", {"a"}),
        ("select * from a pivot (sum(v) for k in ('p', 'q'))", {"a"}),
        ("select (select max(x) from b) from a where y in (select y from c) order by (select 1 from d)", {"a", "b", "c", "d"}),
        ("select * from a union all select * from b except select * from c", {"a", "b", "c"}),
        ("select * from a, lateral (select * from b where b.id = a.id) l", {"a", "b"}),
        ("select * from range((select max(n) from a))", {"a"}),
        ("select * from Shipments s, SHIPMENTS t", {"Shipments", "SHIPMENTS"}),
        ('select * from "we""ird ""x"" . y" w', {'we"ird "x" . y'}),
        ("select * from main.a join db.main.b on true", {"a", "b"}),
        ("select * from 'file.csv'", {"file.csv"}),
        ("describe a", {"a"}),
        # a query's own WITH names are not tables - where they apply
        ("with q as (select 1) select * from q", set()),
        ("with q as (select * from a), r as (select * from q join b using (id)) select * from r, Q", {"a", "b"}),
        ("with a as (select * from a) select * from a", {"a"}),  # the part reads the real table called a
        ("with a as (select * from b), b as (select 1) select * from a", {"b"}),  # a part does not see a later one
        ("select * from (with q as (select 1) select * from q) s join q on true", {"q"}),  # outside its query, q is a table
        ("with q as (select 1) select * from main.q", {"q"}),  # a prefixed name is never a WITH name
        ("with recursive r(n) as (select 1 union all select n + 1 from r where n < 3) select * from r join a using (n)", {"a"}),
    ],
)
def test_table_names_are_read_without_the_tables_existing(sql, names):
    assert u.table_names(sql) == names


def test_table_names_of_long_and_deep_queries():
    assert u.table_names("select " + " + ".join(["x"] * 900) + " from a join b using (id)") == {"a", "b"}
    assert u.table_names("select * from " + "(select * from " * 150 + "a" + ")" * 150) == {"a"}
    assert u.table_names(" union all ".join(f"select {n} as n from t{n % 3}" for n in range(300))) == {"t0", "t1", "t2"}
    with pytest.raises(UserError) as caught:
        u.table_names("update t set a = 1")
    assert caught.value.message == "The SQL must be one SELECT statement."


def test_tables_named_with_a_prefix_are_found():
    assert u.prefixed_tables("select * from a join b using (id)") == []
    assert u.prefixed_tables('select * from "a.b" x') == []  # a dot inside a quoted name is part of the name
    assert u.prefixed_tables('select * from main.a, "x"."m 1" as m, db.main.q, (select * from x.meta)') == ["db.main.q", "main.a", "x.m 1", "x.meta"]
    with pytest.raises(UserError) as caught:
        u.prefixed_tables("select * from where")
    assert caught.value.message.startswith("The SQL does not work")


def test_patterns_are_checked_when_typed():
    assert u.check_regex("^[A-Z]+$") == "^[A-Z]+$"
    for bad in ["(", "", None]:
        with pytest.raises(UserError):
            u.check_regex(bad)


@pytest.mark.parametrize(
    "sql, words, hint",
    [
        ("DESCRIBE SELECT unit FROM s", 'no column called "unit"', 'Did you mean "units"?'),
        ("DESCRIBE SELECT * FROM nope", 'no table called "nope"', None),
        ("DESCRIBE SELECT units + FROM s", 'typing mistake near "FROM"', None),
        ("DESCRIBE SELECT upper(units) FROM s", '"upper" cannot be used with a whole number', "Cast"),
        ("DESCRIBE SELECT units + carrier FROM s", "a whole number and text", "Cast"),
        ("DESCRIBE SELECT lenght(carrier) FROM s", 'no function called "lenght"', 'Did you mean "length"?'),
        ("DESCRIBE SELECT Unitz FROM s", 'no column called "Unitz"', 'Did you mean "units"?'),
        # a name far from what was typed is not offered, although the database names its nearest
        ("DESCRIBE SELECT no_such_column + 1 FROM s", 'no column called "no_such_column"', None),
        ("DESCRIBE SELECT no_such_function(units) FROM s", 'no function called "no_such_function"', None),
        ("DESCRIBE SELECT coalesc(units, 0) FROM s", 'no function called "coalesc"', None),
        ("SELECT CAST(carrier AS INTEGER) FROM s", 'the value "a" cannot be read as a whole number', None),
        ("DESCRIBE SELECT d > 5 FROM s", "mixes a date with a whole number", "Cast"),
        ("DESCRIBE SELECT sum(units), carrier FROM s", "mixes a total", "OVER ()"),
        ("DESCRIBE SELECT 'abc", "quote is opened but never closed", None),
        ("DESCRIBE SELECT units +", "stops too early", None),
        ("SELECT sqrt(-1)", "square root of a negative number", None),
    ],
)
def test_database_errors_are_said_in_plain_words(cur, sql, words, hint):
    cur.execute("CREATE OR REPLACE TABLE s AS SELECT 1 AS units, 'a' AS carrier, DATE '2026-01-01' AS d")
    with pytest.raises(duckdb.Error) as caught:
        cur.execute(sql).fetchall()
    error = u.db_error(caught.value, 'The formula "x"')
    assert error.message.startswith('The formula "x" does not work: ') and words in error.message
    assert "LINE" not in error.message and "Error:" not in error.message
    assert (hint in error.hint) if hint else error.hint is None
    bare = u.db_error(caught.value).message
    assert not bare[0].islower() and bare.endswith(".")


def test_a_query_that_runs_too_long_is_stopped(cur):
    with pytest.raises(duckdb.Error) as caught:
        with u.time_limit(cur, 0.05):
            cur.execute("SELECT sum(a.range * b.range) FROM range(100000000) a, range(100000) b").fetchall()
    error = u.db_error(caught.value)
    assert error.message == "That took longer than 0.1 seconds (AUGER_READ_SECONDS)." and error.hint == "Narrow it down with a filter first."
    assert cur.execute("SELECT 1").fetchall() == [(1,)]  # the cursor is usable again


def test_words_for_sentences():
    assert [u.say(v) for v in ["x", None, " ", 3.0, 2.5, True, "2026-03-09"]] == [
        '"x"', "blank", "blank", "3", "2.5", "yes", "2026-03-09",
    ]  # fmt: skip
    assert u.listing(list("abcdef")) == "a, b, c, d and 2 more"
    assert u.listing(["a", "b"]) == "a, b"
    assert u.shorten("a \n b") == "a b" and len(u.shorten("x" * 300)) == 80
