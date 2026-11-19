"""cases: the registry - list, create, open, rename, delete, duplicate, export and import."""

import io
import os
import zipfile

import orjson
import pytest

from app import cases
from app.case import read_json
from app.errors import NotFound, UserError
from tests.helpers import add_step, add_table, make_case, table


def build(case) -> str:
    """A small case with a typed table, a step, a note and an undo step."""
    nid = add_table(case, "shipments", ["id", "units"], [["a", "5"], ["b", "7"], ["c", "x"]], types={"units": "int"})
    add_step(case, nid, "filter", where={"col": "units", "op": "not_blank"})
    case.put_doc("notes", {"text": "Kestrel out of Reno"})
    return nid


def zipped(entries: dict[str, bytes]) -> io.BytesIO:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    buffer.seek(0)
    return buffer


def exported(case) -> dict[str, bytes]:
    path = cases.export_zip(case.id)
    with zipfile.ZipFile(path) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    path.unlink()
    return entries


def test_cases_are_listed_newest_first_without_opening_them(data_dir):
    first, second = cases.create("First"), cases.create("Second")
    cases.close_all()
    listed = cases.list_cases()
    assert [c["name"] for c in listed] == ["Second", "First"]
    assert set(listed[0]) == {"id", "name", "updated", "tables", "rows"}
    assert not (first.dir / "db.duckdb").exists()  # listing (and creating) never opens a database
    cases.get(first.id).rename("First again")
    assert [c["id"] for c in cases.list_cases()] == [first.id, second.id]
    (data_dir / "cases" / "not-a-case").mkdir()
    (data_dir / "cases" / "c_brokenxx").mkdir()
    assert len(cases.list_cases()) == 2


def test_listing_with_no_cases_folder_is_empty():
    assert cases.list_cases() == []


def test_get_returns_the_one_open_case(case):
    assert cases.get(case.id) is case
    cases.close_all()
    reopened = cases.get(case.id)
    assert reopened is not case and reopened.id == case.id and cases.get(case.id) is reopened


@pytest.mark.parametrize("bad", ["c_zzzzzzzz", "", "nope", "../etc", "c_ABCDEFGH", "c_abc", None, "c_abcd1234/../x"])
def test_unknown_or_malformed_ids_are_not_found(case, bad):
    with pytest.raises(NotFound):
        cases.get(bad)


def test_only_a_few_databases_stay_open(data_dir):
    made = [cases.create(f"Case {i}") for i in range(cases.MAX_OPEN + 2)]
    for case in made:
        cases.get(case.id).query("CREATE TABLE x.t AS SELECT 1 AS a")
    still_open = [case for case in made if case._con is not None]
    assert still_open == made[-cases.MAX_OPEN :]
    assert made[0].query("SELECT a FROM x.t")[1] == [(1,)]  # an idle case simply reopens


def test_rename_and_delete(case, data_dir):
    assert cases.rename(case.id, "Renamed").name == "Renamed"
    assert read_json(case.dir / "case.json")["name"] == "Renamed"
    case.query("SELECT 1")
    cases.delete(case.id)
    assert not case.dir.exists() and cases.list_cases() == []
    assert os.listdir(data_dir / "cases") == []  # nothing half-deleted is left behind
    with pytest.raises(NotFound):
        cases.get(case.id)
    with pytest.raises(NotFound):
        cases.delete(case.id)


def test_duplicate_is_a_full_independent_copy(case):
    nid = build(case)
    copy = cases.duplicate(case.id)
    assert copy.id != case.id and copy.name == "Test case copy"
    assert copy.recipe == case.recipe and copy.files == case.files and copy.log() == case.log()
    assert copy.get_doc("notes") == {"text": "Kestrel out of Reno"}
    assert table(copy, nid) == table(case, nid) == [("a", 5), ("b", 7)]  # the data came along
    add_step(copy, nid, "filter", where={"col": "units", "op": ">", "value": 5})
    assert table(copy, nid) == [("b", 7)] and table(case, nid) == [("a", 5), ("b", 7)]
    assert cases.duplicate(case.id).name == "Test case copy 2"
    assert not [p.name for p in case.dir.parent.iterdir() if p.name.startswith(".")]


def test_export_holds_the_case_but_not_the_cache(case):
    build(case)
    (case.dir / "files" / "shipments.csv").write_bytes(b"id,units\na,5\n")
    entries = exported(case)
    assert sorted(entries) == ["case.json", "docs/notes.json", "files.json", "files/shipments.csv", "history.json", "recipe.json"]
    assert orjson.loads(entries["recipe.json"]) == case.recipe
    assert not list((case.dir.parent.parent / "tmp").iterdir())


def test_export_then_import_gives_the_same_case_under_a_new_id(case):
    build(case)
    (case.dir / "files" / "Ünï côdé (1).csv").write_bytes(b"x")
    imported = cases.import_zip(zipped(exported(case)))
    assert imported.id != case.id and imported.name == case.name
    assert imported.recipe == case.recipe and imported.files == case.files
    assert imported.history_info() == case.history_info() and imported.log() == case.log()
    assert imported.get_doc("notes") == case.get_doc("notes")
    assert (imported.dir / "files" / "Ünï côdé (1).csv").read_bytes() == b"x"
    assert read_json(imported.dir / "case.json")["id"] == imported.id
    assert imported.undo() == case.history_info()["undo_label"]
    assert {c["id"] for c in cases.list_cases()} == {case.id, imported.id}


def test_import_accepts_a_zip_that_wraps_the_case_in_one_folder(case):
    build(case)
    wrapped = {f"My case/{name}": data for name, data in exported(case).items()}
    wrapped["__MACOSX/My case/._case.json"] = b"junk"
    assert cases.import_zip(zipped(wrapped)).recipe == case.recipe


def test_import_skips_what_is_not_part_of_a_case(case):
    entries = exported(case) | {"db.duckdb": b"stale cache", "notes.txt": b"x", "tmp/spill": b"x", "docs/deep/x.json": b"{}"}
    imported = cases.import_zip(zipped(entries))
    kept = sorted(p.relative_to(imported.dir).as_posix() for p in imported.dir.rglob("*") if p.is_file())
    assert kept == ["case.json", "docs/deep/x.json", "files.json", "history.json", "recipe.json"]


@pytest.mark.parametrize(
    "escaping",
    ["../evil.txt", "files/../../evil.txt", "/abs/evil.txt", "..\\evil.txt", "files\\..\\..\\evil.txt", "C:/evil.txt", "docs/../../../evil.json"],
)
def test_import_refuses_entries_that_escape_the_folder(case, data_dir, escaping):
    with pytest.raises(UserError) as caught:
        cases.import_zip(zipped(exported(case) | {escaping: b"evil"}))
    assert "outside the EDA folder" in caught.value.message
    assert [c["id"] for c in cases.list_cases()] == [case.id]  # nothing was imported
    written = [p for p in data_dir.parent.rglob("*") if p.is_file() and b"evil" == p.read_bytes()[:4]]
    assert written == [] and not [p for p in (data_dir / "cases").iterdir() if p.name.startswith(".")]


@pytest.mark.parametrize(
    "entries",
    [
        {"recipe.json": b"{}"},  # no case.json
        {"case.json": b'{"name": "x"}'},  # no recipe.json
        {"case.json": b"not json", "recipe.json": b'{"nodes": {}}'},
        {"case.json": b'{"name": "x"}', "recipe.json": b"[]"},
        {"case.json": b'{"name": "x"}', "recipe.json": b'{"schema": 99, "nodes": {}}'},
        {"case.json": b'{"name": "x"}', "recipe.json": b'{"nodes": {"n1": {"name": "a", "inputs": ["n2"]}}}'},
    ],
)
def test_import_refuses_what_is_not_a_readable_case(data_dir, entries):
    with pytest.raises(UserError):
        cases.import_zip(zipped(entries))
    assert cases.list_cases() == []
    assert not (data_dir / "cases").exists() or list((data_dir / "cases").iterdir()) == []


def test_import_refuses_files_that_are_not_zips(data_dir):
    with pytest.raises(UserError) as caught:
        cases.import_zip(io.BytesIO(b"definitely not a zip"))
    assert "not an Auger EDA" in caught.value.message


def test_import_has_a_size_limit(case, monkeypatch):
    monkeypatch.setattr(cases, "IMPORT_SIZE_FACTOR", 0)
    with pytest.raises(UserError) as caught:
        cases.import_zip(zipped(exported(case)))
    assert "Too large" in caught.value.message


def test_make_case_helper_points_the_registry_at_the_folder(tmp_path):
    case = make_case(tmp_path, "Elsewhere")
    assert case.dir.parent == tmp_path / "data" / "cases" and cases.get(case.id) is case
