"""case.Case: commits, undo/redo, history limits, documents, the files registry and the cache database."""

import orjson
import pytest

import app.case as case_module
from app import cases
from app.case import Case, read_json, validate_graph, write_json
from app.errors import NotFound, UserError


def node(nid: str, name: str, inputs: list[str] | None = None) -> dict:
    kind = "append" if inputs else "source"
    return {"id": nid, "name": name, "kind": kind, "inputs": inputs or [], "params": {}, "steps": [], "pos": None, "note": ""}


def add(case: Case, name: str, inputs: list[str] | None = None, label: str | None = None) -> str:
    def mutate(recipe: dict) -> str:
        nid = case.next_id(recipe, "node")
        recipe["nodes"][nid] = node(nid, name, inputs)
        return nid

    return case.commit(label or f"Added table {name}", mutate)


def test_a_new_case_has_the_documented_files(case):
    assert case.id.startswith("c_") and len(case.id) == 10 and case.id[2:].isalnum() and case.id.islower()
    assert sorted(p.name for p in case.dir.iterdir()) == ["case.json", "docs", "files", "files.json", "history.json", "recipe.json"]
    assert case.recipe == {"schema": 1, "seq": {"node": 0, "step": 0}, "nodes": {}, "naming": 2}  # naming: SPEC 31
    assert read_json(case.dir / "case.json")["name"] == "Test case"
    assert case.history_info() == {"can_undo": False, "undo_label": None, "can_redo": False, "redo_label": None}
    assert case.log() == [] and case.files == {} and case.rev == 0


def test_commit_saves_returns_and_counts(case):
    assert add(case, "a") == "n1" and add(case, "b") == "n2"
    assert list(case.recipe["nodes"]) == ["n1", "n2"] and case.recipe["seq"]["node"] == 2
    assert read_json(case.dir / "recipe.json") == case.recipe
    assert case.rev == 2
    assert [entry["label"] for entry in case.log()] == ["Added table a", "Added table b"]
    assert case.history_info()["undo_label"] == "Added table b"


def test_a_mutate_that_raises_changes_nothing(case):
    add(case, "a")
    before, on_disk, rev = case.recipe, (case.dir / "recipe.json").read_bytes(), case.rev

    def broken(recipe: dict) -> None:
        recipe["nodes"]["n1"]["name"] = "changed"
        recipe["nodes"]["n9"] = node("n9", "extra")
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        case.commit("Broke it", broken)
    assert case.recipe is before and case.recipe["nodes"]["n1"]["name"] == "a"
    assert (case.dir / "recipe.json").read_bytes() == on_disk and case.rev == rev
    assert case.history_info()["undo_label"] == "Added table a" and len(case.log()) == 1


def test_a_failed_write_leaves_memory_and_disk_as_they_were(case, monkeypatch):
    add(case, "a")
    before, on_disk = case.recipe, (case.dir / "recipe.json").read_bytes()

    def no_disk(path, data):
        raise OSError("disk full")

    monkeypatch.setattr(case_module, "write_json", no_disk)
    with pytest.raises(OSError):
        add(case, "b")
    monkeypatch.undo()
    assert case.recipe is before and (case.dir / "recipe.json").read_bytes() == on_disk
    assert add(case, "b") == "n2"  # and the next commit works


@pytest.mark.parametrize(
    "change, words",
    [
        (lambda r: r["nodes"].update(n2=node("n2", "A")), 'already a table called "A"'),
        (lambda r: r["nodes"].update(n2=node("n2", "")), "Give the table a name"),
        (lambda r: r["nodes"].update(n2=node("n2", "x" * 61)), "too long"),
        (lambda r: r["nodes"].update(n2=node("n2", "__hidden")), 'cannot start with "__"'),
        (lambda r: r["nodes"].update(n2=node("n2", " padded ")), "cannot be used as a table name"),
        (lambda r: r["nodes"].update(n2=node("n2", "b", ["n7"])), "no longer exists"),
        (lambda r: r["nodes"]["n1"].update(inputs=["n1"]), "built from itself"),
        (lambda r: (r["nodes"].update(n2=node("n2", "b", ["n1"])), r["nodes"]["n1"].update(inputs=["n2"])), "built from itself"),
        (lambda r: r.update(nodes=[]), "cannot be read"),
    ],
)
def test_commit_refuses_a_recipe_whose_graph_is_wrong(case, change, words):
    add(case, "a")
    before = case.recipe
    with pytest.raises(UserError) as caught:
        case.commit("Bad change", change)
    assert words in caught.value.message and case.recipe is before


def test_names_may_hold_anything_but_must_differ_beyond_case():
    recipe = {"nodes": {f"n{i}": node(f"n{i}", name) for i, name in enumerate(['we"ird', "it's", "Ünï côdé", "select", "a b", "x" * 60])}}
    validate_graph(recipe)
    recipe["nodes"]["n9"] = node("n9", "SELECT")
    with pytest.raises(UserError):
        validate_graph(recipe)


def test_undo_and_redo_walk_the_snapshots(case):
    add(case, "a")
    add(case, "b")
    add(case, "c")
    assert case.undo() == "Added table c" and list(case.recipe["nodes"]) == ["n1", "n2"]
    assert case.undo() == "Added table b" and list(case.recipe["nodes"]) == ["n1"]
    assert case.history_info() == {"can_undo": True, "undo_label": "Added table a", "can_redo": True, "redo_label": "Added table b"}
    assert case.redo() == "Added table b" and list(case.recipe["nodes"]) == ["n1", "n2"]
    assert case.redo() == "Added table c" and case.redo() is None
    assert case.undo() == "Added table c"
    add(case, "d")  # a new change clears redo
    assert case.redo() is None and list(case.recipe["nodes"]) == ["n1", "n2", "n4"]
    assert read_json(case.dir / "recipe.json") == case.recipe
    labels = [entry["label"] for entry in case.log()]
    assert labels[3:] == ["Undid: Added table c", "Undid: Added table b", "Redid: Added table b", "Redid: Added table c", "Undid: Added table c", "Added table d"]
    assert all(entry["ts"].endswith("Z") for entry in case.log())


def test_nothing_to_undo_is_not_an_error(case):
    assert case.undo() is None and case.redo() is None and case.rev == 0


def test_ids_are_never_reused_after_undo(case):
    add(case, "a")
    assert add(case, "b") == "n2"
    case.undo()
    assert add(case, "c") == "n3"
    assert case.next_id({"seq": {"file": 4}}, "file") == "f5" and case.next_id({}, "chart") == "ch1"


def test_layout_and_notes_are_not_undo_steps_and_survive_undo(case):
    add(case, "a")
    add(case, "b")
    rev = case.rev

    def move(recipe: dict) -> None:
        recipe["nodes"]["n1"].update(pos={"x": 10, "y": 20}, note="check this")

    case.commit("", move, undoable=False)
    assert case.rev == rev + 1 and len(case.log()) == 2 and case.history_info()["undo_label"] == "Added table b"
    assert case.undo() == "Added table b"
    assert case.recipe["nodes"]["n1"]["pos"] == {"x": 10, "y": 20} and case.recipe["nodes"]["n1"]["note"] == "check this"
    assert case.redo() == "Added table b" and case.recipe["nodes"]["n1"]["pos"] == {"x": 10, "y": 20}


def test_a_commit_that_changes_nothing_is_not_a_step(case):
    add(case, "a")
    rev = case.rev
    assert case.commit("Nothing", lambda recipe: "result") == "result"
    assert case.rev == rev and case.history_info()["undo_label"] == "Added table a"


def test_history_keeps_the_last_hundred_snapshots(case, monkeypatch):
    monkeypatch.setattr(case_module, "HISTORY_MAX", 5)
    for i in range(8):
        add(case, f"t{i}")
    undone = [case.undo() for _ in range(6)]
    assert undone == [f"Added table t{i}" for i in (7, 6, 5, 4, 3)] + [None]
    assert list(case.recipe["nodes"]) == ["n1", "n2", "n3"]
    assert case_module.HISTORY_MAX == 5 and len(read_json(case.dir / "history.json")["redo"]) == 5


def test_history_is_trimmed_by_size_too(case, monkeypatch):
    monkeypatch.setattr(case_module, "HISTORY_MAX_BYTES", 3000)
    for i in range(6):
        case.commit(f"Note {i}", lambda recipe, i=i: recipe.update(pad=f"{i}" * 1000))
    assert sum(1 for _ in iter(case.undo, None)) == 2  # only the newest snapshots fit
    assert len(case.log()) >= 6  # the change history keeps every action


def test_the_change_history_is_capped(case, monkeypatch):
    monkeypatch.setattr(case_module, "LOG_MAX", 4)
    for i in range(6):
        add(case, f"t{i}")
    assert [entry["label"] for entry in case.log()] == [f"Added table t{i}" for i in (2, 3, 4, 5)]


def test_a_case_reopens_from_disk_as_it_was(case):
    add(case, "a")
    add(case, "b")
    case.undo()
    case.put_doc("notes", {"text": "remember"})
    case.update_files(lambda registry: registry["files"].update(f1={"id": "f1", "name": "x.csv"}))
    case.close()
    again = Case(case.dir)
    assert again.recipe == case.recipe and again.id == case.id and again.name == "Test case"
    assert again.history_info() == case.history_info() and again.log() == case.log()
    assert again.get_doc("notes") == {"text": "remember"} and again.files == {"f1": {"id": "f1", "name": "x.csv"}}
    assert again.redo() == "Added table b" and again.rev == case.rev + 1
    again.close()


def test_a_damaged_case_folder_is_reported_not_overwritten(case):
    (case.dir / "recipe.json").write_text("{not json")
    with pytest.raises(NotFound):
        Case(case.dir)
    assert (case.dir / "recipe.json").read_text() == "{not json"
    (case.dir / "history.json").write_text("garbage")  # a damaged history only loses the undo stack
    write_json(case.dir / "recipe.json", case.recipe)
    assert Case(case.dir).history_info()["can_undo"] is False


def test_json_files_are_written_whole(case, tmp_path):
    target = tmp_path / "deep" / "doc.json"
    write_json(target, {"a": 1})
    write_json(target, {"a": 2})
    assert orjson.loads(target.read_bytes()) == {"a": 2}
    assert [p.name for p in target.parent.iterdir()] == ["doc.json"]  # no temporary file is left behind
    assert read_json(tmp_path / "missing.json", "fallback") == "fallback"


def test_documents_are_separate_from_the_recipe(case):
    assert case.get_doc("charts") == {}
    rev = case.rev
    case.put_doc("charts", {"seq": {"chart": 1}, "charts": {"ch1": {"title": 'Late "rate"'}}})
    assert case.get_doc("charts")["charts"]["ch1"]["title"] == 'Late "rate"'
    assert case.rev == rev and case.history_info()["can_undo"] is False
    for name in ("notes", "charts", "deck", "ui"):
        case.put_doc(name, {"name": name})
    assert sorted(p.name for p in (case.dir / "docs").iterdir()) == ["charts.json", "deck.json", "notes.json", "ui.json"]
    for bad in ("secrets", "../case", "notes.json", ""):
        with pytest.raises(NotFound):
            case.get_doc(bad)
        with pytest.raises(NotFound):
            case.put_doc(bad, {})
    with pytest.raises(UserError):
        case.put_doc("notes", ["not", "an", "object"])


def test_the_files_registry_is_saved_and_not_undoable(case):
    def register(registry: dict) -> str:
        fid = case.next_id(registry, "file")
        registry["files"][fid] = {"id": fid, "name": "shipments.csv", "size": 10, "sheets": []}
        return fid

    assert case.update_files(register) == "f1" and case.update_files(register) == "f2"
    assert list(case.files) == ["f1", "f2"] and read_json(case.dir / "files.json")["seq"] == {"file": 2}
    assert case.undo() is None and case.rev == 2
    with pytest.raises(KeyError):
        case.update_files(lambda registry: registry["nope"]["x"])
    assert list(case.files) == ["f1", "f2"]


def test_queries_run_on_their_own_cursor_under_the_lock(case):
    assert case.query("SELECT 1 AS a, 'x' AS b") == (["a", "b"], [(1, "x")])
    assert case.query("SELECT ? + 1 AS n", [41]) == (["n"], [(42,)])
    assert case.query("SELECT 7 / 0 AS blank")[1] == [(None,)]  # dividing by zero gives blank, not Infinity
    with case.db() as cur:
        cur.execute("CREATE TABLE x.t AS SELECT 1 AS a")
        assert case.query("SELECT count(*) FROM x.t")[1] == [(1,)]  # the lock is re-entrant
    settings = dict(case.query("SELECT name, value FROM duckdb_settings() WHERE name IN ('threads', 'autoload_known_extensions', 'autoinstall_known_extensions', 'preserve_insertion_order')")[1])
    assert settings == {"threads": "2", "autoload_known_extensions": "false", "autoinstall_known_extensions": "false", "preserve_insertion_order": "true"}


def test_the_database_keeps_time_in_utc_on_every_cursor(case, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")  # whatever the computer's own zone is
    case.close()
    stamp = "SELECT current_setting('TimeZone'), CAST(CAST(TIMESTAMPTZ '2026-03-09 10:00:00+02' AS TIMESTAMP) AS VARCHAR)"
    assert case.query(stamp)[1] == [("UTC", "2026-03-09 08:00:00")]
    with case.db() as cur:
        assert cur.execute(stamp).fetchall() == [("UTC", "2026-03-09 08:00:00")]
    assert str(case.query("SELECT temp_directory FROM (SELECT current_setting('temp_directory') AS temp_directory)")[1][0][0]) == str(case.dir / "tmp")


def test_a_missing_or_unreadable_database_is_recreated_empty(case):
    case.query("CREATE TABLE x.t AS SELECT 1 AS a")
    case.memo["engine"] = "stale"
    case.close()
    (case.dir / "db.duckdb").write_bytes(b"this is not a database" * 50)
    assert case.query("SELECT count(*) FROM duckdb_tables() WHERE schema_name = 'x'")[1] == [(0,)]
    assert "engine" not in case.memo  # what was remembered about the old cache is dropped with it
    case.close()
    (case.dir / "db.duckdb").unlink()
    again = cases.get(case.id)
    assert again.query("SELECT count(*) FROM duckdb_tables() WHERE schema_name = 'x'")[1] == [(0,)]
    assert (case.dir / "db.duckdb").exists()


def test_closing_keeps_tables_and_the_database_reopens_on_use(case):
    case.query("CREATE TABLE x.t AS SELECT 42 AS a")
    case.close()
    case.close()
    assert case.query("SELECT a FROM x.t")[1] == [(42,)]


def test_renaming_and_sizing_the_case(case):
    case.rename("  Late   deliveries ")
    assert case.name == "Late deliveries" and case.summary() == {"id": case.id, "name": "Late deliveries", "updated": case.meta["updated"]}
    for bad in ("", "   ", None, "x" * 81):
        with pytest.raises(UserError):
            case.rename(bad)
    rev = case.rev
    case.set_size(3, 24070)
    assert read_json(case.dir / "case.json")["rows"] == 24070 and case.rev == rev
