"""Python nodes (SPEC 21): the step "python" and the table "python" behave like any step and any
table - cached by content, undone and redone, read at a step - and their code runs in a process of
its own with a time limit, a memory limit and plain words when it fails."""

from __future__ import annotations

import os
import time

import pytest

from app import cases, codegen, engine, nodes, pyrun, steps
from app.config import settings
from app.errors import UserError
from tests.helpers import add_step, names, rids, status, table
from tests.verification.code.test_code_kit import nid, same, snapshot  # noqa: F401

DOUBLE = "def node(df):\n    # Doubled the units\n    df['units'] = df['units'] * 2\n    return df\n"
KEEP = "def node(df):\n    return df\n"


@pytest.fixture
def runs(monkeypatch) -> list:
    """Every run of the worker, as it happens."""
    seen, real = [], pyrun.run

    def counted(code, *args, **kwargs):
        seen.append(code)
        return real(code, *args, **kwargs)

    monkeypatch.setattr(pyrun, "run", counted)
    return seen


def refusal(call) -> UserError:
    with pytest.raises(UserError) as caught:
        call()
    return caught.value


# ---------------------------------------------------------------- a python step is a step


def test_a_python_step_changes_the_table_and_keeps_types_identities_and_order(case, nid):
    before = snapshot(case, nid)
    sid = add_step(case, nid, "python", code=DOUBLE)
    after = snapshot(case, nid)
    assert after[0] == before[0]  # units is still a whole number, although some of its cells are blank
    assert [row[0] for row in after[1]] == [row[0] for row in before[1]]
    units = before[0].index(("units", "BIGINT")) + 1
    assert [row[units] for row in after[1]] == [None if row[units] is None else row[units] * 2 for row in before[1]]
    assert status(case, nid)["sentences"][sid] == "Python: Doubled the units"
    assert steps.describe({"op": "python", "params": {"code": KEEP}}) == "Python"
    assert case.recipe["nodes"][nid]["steps"][-1] == {"id": sid, "op": "python", "params": {"code": DOUBLE}, "auto": False, "enabled": True}


def test_rows_removed_sorted_and_added_keep_or_get_an_identity(case, nid):
    add_step(case, nid, "python", code="def node(df):\n    return df[df['units'] > 5].sort_values('units', ascending=False, kind='stable')\n")
    assert rids(case, nid) == ["10", "13", "3", "9", "11", "12"] and table(case, nid, "units")[0] == (1000000,)
    add_step(case, nid, "edit_cells", edits=[{"rid": "13", "col": "label", "value": "edited"}])  # a hand edit finds its row behind the code
    assert table(case, nid, "label")[1] == ("edited",)
    add_step(case, nid, "python", code="def node(df):\n    return pd.concat([df, df.head(2)]).reset_index(drop=True)\n")
    assert rids(case, nid) == [str(n) for n in range(1, 9)] and status(case, nid)["rows"] == 8
    add_step(case, nid, "python", code="def node(df):\n    return df.groupby('late', dropna=False)['units'].sum()\n")  # a Series: one column
    assert names(case, nid) == ["units"] and len(set(rids(case, nid))) == status(case, nid)["rows"]


def test_the_columns_come_back_in_the_types_the_app_stores(case, nid):
    code = (
        "def node(df):\n"
        "    out = pd.DataFrame({'n': [1, 2, None], 'f': [0.5, float('nan'), 2.0], 't': ['a', None, 'c'], 'b': [True, False, None]})\n"
        "    out['when'] = pd.to_datetime(['2026-01-02 03:04:05', None, '2026-01-03 00:00:00']).tz_localize('Europe/Berlin')\n"
        "    out['day'] = pd.to_datetime(['2026-01-02', None, '2026-01-03']).date\n"
        "    out['kind'] = pd.Categorical(['x', 'y', 'x'])\n"
        "    out['nothing'] = None\n"
        "    out[7] = np.arange(3)\n"
        "    return out\n"
    )
    add_step(case, nid, "python", code=code)
    assert [(c["name"], c["type"]) for c in status(case, nid)["columns"]] == [
        ("n", "DOUBLE"), ("f", "DOUBLE"), ("t", "VARCHAR"), ("b", "BOOLEAN"), ("when", "TIMESTAMP"), ("day", "DATE"), ("kind", "VARCHAR"),
        ("nothing", "VARCHAR"), ("7", "BIGINT"),
    ]  # fmt: skip
    rows = table(case, nid)
    assert rows[0][4].isoformat() == "2026-01-02T02:04:05" and rows[1][:6] == (2.0, None, None, False, None, None)  # Berlin time, kept as UTC
    assert rids(case, nid) == ["1", "2", "3"]


@pytest.mark.parametrize(
    "body, says",
    [
        ("return 5", "The code must return a table. It returned an int."),
        ("return 'text'", "It returned a str."),
        ("df['x'] = 1", "The code returned nothing. End it with a line such as: return df"),
        ("return df[[]]", "has no columns"),
        ("return pd.concat([df[['label']], df[['label']]], axis=1)", 'two columns called "label"'),
        ("return df.assign(Label=1)", 'two columns called "Label"'),
        ("return pd.DataFrame({'x': [1, 'a', None]})", 'The column "x" cannot be stored'),
        ("return pd.DataFrame({'x': pd.to_timedelta([1, 2], unit='h')})", "lengths of time"),
    ],
)
def test_an_answer_that_is_not_a_table_is_refused_in_one_line(case, nid, body, says):
    error = refusal(lambda: add_step(case, nid, "python", code=f"def node(df):\n    {body}\n"))
    assert says in error.message and "\n" not in error.message and error.code == "python_error", error.message
    assert error.message.startswith("The Python code did not run. ") and "Traceback" not in error.message
    assert len(case.recipe["nodes"][nid]["steps"]) == 1  # nothing was saved


@pytest.mark.parametrize(
    "body",
    ["return df.to_dict('list')", "return [{'a': 1}, {'a': 2}]", "return duckdb.sql('select 1 as a, 2 as b')", "return pa.table({'a': [1, 2]})", "return df['units']"],
)
def test_what_can_be_read_as_a_table_is_one(case, nid, body):
    add_step(case, nid, "python", code=f"def node(df):\n    {body}\n")
    assert status(case, nid)["status"] == "ok" and status(case, nid)["rows"] >= 1


@pytest.mark.parametrize(
    "code, says, line",
    [
        ("def node(df):\n    x = 1\n    return df['no such column']\n", "Line 3: KeyError: 'no such column'", 3),
        ("def helper(df):\n    return 1 / 0\n\ndef node(df):\n    return helper(df)\n", "Line 2: ZeroDivisionError: division by zero", 2),
        ("import nowhere_at_all\ndef node(df):\n    return df\n", "Line 1: ModuleNotFoundError: No module named 'nowhere_at_all'", 1),
        ("def node(df):\n    return df[\n", "Line 2: SyntaxError: '[' was never closed", 2),
        ("def node(df):\n    raise SystemExit('stop')\n", "Line 2: SystemExit: stop", 2),
        ("def node(df):\n    return sql('select nope from df', df=df)\n", "Line 2: ", 2),
    ],
)
def test_an_error_is_the_last_line_of_the_traceback_and_the_line_of_the_code(case, nid, code, says, line):
    error = refusal(lambda: add_step(case, nid, "python", code=code))
    assert says in error.message and error.extra["line"] == line and "\n" not in error.message and "Traceback" not in error.message
    assert error.status == 400 and error.code == "python_error"


@pytest.mark.parametrize("code, says", [("x = 1\n", "The code needs to start with: def node(df):"), ("", "Write the code."), (None, "Write the code."), (5, "Write the code.")])
def test_code_without_a_node_function_never_starts_a_process(case, nid, runs, code, says):
    assert says in refusal(lambda: add_step(case, nid, "python", code=code)).message
    assert runs == []


def test_what_the_code_prints_comes_back_first_200_lines(case, nid):
    code = "import sys\ndef node(df):\n    print('rows', len(df))\n    print('to stderr', file=sys.stderr)\n    for n in range(300):\n        print('line', n)\n    return df\n"
    sid = add_step(case, nid, "python", code=code)
    printed = pyrun.outcomes(case, nid)[sid]["printed"]
    assert printed[:3] == ["rows 12", "to stderr", "line 0"] and len(printed) == 201 and printed[-2] == "line 197"
    assert printed[-1] == "[first 200 of 302 lines (AUGER_PY_PRINTED_LINES)]"  # the cut is said, with the setting
    assert codegen.step_code(case, nid, sid)["printed"] == printed
    tried = pyrun.dry_run(case, nid, "def node(df):\n    print('a', 1)\n    print(df.shape)\n    raise ValueError('no')\n")
    assert tried == {"ok": False, "error": "The Python code did not run. Line 4: ValueError: no", "line": 4, "printed": ["a 1", "(12, 7)"]}


def test_the_code_runs_in_another_process_and_never_in_the_server(case, nid):
    code = "import os\ndef node(df):\n    os.environ['AUGER_TEST_MARK'] = 'set'\n    print(os.getpid(), os.getcwd())\n    return df\n"
    sid = add_step(case, nid, "python", code=code)
    pid, folder = pyrun.outcomes(case, nid)[sid]["printed"][0].split(" ", 1)
    assert int(pid) != os.getpid() and "AUGER_TEST_MARK" not in os.environ
    assert "auger-py-" in folder and not os.path.exists(folder)  # its temporary folder is gone


# ---------------------------------------------------------------- limits


def test_code_that_runs_too_long_is_stopped(case, nid, monkeypatch):
    monkeypatch.setattr(settings, "PY_SECONDS", 1)
    started = time.monotonic()
    error = refusal(lambda: add_step(case, nid, "python", code="import time\ndef node(df):\n    time.sleep(60)\n    return df\n"))
    assert error.message == "The Python code did not run. It ran longer than 1 second (AUGER_PY_SECONDS) and was stopped." and time.monotonic() - started < 10
    started = time.monotonic()  # the same code on the same rows is not tried again
    assert refusal(lambda: add_step(case, nid, "python", code="import time\ndef node(df):\n    time.sleep(60)\n    return df\n")).message == error.message
    assert time.monotonic() - started < 0.5
    assert add_step(case, nid, "python", code=KEEP)  # the case is not held up


def test_code_that_takes_too_much_memory_is_stopped(case, nid, monkeypatch):
    monkeypatch.setattr(settings, "PY_MB", 400)
    hog = "import time\ndef node(df):\n    held = [b'x' * 50_000_000 for _ in range(24)]\n    time.sleep(60)\n    return df\n"
    started = time.monotonic()
    error = refusal(lambda: add_step(case, nid, "python", code=hog))
    assert error.message == "The Python code did not run. It used more than 400 MB of memory (AUGER_PY_MB) and was stopped." and time.monotonic() - started < 20
    assert add_step(case, nid, "python", code=KEEP)  # ordinary code fits well within the same limit


def test_the_limits_come_from_the_settings(monkeypatch):
    from app import config

    assert (settings.PY_SECONDS, settings.PY_MB) == (60, 2048) or "AUGER_PY_SECONDS" in os.environ or "AUGER_PY_MB" in os.environ
    monkeypatch.setenv("AUGER_PY_SECONDS", "5")
    monkeypatch.setenv("AUGER_PY_MB", "512")
    assert (config.load().PY_SECONDS, config.load().PY_MB) == (5, 512)
    monkeypatch.setenv("AUGER_PY_SECONDS", "soon")
    monkeypatch.delenv("AUGER_PY_MB")
    assert (config.load().PY_SECONDS, config.load().PY_MB) == (60, 2048)


# ---------------------------------------------------------------- cached by content, undone, redone, read at a step


def test_the_same_code_on_the_same_rows_runs_once(case, nid, runs):
    sid = add_step(case, nid, "python", code=DOUBLE)
    doubled = snapshot(case, nid)
    assert len(runs) == 1
    case.undo()
    assert len(case.recipe["nodes"][nid]["steps"]) == 1
    case.redo()
    same(doubled, snapshot(case, nid))
    engine.effects(case, nid), engine.statuses(case), codegen.node_code(case, nid), pyrun.outcomes(case, nid)
    copy = nodes.duplicate_node(case, nid)
    same(doubled, snapshot(case, copy))
    assert pyrun.dry_run(case, nid, DOUBLE, step_id=sid)["ok"]
    assert len(runs) == 1
    add_step(case, nid, "sort", by=[{"col": "units", "dir": "desc"}])  # a step after it: nothing to run
    steps.update_step(case, nid, sid, enabled=False)
    steps.update_step(case, nid, sid, enabled=True)
    assert len(runs) == 1
    steps.update_step(case, nid, sid, params={"code": DOUBLE + "# with a note\n"})  # other code: a run
    assert len(runs) == 2
    steps.add_step(case, nid, "filter", {"where": {"col": "units", "op": ">", "value": 0}}, at=1)
    assert len(runs) == 3  # other rows in front of it: a run


def test_a_stored_run_is_found_again_when_the_case_is_opened_again(case, nid, runs):
    add_step(case, nid, "python", code=DOUBLE)
    doubled, case_id = snapshot(case, nid), case.id
    cases.close_all()
    again = cases.get(case_id)
    same(doubled, snapshot(again, nid))
    assert engine.planned(again, nid)[2].problem is None and len(runs) == 1


def test_undo_and_redo_go_through_edit_and_reset(case, nid, runs):
    sid = add_step(case, nid, "sort", by=[{"col": "units", "dir": "desc"}])
    sorted_rows = snapshot(case, nid)
    generated = codegen.step_code(case, nid, sid)["code"]
    codegen.edit_step(case, nid, sid, generated)  # the generated code itself: nothing to change
    assert case.recipe["nodes"][nid]["steps"][-1]["op"] == "sort" and runs == []
    codegen.edit_step(case, nid, sid, generated.replace("ascending=False", "ascending=True"))
    step = case.recipe["nodes"][nid]["steps"][-1]
    assert step["id"] == sid and step["op"] == "python" and step["from"] == {"op": "sort", "params": {"by": [{"col": "units", "dir": "desc"}]}}
    rising = snapshot(case, nid)
    assert rising[1] != sorted_rows[1] and case.history_info()["undo_label"] == "stock: Changed the code of a step - Sort by units desc"
    codegen.edit_step(case, nid, sid, "def node(df):\n    return df.head(3)\n")  # code again: it still knows the form it came from
    assert case.recipe["nodes"][nid]["steps"][-1]["from"]["op"] == "sort" and status(case, nid)["rows"] == 3
    entry = codegen.step_code(case, nid, sid)
    assert entry["edited"] and entry["can_reset"] and entry["how"] == "python" and entry["label"] == "Python"
    case.undo()
    same(rising, snapshot(case, nid))
    case.undo()
    same(sorted_rows, snapshot(case, nid))
    assert case.recipe["nodes"][nid]["steps"][-1] == {"id": sid, "op": "sort", "params": {"by": [{"col": "units", "dir": "desc"}]}, "auto": False, "enabled": True}
    case.redo(), case.redo()
    assert status(case, nid)["rows"] == 3 and len(runs) == 2
    codegen.reset_step(case, nid, sid)
    same(sorted_rows, snapshot(case, nid))
    assert "from" not in case.recipe["nodes"][nid]["steps"][-1] and case.history_info()["undo_label"] == "stock: Went back from code to the step - Sort by units desc"
    case.undo()
    assert status(case, nid)["rows"] == 3 and len(runs) == 2


def test_only_a_step_that_was_a_form_can_go_back_to_it(case, nid):
    sid = add_step(case, nid, "python", code=KEEP)
    assert "no form to go back to" in refusal(lambda: codegen.reset_step(case, nid, sid)).message
    plain = add_step(case, nid, "sort", by=[{"col": "units"}])
    assert "no form to go back to" in refusal(lambda: codegen.reset_step(case, nid, plain)).message
    error = refusal(lambda: codegen.edit_step(case, nid, plain, "def node(df):\n    return df.nope\n"))
    assert error.code == "python_error" and error.extra["line"] == 2 and case.recipe["nodes"][nid]["steps"][-1]["op"] == "sort"  # refused: still the form


def test_reads_at_a_step_work_before_at_and_after_a_python_step(case, nid, runs):
    first = add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 0})
    code = add_step(case, nid, "python", code="def node(df):\n    return df.assign(twice=df['units'] * 2)\n")
    last = add_step(case, nid, "drop_columns", cols=["note"])
    assert engine.at_step(case, nid, first)["rows"] == 9 and "twice" not in [c["name"] for c in engine.columns_at(case, nid, first)]
    assert [c["name"] for c in engine.columns_at(case, nid, code)][-1] == "twice" and "note" in [c["name"] for c in engine.columns_at(case, nid, code)]
    assert [c["name"] for c in engine.columns_at(case, nid, last)][-1] == "twice" and engine.at_step(case, nid, "start")["rows"] == 12
    made = nodes.add_node(case, "group", [{"table": nid, "at": code}], {"by": [{"col": "note"}], "aggs": [{"agg": "sum", "col": "twice"}]})
    assert status(case, made)["status"] == "ok" and len(runs) == 1
    preview = engine.preview(case, nid, "python", {"code": "def node(df):\n    return df.head(2)\n"}, step_id=code)
    assert preview["ok"] and preview["rows_before"] == 9 and preview["rows_after"] == 2 and len(preview["sample"]) == 2
    assert engine.effects(case, nid)[code] == {"rows_before": 9, "rows_after": 9, "sentence": "Python"}


def test_a_python_step_that_stops_working_shows_as_a_failing_step(case, nid):
    drop = add_step(case, nid, "rename", map={"label": "name"})
    code = add_step(case, nid, "python", code="def node(df):\n    return df[df['name'] == 'a']\n")
    later = add_step(case, nid, "sort", by=[{"col": "units"}])
    assert status(case, nid)["rows"] == 3
    steps.delete_step(case, nid, drop)  # the column the code names is gone
    now = status(case, nid)
    assert now["status"] == "error" and now["error"]["step_id"] == code and now["skipped_steps"] == [later]
    assert now["error"]["message"] == "The Python code did not run. Line 2: KeyError: 'name'" and now["rows"] == 12
    entries = {entry["id"]: entry for entry in codegen.node_code(case, nid)["steps"]}
    assert entries[code]["error"] == now["error"]["message"] and not entries[code]["runs"] and not entries[later]["runs"]
    assert pyrun.outcomes(case, nid)[code]["line"] == 2


# ---------------------------------------------------------------- the table "python"


def test_a_python_table_over_none_one_and_several_tables(case, nid, runs):
    alone = nodes.add_node(case, "python", [], {"code": "def node():\n    # Squares\n    return pd.DataFrame({'n': range(4), 'sq': [n * n for n in range(4)]})\n"})
    assert table(case, alone) == [(0, 0), (1, 1), (2, 4), (3, 9)] and case.recipe["nodes"][alone]["name"] == "python"
    assert nodes.describe(case.recipe["nodes"][alone], case.recipe, case.files) == "Python: Squares"
    one = nodes.add_node(case, "python", [nid], {"code": "def node(df):\n    return df[['label', 'units']].dropna()\n"})
    assert case.recipe["nodes"][one]["name"] == "stock_python" and status(case, one)["rows"] == 10
    both = nodes.add_node(case, "python", [one, alone], {"code": "def node(left, right):\n    return left.merge(right, left_on='units', right_on='n', how='inner')\n"}, name="matched")
    assert status(case, both)["status"] == "ok" and names(case, both) == ["label", "units", "n", "sq"]
    many = nodes.add_node(case, "python", [alone, alone, one], {"code": "def node(*tables):\n    return pd.DataFrame({'rows': [len(t) for t in tables]})\n"})
    assert table(case, many) == [(4,), (4,), (10,)] and len(runs) == 4
    add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 5})  # upstream changes: the tables that read it run again
    assert table(case, many) == [(4,), (4,), (6,)] and len(runs) == 6
    nodes.update_node(case, alone, {"params": {"code": "def node():\n    return pd.DataFrame({'n': [7]})\n"}})
    assert table(case, many) == [(1,), (1,), (6,)]
    error = refusal(lambda: nodes.add_node(case, "python", [nid], {"code": "def node(a, b):\n    return a\n"}))
    assert "TypeError" in error.message and "missing 1 required positional argument" in error.message
    assert "Pick tables that exist" in refusal(lambda: nodes.add_node(case, "python", ["n99"], {"code": KEEP})).message
    entry = codegen.node_code(case, both)["base"]
    assert entry["edited"] and entry["how"] == "python" and entry["code"].startswith("def node(left, right):")


def test_sql_inside_python_is_the_engines_sql(case, nid):
    code = 'def node(df):\n    return sql("""SELECT "label", count(*) AS n, min(__rid) AS __rid, min(__ord) AS __ord FROM df GROUP BY 1""", df=df)\n'
    add_step(case, nid, "python", code=code)
    assert sorted(table(case, nid), key=str) == sorted(case.query('SELECT "label", count(*) FROM (SELECT * FROM ' + engine.ensure_at(case, nid, "s1") + ") GROUP BY 1")[1], key=str)
    plain = add_step(case, nid, "python", code="def node(df):\n    return duckdb.sql('select label, n * 2 as n2 from df order by n desc, label').df()\n")
    assert status(case, nid)["columns"][1]["name"] == "n2" and codegen.step_code(case, nid, plain)["how"] == "python"
