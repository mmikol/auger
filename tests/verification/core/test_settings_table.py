"""Every setting as one table (app/settings_table.py, GET /api/settings "table"; agent settings, SPEC 44).

One row per setting the app reads, in the order of auger.env.example: the settings of the start, the files of words and
units, the container's memory and CPUs, then every limit. Each row says the value the app holds, where it came from and
the default. The sources come from AUGER_SOURCES, which the launcher writes; without it a setting that is set says
"environment". Values and sources here are made up for the test, not taken from any dataset.
"""

from __future__ import annotations

from app import config, setting_names, settings_table
from app.config import LIMITS, limits, settings


def rows_by_name(client) -> dict:
    return {row["setting"]: row for row in client.get("/api/settings").json()["table"]}


def test_the_table_lists_every_setting_the_app_reads_in_the_example_file_order(client):
    names = [row["setting"] for row in client.get("/api/settings").json()["table"]]
    app_read = [f"AUGER_{plain.key}" for plain in settings_table.PLAIN if plain.reader == "app"]
    assert names == [*app_read, "AUGER_CONTAINER_MEMORY", "AUGER_CONTAINER_CPUS", *(limit.setting for limit in LIMITS)]
    assert len(names) == len(set(names))


def test_values_are_the_ones_the_app_holds(client, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "PY_MB", 777)
    monkeypatch.setattr(limits, "PAGE_ROWS", 321)
    monkeypatch.setenv("AUGER_CONTAINER_MEMORY", "4608m")
    rows = rows_by_name(client)
    assert rows["AUGER_PY_MB"]["value"] == 777 and rows["AUGER_PY_MB"]["default"] == 2048
    assert rows["AUGER_PAGE_ROWS"]["value"] == 321 and rows["AUGER_PAGE_ROWS"]["default"] == 200
    assert rows["AUGER_DATA"]["value"] == str(settings.DATA_DIR) == str(tmp_path / "data")
    assert rows["AUGER_DATA"]["default"] == str((config.REPO_ROOT / "data").resolve())
    assert rows["AUGER_PORT"]["default"] == 8321 and rows["AUGER_MEMORY"]["default"] == "2GB"
    assert rows["AUGER_CONTAINER_MEMORY"]["value"] == "4608m" and rows["AUGER_CONTAINER_CPUS"]["value"] is None
    for limit in LIMITS:
        assert rows[limit.setting]["default"] == limit.default


def test_without_the_launcher_a_set_variable_comes_from_the_environment(client, monkeypatch):
    monkeypatch.delenv("AUGER_SOURCES", raising=False)
    monkeypatch.setenv("AUGER_THREADS", "2")
    monkeypatch.delenv("AUGER_HIST_BINS", raising=False)
    old_name = setting_names.OLD_PREFIX + "JSON_KEYS"  # the name before the rename counts as set (app/setting_names.py)
    monkeypatch.delenv(setting_names.OLD_PREFIX + "HIST_BINS", raising=False)
    monkeypatch.setenv(old_name, "9")
    rows = rows_by_name(client)
    assert rows["AUGER_THREADS"]["source"] == "environment"
    assert rows["AUGER_HIST_BINS"]["source"] == "default"
    assert rows["AUGER_JSON_KEYS"]["source"] == "environment"


def test_the_launcher_names_the_sources_and_what_it_does_not_name_is_the_default(client, monkeypatch):
    monkeypatch.setenv("AUGER_SOURCES", "PAGE_ROWS:auger.env THREADS:shell MEMORY:derived DATA:compose.yaml")
    monkeypatch.setenv("AUGER_HIST_BINS", "20")  # written out by the launcher, not named: its default
    monkeypatch.setattr(settings, "MEMORY", "2304MiB")
    rows = rows_by_name(client)
    assert [rows[name]["source"] for name in ("AUGER_PAGE_ROWS", "AUGER_THREADS", "AUGER_MEMORY", "AUGER_DATA", "AUGER_HIST_BINS")] == [
        "auger.env", "shell", "derived", "compose.yaml", "default"]
    assert rows["AUGER_MEMORY"]["default"] == rows["AUGER_MEMORY"]["value"] == "2304MiB"  # a derived value is the default
    assert rows["AUGER_DATA"]["default"] == rows["AUGER_DATA"]["value"]  # the container's own folder (compose.yaml)


def test_the_sources_variable_is_read_word_by_word():
    assert settings_table.sources({"AUGER_SOURCES": "  A:shell  B:auger.env C: :x D:derived:more "}) == {
        "A": "shell", "B": "auger.env", "D": "derived:more"}
    assert settings_table.sources({}) == {}
    assert settings_table.source("A", {"AUGER_SOURCES": ""}) == "default"
    assert settings_table.source("A", {"AUGER_A": "1"}) == "environment"
    assert settings_table.source("A", {"AUGER_A": " "}) == "default"  # a blank value is no value


def test_the_page_values_stay_as_they_were(client):
    answer = client.get("/api/settings").json()
    assert set(answer) == {"values", "limits", "settings", "table"}
    assert answer["values"]["PAGE_ROWS"] == limits.PAGE_ROWS
