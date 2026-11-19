"""Settings on the start page (agent settings, SPEC 44): the gear in the header opens a read-only table of every
setting with its value, source and default, from GET /api/settings "table".

The server is started the way a person starts it without Docker: `./auger local`, with a settings file of our own
(AUGER_ENV_FILE under tmp_path, never the project's auger.env), one variable set in the shell, and a throwaway data
folder on a free port. So the table shows the whole chain: the file, the shell winning over it, the defaults.
"""

from __future__ import annotations

import os
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

from app import setting_names

ROOT = Path(__file__).resolve().parents[3]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def launched(browser, tmp_path):
    """./auger local on a free port; its settings file sets two limits, the shell sets one of them again."""
    port = _free_port()
    settings_file = tmp_path / "auger.env"
    settings_file.write_text("AUGER_PAGE_ROWS=350\nAUGER_CROSS_JOIN_ROWS=12500000\nAUGER_HIST_BINS=30\n", encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if not key.startswith((setting_names.PREFIX, setting_names.OLD_PREFIX))}
    env.update(AUGER_ENV_FILE=str(settings_file), AUGER_PORT=str(port), AUGER_DATA=str(tmp_path / "data"),
               AUGER_THREADS="2", AUGER_MEMORY="1GB", AUGER_HIST_BINS="25", AUGER_NO_OPEN="1")  # fmt: skip
    server = subprocess.Popen([str(ROOT / "auger"), "local"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    base = f"http://127.0.0.1:{port}"
    for _ in range(200):
        try:
            urllib.request.urlopen(base + "/api/health", timeout=1)
            break
        except OSError:
            if server.poll() is not None:
                raise RuntimeError("the app exited while starting: " + server.stderr.read())
            time.sleep(0.1)
    yield base
    server.terminate()
    server.wait(timeout=15)


def table_rows(page) -> dict:
    return page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.settings-table tbody tr')].map((tr) =>
        [tr.querySelector('th').textContent, {cells: [...tr.querySelectorAll('td')].map((td) => td.textContent),
                                               set: tr.classList.contains('settings-set')}]))""")


@pytest.mark.parametrize("width", [1440, 1100])
def test_the_gear_opens_every_setting_with_its_value_source_and_default(launched, new_page, width):
    page = new_page()
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(launched + "/#/")
    gear = page.locator(".home-head .home-settings")
    assert gear.get_attribute("aria-label") == "Settings"
    gear.click()
    dialog = page.locator("dialog[open]")
    dialog.locator(".settings-table").wait_for()
    assert dialog.locator("h2, .ui-dialog-title").first.text_content().strip() == "Settings"
    assert page.locator(".settings-table thead th").all_text_contents() == ["Setting", "Value", "Source", "Default"]
    rows = table_rows(page)
    assert rows["AUGER_PAGE_ROWS"] == {"cells": ["350", "auger.env", "200"], "set": True}
    assert rows["AUGER_CROSS_JOIN_ROWS"] == {"cells": ["12500000", "auger.env", "5000000"], "set": True}
    assert rows["AUGER_HIST_BINS"] == {"cells": ["25", "shell", "20"], "set": True}  # the shell wins over the file
    assert rows["AUGER_CHART_POINTS"] == {"cells": ["2000", "default", "2000"], "set": False}
    assert rows["AUGER_SERIAL_FIRST_YEAR"]["cells"] == ["1990", "default", "1990"]  # a year, written as a year
    assert rows["AUGER_WORDS"] == {"cells": ["–", "default", "–"], "set": False}
    assert rows["AUGER_CONTAINER_MEMORY"]["cells"] == ["–", "default", "–"]  # no container under ./auger local
    api = page.evaluate("fetch('/api/settings').then((r) => r.json()).then((a) => a.table.map((row) => row.setting))")
    assert list(rows) == api  # one row per setting of the server's table, in its order
    # read only and no prose: no field, no button but the dialog's close, no paragraph
    assert dialog.locator("input, textarea, select").count() == 0
    assert dialog.locator("p").count() == 0
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    box = dialog.bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= width
    page.keyboard.press("Escape")
    page.locator("dialog[open]").wait_for(state="detached")
    assert gear.is_visible()


def test_the_table_reads_in_the_dark_theme_too(launched, new_page):
    page = new_page(dark=True)
    page.goto(launched + "/#/")
    page.locator(".home-settings").click()
    page.locator(".settings-table").wait_for()
    colours = page.evaluate("""() => {
        const cell = document.querySelector('.settings-table tbody th');
        const head = document.querySelector('.settings-table thead th');
        return [getComputedStyle(cell).color, getComputedStyle(head).backgroundColor];
    }""")
    ink, head = (tuple(int(part) for part in colour[colour.index("(") + 1 : -1].split(",")[:3]) for colour in colours)
    assert sum(ink) / 3 > 180 and sum(head) / 3 < 80  # light text on a dark header: the dark tokens are in use
