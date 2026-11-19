"""The Encoding select of the import settings (agent readers, generality-blind G01), in the browser.

A Czech file in Windows-1250 is read so by itself; the select shows that; picking ISO-8859-2 shows the raw rows read so at
once (š and ž differ between the two), Apply renames the columns and keeps the pick, and the dialog opened again shows
it. The expected texts are the bytes decoded by Python, never what the page says.
"""

from __future__ import annotations

import json
import urllib.request

from tests.verification.ui.conftest import App

ROWS = [["Zboží", "Barva", "Počet"], ["šroubovák", "žlutá", "3"], ["žehlička", "černá", "5"], ["lednička", "bílá", "2"]]


def upload(app: App, case_id: str, name: str, data: bytes) -> dict:
    boundary = "auger-test-boundary"
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
            "Content-Type: text/csv\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(f"{app.base}/api/cases/{case_id}/files", data=body, method="POST",
                                     headers={"X-Auger": "1", "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return json.loads(answer.read())


def test_the_encoding_is_shown_picked_and_kept(app, page) -> None:
    data = "".join(";".join(row) + "\r\n" for row in ROWS).encode("cp1250")
    case_id = app.new_case("Kódování")
    answer = upload(app, case_id, "zbozi.csv", data)
    assert "zbozi.csv: encoding Windows-1250" in answer["notes"]
    table = answer["added"][0]
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".fg-node")
    page.locator('.pb-source [data-act="edit"]').click()
    page.wait_for_selector("dialog.ds-dialog .ds-table")
    select = page.locator(".ds-encoding select")
    assert select.locator("option:checked").inner_text() == "Windows-1250"
    assert page.locator(".ds-raw tbody tr").nth(2).inner_text().split("\t")[-3:] == ROWS[2]  # row 3: no role mark in it
    select.select_option(label="ISO-8859-2")
    other = data.decode("iso8859_2").splitlines()
    page.wait_for_function("(text) => { const row = document.querySelector('.ds-raw tbody tr:nth-child(3)'); return !!row && row.innerText.includes(text); }",
                           arg=other[2].split(";")[0])
    assert page.locator(".ds-raw tbody tr").nth(2).inner_text().split("\t")[-3:] == other[2].split(";")
    page.get_by_role("button", name="Apply").click()
    page.wait_for_selector("dialog.ds-dialog", state="detached")
    params = app.get(case_id, "/state")["recipe"]["nodes"][table]["params"]
    assert params["encoding"] == "ISO-8859-2" and params["columns"] == other[0].split(";")
    page.locator('.pb-source [data-act="edit"]').click()
    page.wait_for_selector("dialog.ds-dialog .ds-table")
    assert page.locator(".ds-encoding select option:checked").inner_text() == "ISO-8859-2"
