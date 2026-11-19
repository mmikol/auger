"""Runs the blind battery's stages on the 3,000-column file in a process of its own, where
AUGER_FILE_COLUMNS can be raised the way a person raises it (the setting is read once at start).

    python -m tests.validation.generality_blind.heavy_child <data folder>

The caller (test_heavy.py) sets AUGER_DATA, AUGER_FILE_COLUMNS, AUGER_THREADS and
AUGER_MEMORY in the environment. Prints one JSON object: {stage: "ok" | "skip: ..." | "fail: ..."}.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(folder: str) -> None:
    from app.config import settings

    settings.DATA_DIR = Path(folder)  # also given as AUGER_DATA by the caller
    import _pytest.outcomes as outcomes
    from fastapi.testclient import TestClient

    from app import cases
    from app.main import app
    from tests.validation.generality_blind import datasets as D, kit

    data, header, fams, cols = D.wide(3000, 60)
    truth = D.Table("wide.csv", [D.Col(h, f, v) for h, f, v in zip(header, fams, cols)])
    ds = D.Dataset("wide_3000", "3,000 columns x 60 rows", [("wide.csv", data)], [truth])
    api = kit.Api(TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"}))
    out: dict[str, str] = {}
    try:
        built = kit.build(api, ds)
    except BaseException as exc:  # noqa: BLE001 - reported to the caller
        print(json.dumps({"import": f"fail: {exc}"}))
        return
    for stage in ("import", "types", "values", "filter", "computed", "group", "pivot", "join", "union", "export", "code_pandas", "code_sql"):
        try:
            kit.STAGES[stage](api, built)
            out[stage] = "ok"
        except outcomes.Skipped as exc:
            out[stage] = f"skip: {exc.msg}"
        except BaseException as exc:  # noqa: BLE001
            out[stage] = f"fail: {str(exc)[:600]}"
    cases.close_all()
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1])
