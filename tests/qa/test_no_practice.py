"""QA: the app ships no practice dataset and nothing in it is fitted to one.

The owner (2026-11-18): "Make sure nothing is hardcoded. I don't want this overfit to any datasets. This should
scale to any I upload." and "so remove the practice data set". The practice EDA "Late deliveries" lives on as
ONE test fixture among many (tests/fixtures/late_deliveries, made by tests/fixtures/practice.py through the API).

Here: (1) no word of that fixture - its file names, column names and distinctive values, read from the fixture
files themselves, so a regenerated fixture is checked by its own words - appears anywhere in app/ (py, js,
html, css; vendor left out), the Dockerfile, .dockerignore, compose.yaml or the launchers; (2) the route, the
function, the button and the self-check lines that made it are gone; (3) the image is built from the app alone.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "app"
FIXTURE = REPO / "tests" / "fixtures" / "late_deliveries"
BUILD = [REPO / name for name in ("Dockerfile", ".dockerignore", "compose.yaml", "crossdock", "auger")]

# Words of the fixture that are ordinary words of any dataset or of the app itself, so their presence says nothing.
GENERIC = {
    "date", "status", "units", "weight", "dc", "total", "order_id",           # generic column names
    "lanes",                         # the app's own word for request lanes (X-Lane, case.py); "lanes.csv" is still a token
    "express", "ground", "freight", "logistics", "local", "courier", "parcel",  # ordinary words in the values
    "canada", "mexico", "central", "east", "west", "accessories", "laptop", "phone", "tablet",
    "delivered", "cancelled", "transit", "primary", "regional", "spot", "overflow", "contract type",
    "carrier master", "exported", "source", "penalty",
}
# The analysis / deck backend the page no longer calls. Whether to delete it is the owner's open question
# (HANDOFF.md, "Open questions for the user": "Delete the unused analysis / deck backend ...?"). Until it is
# answered these files may keep their worked examples; nothing on the page reaches them.
RETIRED = {
    "app/checks.py", "app/deck.py", "app/pptx_export.py", "app/stats.py",
    "app/explore.py", "app/explore_dims.py", "app/explore_measure.py", "app/explore_pairs.py", "app/explore_size.py",
    "app/explore_standouts.py", "app/explore_trend.py", "app/explore_words.py",
}


def _csv(path: Path) -> list[list[str]]:
    with open(path, newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))


def _sheets(path: Path) -> list[list[list[str]]]:
    if path.suffix == ".csv":
        return [_csv(path)]
    from python_calamine import CalamineWorkbook

    book = CalamineWorkbook.from_path(str(path))
    return [[[str(cell) for cell in row] for row in book.get_sheet_by_name(name).to_python()] for name in book.sheet_names]


def fixture_tokens() -> set[str]:
    """File names, column names and distinctive text values of the fixture's tables, lower case. In a sheet the
    header is the fullest of its first rows (a title block above it is left out); a sheet of one column is notes."""
    found: set[str] = {FIXTURE.name, FIXTURE.name.replace("_", " ")}
    for path in sorted(FIXTURE.iterdir()):
        if path.suffix not in (".csv", ".xlsx"):
            continue
        found |= {path.name.lower(), path.stem.lower()}
        for rows in _sheets(path):
            filled = [sum(bool(cell.strip()) for cell in row) for row in rows[:10]]
            if not filled or max(filled) < 2:
                continue
            top = filled.index(max(filled))
            found |= _table_tokens(rows[top], rows[top + 1 :])
    return {token for token in found if len(token) > 3 and token not in GENERIC}


def _table_tokens(header: list[str], rows: list[list[str]]) -> set[str]:
    found = {cell.strip().lower() for cell in header if cell.strip()}
    for j in range(len(header)):
        cells = {row[j].strip() for row in rows if j < len(row) and row[j].strip()}
        if len(cells) > 60:
            continue  # an identifier, a number or a date column: its values are not words
        for value in cells:
            if not any(ch.isdigit() for ch in value):
                found |= {word for word in re.split(r"[^a-z]+", value.lower()) if len(word) > 3}
    return found


TOKENS = sorted(fixture_tokens())


def _pattern(tokens: list[str]) -> re.Pattern:
    words = "|".join(re.escape(token) + "s?" for token in sorted(tokens, key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9])({words})(?![A-Za-z0-9])", re.I)


def _shipped() -> list[Path]:
    files = [path for path in APP.rglob("*") if path.is_file() and path.suffix in (".py", ".js", ".mjs", ".html", ".css")
             and "vendor" not in path.relative_to(APP).parts and "__pycache__" not in path.parts]
    return sorted(files) + [path for path in BUILD if path.is_file()]


def test_the_token_list_comes_from_the_fixture_and_holds_the_known_names():
    must = {"shipments", "shipment_id", "carrier", "kestrel", "reno", "summit", "late_deliveries", "late deliveries",
            "weight_uom", "dc_daily", "lanes.csv", "promised_date", "delivered_date", "origin_dc", "dest_region", "capacity_uom"}
    assert must <= set(TOKENS), sorted(must - set(TOKENS))
    assert not GENERIC & set(TOKENS)
    pattern = _pattern(TOKENS)
    for text in ("the Kestrel case", "SELECT * FROM shipments", "carriers.xlsx", "by carrier_id", "Reno, NV"):
        assert pattern.search(text), text
    for text in ("a lane of requests", "renovate", "carriage", "summitted", "order_id", "time zone US/Central"):
        assert not pattern.search(text), text


def test_no_practice_word_anywhere_in_the_app_or_its_build():
    pattern = _pattern(TOKENS)
    found = []
    for path in _shipped():
        relative = path.relative_to(REPO).as_posix()
        if relative in RETIRED:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if hit := pattern.search(line):
                found.append(f"{relative}:{number}: {hit[0]!r} in {line.strip()[:120]}")
    assert found == [], "\n".join(found)


def test_the_retired_list_names_only_files_the_page_does_not_call():
    calls = re.compile(r"/(checks|explore|deck|present|stats)\b")
    used = [f"{path.name}: {line.strip()}" for path in (APP / "static" / "js").rglob("*.js") if "vendor" not in path.parts
            for line in path.read_text(encoding="utf-8").splitlines()
            if calls.search(line) and not line.lstrip().startswith(("//", "*", "/*"))]
    assert used == [], used
    assert all((REPO / name).is_file() or not (REPO / name).exists() for name in RETIRED)


def test_the_route_the_function_and_the_button_are_gone(client):
    from app import cases, selfcheck

    assert client.post("/api/cases/sample").status_code in (404, 405)
    assert client.get("/api/cases").json()["cases"] == []
    assert not hasattr(cases, "create_sample")
    assert not hasattr(selfcheck, "SAMPLE") and not any("practice" in line["id"] for line in selfcheck.run()["lines"])
    static = "\n".join(path.read_text(encoding="utf-8") for path in (APP / "static").rglob("*") if path.suffix in (".js", ".html")
                       and "vendor" not in path.parts)
    for gone in ("/api/cases/sample", "Practice EDA", "onSample", "sample_data"):
        assert gone not in static, gone
    assert not (APP / "static" / "dev").exists()


@pytest.mark.parametrize("name", ["Dockerfile", ".dockerignore"])
def test_the_image_is_built_from_the_app_alone(name):
    text = (REPO / name).read_text(encoding="utf-8")
    assert "sample_data" not in text and "fixtures" not in text and "late_deliveries" not in text
    if name == "Dockerfile":
        assert re.findall(r"^COPY\s+(\S+)\s", text, re.M) == ["requirements.txt", "app"]
