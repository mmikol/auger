"""The blind battery keeps one temp data folder while its own tests run (package scope), so each dataset is imported
once and every stage reads the same EDA (tests/helpers.py gives each test its own folder; this
folder's `data_dir` replaces that fixture here). Nothing touches ./data."""

from __future__ import annotations

from pathlib import Path
from typing import Iterator

import pytest
from fastapi.testclient import TestClient

from app import cases
from app.config import settings
from tests.validation.generality_blind import datasets, kit


@pytest.fixture(scope="package")
def blind_root(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    before = settings.DATA_DIR
    root = tmp_path_factory.mktemp("blind") / "data"
    settings.DATA_DIR = root
    yield root
    cases.close_all()
    _BUILT.clear()
    settings.DATA_DIR = before


@pytest.fixture(autouse=True)
def data_dir(blind_root: Path) -> Path:
    from app.config import settings as current

    assert current.DATA_DIR == blind_root, "the blind battery lost its data folder"
    return blind_root


@pytest.fixture(scope="package")
def api(blind_root: Path) -> kit.Api:
    from app.main import app

    return kit.Api(TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"}))


_BUILT: dict[str, kit.Built] = {}


@pytest.fixture
def built(api: kit.Api):
    def get(name: str) -> kit.Built:
        if name not in _BUILT:
            _BUILT[name] = kit.build(api, datasets.make(name))
        return _BUILT[name]

    return get


def pytest_terminal_summary(terminalreporter) -> None:  # noqa: ANN001 - pytest's own hook
    """One line with the peak memory of this process and of the largest child (workers, script.py, heavy_child)."""
    import resource
    import sys

    scale = 1 if sys.platform == "darwin" else 1024  # bytes on macOS, kilobytes on Linux
    own = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 1e6
    child = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * scale / 1e6
    terminalreporter.write_line(f"blind battery: peak memory {own:,.0f} MB in this process, {child:,.0f} MB in the largest child")
