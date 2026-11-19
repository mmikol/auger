"""app.main includes the router of every module under app/api/ at start-up (task: files, rows,
profile, checks, joins, sql, explore, charts, deck, exports, catalog and selfcheck are always tried)."""

import sys
import types

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

import app.main as main
from app.sqlutil import json_response

EXPECTED = ("files", "rows", "profile", "checks", "joins", "sql", "explore", "charts", "deck", "exports", "catalog", "selfcheck")


def router_saying(word: str) -> APIRouter:
    router = APIRouter(prefix="/api")
    router.add_api_route(f"/said/{word}", lambda: json_response({"said": word}))
    return router


def client() -> TestClient:
    return TestClient(main.create_app(), base_url="http://localhost", headers={"X-Auger": "1"})


def test_the_expected_names_are_all_tried():
    names = main.router_names()
    assert set(EXPECTED) <= set(names) and set(main.CORE_ROUTERS) <= set(names)
    assert names[: len(main.CORE_ROUTERS)] == list(main.CORE_ROUTERS) and len(names) == len(set(names))


@pytest.mark.parametrize("name", EXPECTED)
def test_each_expected_router_is_included_once_it_exists(monkeypatch, name):
    monkeypatch.setitem(sys.modules, f"app.api.{name}", types.SimpleNamespace(router=router_saying(name)))
    assert client().get(f"/api/said/{name}").json() == {"said": name}


def test_a_module_nobody_listed_is_found_in_the_folder(monkeypatch, tmp_path):
    for filename in ("cases.py", "state.py", "nodes.py", "steps.py", "brand_new.py", "_private.py", "notes.txt"):
        (tmp_path / filename).write_text("")
    (tmp_path / "package_too").mkdir()
    (tmp_path / "package_too" / "__init__.py").write_text("")
    monkeypatch.setattr(main, "API_DIR", tmp_path)
    assert main.router_names() == [*main.CORE_ROUTERS, *main.OPTIONAL_ROUTERS, "brand_new", "package_too"]
    monkeypatch.setitem(sys.modules, "app.api.brand_new", types.SimpleNamespace(router=router_saying("new")))
    monkeypatch.setitem(sys.modules, "app.api.package_too", types.SimpleNamespace(router=router_saying("package")))
    app = client()
    assert app.get("/api/said/new").json() == {"said": "new"} and app.get("/api/said/package").json() == {"said": "package"}
    assert app.get("/api/health").json()["ok"] is True  # and the core is still there


def test_the_real_folder_is_read_at_start_up():
    found = main.router_names()
    for path in main.API_DIR.glob("*.py"):
        if not path.stem.startswith("_"):
            assert path.stem in found
    assert "__init__" not in found


def test_a_module_without_a_router_holds_helpers_and_is_skipped(monkeypatch):
    monkeypatch.setitem(sys.modules, "app.api.sql", types.SimpleNamespace(helper=lambda: None))
    assert client().get("/api/health").status_code == 200


def test_a_core_router_that_is_missing_is_an_error(monkeypatch):
    real = main.importlib.import_module

    def missing(name, *args, **kwargs):
        if name == "app.api.steps":
            raise ModuleNotFoundError("No module named 'app.api.steps'", name="app.api.steps")
        return real(name, *args, **kwargs)

    monkeypatch.setattr(main.importlib, "import_module", missing)
    with pytest.raises(ModuleNotFoundError):
        main.create_app()


def test_an_expected_router_that_is_not_written_yet_is_no_error(monkeypatch):
    real = main.importlib.import_module

    def missing(name, *args, **kwargs):
        if name == "app.api.selfcheck":
            raise ModuleNotFoundError("No module named 'app.api.selfcheck'", name="app.api.selfcheck")
        return real(name, *args, **kwargs)

    monkeypatch.setattr(main.importlib, "import_module", missing)
    assert client().get("/api/health").status_code == 200
