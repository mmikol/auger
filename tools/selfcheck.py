"""The self-check in a terminal: `.venv/bin/python -m tools.selfcheck` prints the report of
GET /api/selfcheck as plain lines and exits 1 when a line failed. It uses the data folder the app
would use (AUGER_DATA) and needs no running app."""

from __future__ import annotations

import sys

from app import cases, selfcheck


def main() -> int:
    try:
        report = selfcheck.run()
    finally:
        cases.close_all()
    sys.stdout.write(selfcheck.as_text(report) + "\n")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
