"""The read behind the Standardize units form and the column menu (SPEC 15.8): which units a column
holds, read from its values (never from its name), at a step or at the end of the path. Nothing is
saved; the read takes its lane from X-Lane.

    POST C/nodes/{nid}/units {"col", "units_from"?, "unit_col"?, "map"?, "at"?} ->
      {"col", "rows", "filled", "numbers",          rows of the table, filled cells, filled cells with a number
       "decimal": {"comma_only", "point_only", "reads": "comma" | "point"}   what "auto" does with "1,234"
       "spellings": [{"token", "rows", "numbers", "unit"?, "label"?, "family"?, "families", "candidates"?, "mapped"?}],
                                                    most common first, at most AUGER_UNIT_SPELLINGS; "" = no unit
       "listed", "distinct", "note",                spellings listed / found; "First 200 of 1,340 spellings
                                                    (AUGER_UNIT_SPELLINGS)" when the list is cut, else null
       "families": [{"family", "label", "rows", "units": [{"value", "label", "name", "rows"?}]}],
                                                    the families found, most rows first: the target can be any
                                                    unit of one of them (the ones found first); "rates" when the
                                                    map holds rates
       "looks": bool}                               a text column whose filled cells mostly read as a number and a
                                                    unit (at least AUGER_UNIT_MENU_PERCENT): its menu offers the step
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Response

from app import cases, ops_units, rows, units
from app.api import request_lane
from app.case import Case
from app.config import limit_said, limits
from app.errors import UserError
from app.ops_base import StepCtx
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}/nodes/{nid}")


def _spelling(token: str, rows_n: int, numbers: int, table: units.Table, extra: dict[str, units.Unit]) -> dict:
    """One spelling found, with what it reads as: the user's map first, then the table."""
    entry: dict[str, Any] = {"token": token, "rows": rows_n, "numbers": numbers}
    mapped = extra.get(token.lower())
    if mapped is not None:
        return {**entry, "unit": mapped.id, "label": mapped.label, "family": mapped.family, "families": [mapped.family], "mapped": True}
    found = table.find(token) if token else []
    entry["families"] = [match.family for match in found]
    known = [match for match in found if match.unit is not None]
    if len(found) == 1 and known:
        entry.update(unit=known[0].unit.id, label=known[0].unit.label, family=known[0].family)
    candidates = [unit for match in found for unit in ([match.unit] if match.unit else match.candidates)]
    if len(candidates) > 1:
        entry["candidates"] = [unit.as_option() for unit in candidates]
    return entry


def found_units(case: Case, nid: str, body: dict, lane: str | None = None) -> dict:
    if not isinstance(body, dict):
        raise UserError("Send the column to read.")
    table = units.table()
    extra = units.read_map(body.get("map"), table, limits.UNIT_MAP_MAX, limit_said("UNIT_MAP_MAX"))
    most = limits.UNIT_SPELLINGS
    with rows._open(case, nid, lane, body.get("at")) as (cur, view):
        params = {key: body.get(key) for key in ("col", "units_from", "unit_col")}
        relation, filled, both = ops_units.readings(params, StepCtx(view.table, view.columns, view.node["name"]))
        votes = (
            "count(*) FILTER (WHERE __u_np IS NULL AND __u_nc IS NOT NULL), count(*) FILTER (WHERE __u_nc IS NULL AND __u_np IS NOT NULL)"
            if both else "0, 0"
        )
        totals = cur.execute(
            f"SELECT count(*), count(*) FILTER (WHERE {filled}), count(__u_n) FILTER (WHERE {filled}), {votes} FROM ({relation})"
        ).fetchone()
        found = cur.execute(
            f"SELECT __u_token, count(*) AS n, count(__u_n), count(*) OVER () FROM ({relation}) WHERE {filled} "
            f"GROUP BY __u_token ORDER BY n DESC, __u_token LIMIT {most}"
        ).fetchall()
    all_rows, filled_n, numbers, comma_only, point_only = totals
    distinct = found[0][3] if found else 0
    spellings = [_spelling(token, n, read, table, extra) for token, n, read, _ in found]
    families: dict[str, dict] = {}
    for entry in spellings:
        for family in entry["families"]:
            place = families.setdefault(family, {"family": family, "rows": 0, "found": {}})
            place["rows"] += entry["numbers"]
            if entry.get("unit") and entry.get("family") == family:
                place["found"][entry["unit"]] = place["found"].get(entry["unit"], 0) + entry["numbers"]
    rates = [unit for unit in extra.values() if unit.family == units.RATES]
    if rates:
        families.setdefault(units.RATES, {"family": units.RATES, "rows": 0, "found": {}})
    listed = []
    for place in sorted(families.values(), key=lambda place: -place["rows"]):
        family = place["family"]
        options = rates if family == units.RATES else table.options(family)
        ranked = sorted(options, key=lambda unit: -place["found"].get(unit.id, 0))  # stable: the table's order after the ones found
        listed.append({
            "family": family, "label": "Rates" if family == units.RATES else table.families[family], "rows": place["rows"],
            "units": [unit.as_option(place["found"].get(unit.id)) if unit.id in place["found"] else unit.as_option() for unit in ranked],
        })
    with_unit = sum(entry["numbers"] for entry in spellings if entry["families"])
    tokens = [entry["token"] for entry in spellings if entry["families"]]
    share = with_unit / filled_n * 100 if filled_n else 0
    looks = bool(both and with_unit and share >= limits.UNIT_MENU_PERCENT and not units.multipliers_only(tokens))
    return {
        "col": view.col(body.get("col"))["name"], "rows": all_rows, "filled": filled_n, "numbers": numbers,
        "decimal": {"comma_only": comma_only, "point_only": point_only, "reads": "comma" if comma_only > point_only else "point"},
        "spellings": spellings, "listed": len(spellings), "distinct": distinct, "families": listed, "looks": looks,
        "note": f"First {len(spellings):,} of {distinct:,} spellings (AUGER_UNIT_SPELLINGS)" if distinct > len(spellings) else None,
    }  # fmt: skip


@router.post("/units")
def post_units(case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    """The units a column holds, for the Standardize units form and the column menu."""
    return json_response(found_units(cases.get(case_id), nid, body, lane))
