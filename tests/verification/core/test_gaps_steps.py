"""Backend gaps of the Data view (the right panel): the server words every step, counts the cells
a step changed, previews a change to a step where it stands, and answers the columns at any
position of the chain - before the first step, and at a step that does not work.

Counts are checked against a computation of their own: the table is read before and after the
step and compared cell by cell in Python, matched by row identity."""

from __future__ import annotations

import pytest

from app import engine, nodes, steps
from app.errors import NotFound, UserError
from app.filters import describe_filter
from app.sqlutil import ORD, RID, qi
from tests.helpers import add_step, add_table, names, status

HEADER = ["id", "carrier", "units", "delivered_date", "promised_date", "note"]
ROWS = [
    ["S1", "KESTREL", "10", "2026-03-04", "2026-03-02", " x "],
    ["S2", "Kestrel ", "5", "2026-03-01", "2026-03-02", ""],
    ["S3", "kestrel", "", "2026-03-09", "2026-03-09", None],
    ["S4", "Summit", "n/a", "", "2026-03-05", "y"],
    ["S5", "KESTREL", "007", "2026-03-08", "2026-03-03", "a  b"],
    ["S6", " Summit", "7", "2026-03-02", "2026-03-06", "ok"],
]
TYPES = {"units": "int", "delivered_date": "date", "promised_date": "date"}
LATE = {"sql": '"delivered_date" > "promised_date"'}


@pytest.fixture
def shipments(case) -> str:
    return add_table(case, "shipments", HEADER, ROWS, TYPES)


def cells_of(case, table: str, columns: list[str]) -> dict[str, tuple]:
    shown = ", ".join(qi(name) for name in columns)
    return {row[0]: row[1:] for row in case.query(f"SELECT {RID}, {shown} FROM {table} ORDER BY {ORD}")[1]}


def changed_cells(case, nid: str, sid: str, before_at: str) -> int:
    """Cells that read differently after the step `sid` than at `before_at`, counted in Python:
    a blank (nothing, or only spaces) that stays blank is no change."""
    columns = [column["name"] for column in engine.columns_at(case, nid, sid)]
    was = cells_of(case, engine.ensure_at(case, nid, before_at), columns)
    now = cells_of(case, engine.ensure_at(case, nid, sid), columns)

    def blank(value) -> bool:
        return value is None or (isinstance(value, str) and not value.strip())

    return sum(
        not (blank(old) and blank(new)) and old != new
        for rid, row in now.items()
        for old, new in zip(was[rid], row)
    )


# ---------------------------------------------------------------- 1: sentences


def test_a_condition_comparing_two_columns_reads_as_words() -> None:
    assert describe_filter(LATE) == "delivered_date > promised_date"
    assert describe_filter({"sql": "delivered_date<=promised_date"}) == "delivered_date ≤ promised_date"
    assert describe_filter({"sql": ' "units" >= capacity '}) == "units ≥ capacity"
    assert describe_filter({"sql": '"Unit ""A""" = "Unit B"'}) == 'Unit "A" = Unit B'
    assert describe_filter({"sql": "origin <> dest"}) == "origin ≠ dest"
    assert describe_filter({"all": [LATE, {"col": "units", "op": ">", "value": 0}]}) == (
        "delivered_date > promised_date AND units > 0"
    )


@pytest.mark.parametrize("typed", ["units > 5", "units > capacity * 2", "lower(a) = b", "late = true", "a > b AND c > d", "x = null"])
def test_any_other_typed_condition_stays_as_typed(typed: str) -> None:
    assert describe_filter({"sql": typed}) == typed


def test_the_state_the_log_and_the_effects_say_a_step_in_the_same_words(case, shipments) -> None:
    kept = add_step(case, shipments, "filter", where=LATE)
    deduped = add_step(case, shipments, "dedupe", keys=["carrier"])
    sentence = "Filter: delivered_date > promised_date"
    assert steps.describe(steps.get_step(case.recipe["nodes"][shipments], kept)) == sentence
    assert any(entry["label"] == f"shipments: {sentence}" for entry in case.log())
    for found in (engine.statuses(case)[shipments], engine.node_status(case, shipments)):
        assert found["sentences"][kept] == sentence
        assert found["sentences"][deduped] == "Deduplicate on carrier, keep first"
        assert list(found["sentences"]) == [step["id"] for step in case.recipe["nodes"][shipments]["steps"]]
    effects = engine.effects(case, shipments)
    assert effects[kept]["sentence"] == sentence
    assert (effects[deduped]["rows_before"], effects[deduped]["rows_after"]) == (2, 1)  # S1 and S5 are both KESTREL
    assert effects[deduped]["sentence"] == "Deduplicate on carrier, keep first: 1 row dropped"


def test_a_step_that_is_off_or_does_not_run_still_has_its_sentence(case, shipments) -> None:
    made = add_step(case, shipments, "formula", name="double", expr="units * 2")
    used = add_step(case, shipments, "filter", where={"col": "double", "op": ">", "value": 10})
    steps.update_step(case, shipments, made, enabled=False)
    found = status(case, shipments)
    assert found["error"]["step_id"] == used
    assert found["sentences"][made] == "Computed column: double = units * 2"
    assert found["sentences"][used] == "Filter: double > 10"


# ---------------------------------------------------------------- 2: cells changed


def test_effects_count_the_cells_each_step_changed(case, shipments) -> None:
    typed = case.recipe["nodes"][shipments]["steps"][0]["id"]
    order = [typed]
    order.append(add_step(case, shipments, "text", cols=["carrier", "note"], fn="clean"))
    order.append(add_step(case, shipments, "replace", find="kestrel", **{"with": "Kestrel"}, cols=["carrier"]))
    order.append(add_step(case, shipments, "map_values", col="carrier", map={"Summit": "Summit Freight"}))
    order.append(add_step(case, shipments, "fill", col="units", value="0"))
    order.append(add_step(case, shipments, "update", set=[{"col": "units", "expr": "units * 2"}], where=LATE))
    order.append(steps.apply_edits(case, shipments, [{"rid": "2", "col": "note", "value": "typed"}, {"rid": "3", "col": "units", "value": "5"}])["step_id"])
    effects = engine.effects(case, shipments)
    for before, sid in zip(order, order[1:]):  # the first step changes types, which Python would read as other values
        assert effects[sid]["cells"] == changed_cells(case, shipments, sid, before), sid
    # written out by hand: "n/a" and "007" are not the whole numbers they become; S2, S5 and S6 hold stray spaces
    assert effects[order[0]]["cells"] == 2
    assert effects[order[1]]["cells"] == 4
    assert effects[order[6]]["cells"] == 1  # row 3 is S2, whose units were 5 already: typing 5 changes nothing


def test_steps_that_rewrite_no_cells_carry_no_count(case, shipments) -> None:
    kept = add_step(case, shipments, "filter", where=LATE)
    renamed = add_step(case, shipments, "rename", map={"note": "remark"})
    added = add_step(case, shipments, "formula", name="double", expr="units * 2")
    effects = engine.effects(case, shipments)
    for sid in (kept, renamed, added):
        assert "cells" not in effects[sid]
    assert effects[kept] == {"rows_before": 6, "rows_after": 2, "sentence": "Filter: delivered_date > promised_date"}


def test_cells_are_left_out_when_they_cannot_be_counted_in_time(case, monkeypatch) -> None:
    wide = ", ".join(f"'  some   text ' || (i * {n}) AS t{n}" for n in range(1, 7))
    nid = nodes.add_node(case, "sql", [], {"sql": f"SELECT i, {wide} FROM range(800000) r(i)"})
    cleaned = add_step(case, nid, "text", fn="clean")
    assert status(case, nid)["rows"] == 800_000
    monkeypatch.setattr(engine, "BUILD_LIMIT_S", 0.05)
    hurried = engine.effects(case, nid)
    assert hurried[cleaned] == {"rows_before": 800_000, "rows_after": 800_000, "sentence": "Collapse whitespace in all text columns"}
    assert status(case, nid)["status"] == "ok"  # the table itself is untouched by the count that was stopped


# ---------------------------------------------------------------- 3: preview of a change to a step


def test_a_change_to_a_step_is_previewed_where_the_step_stands(case, shipments) -> None:
    replaced = add_step(case, shipments, "replace", find="KESTREL", **{"with": "Kestrel"}, cols=["carrier"], case_sensitive=True)
    add_step(case, shipments, "filter", where={"col": "carrier", "op": "=", "value": "Kestrel"})
    params = {"find": "kestrel", "with": "Kestrel", "cols": ["carrier"]}
    at_end = engine.preview(case, shipments, "replace", params)
    assert (at_end["rows_before"], at_end["changed"]) == (2, 0)  # the table already holds the step, and the filter after it
    in_place = engine.preview(case, shipments, "replace", params, step_id=replaced)
    assert in_place["ok"] and (in_place["rows_before"], in_place["rows_after"], in_place["changed"]) == (6, 6, 3)
    assert {(example["before"], example["after"]) for example in in_place["examples"]} == {("KESTREL", "Kestrel"), ("kestrel", "Kestrel")}
    assert [step["params"]["find"] for step in case.recipe["nodes"][shipments]["steps"][1:2]] == ["KESTREL"]  # nothing saved


def test_a_changed_first_step_is_previewed_against_the_table_before_any_step(case, shipments) -> None:
    typed = case.recipe["nodes"][shipments]["steps"][0]["id"]
    found = engine.preview(case, shipments, "set_types", {"columns": {"units": "decimal"}}, step_id=typed)
    assert found["ok"] and found["rows_before"] == 6
    assert found["lost"] == {"units": 1}  # "n/a"
    assert [column["family"] for column in found["columns"]] == ["text", "text", "decimal", "text", "text", "text"]


def test_a_changed_filter_is_not_applied_on_top_of_itself(case, shipments) -> None:
    kept = add_step(case, shipments, "filter", where=LATE)
    found = engine.preview(case, shipments, "filter", {"where": LATE}, step_id=kept)
    assert (found["rows_before"], found["rows_after"]) == (6, 2)
    broken = engine.preview(case, shipments, "filter", {"where": {"col": "nope", "op": "=", "value": 1}}, step_id=kept)
    assert not broken["ok"] and '"nope"' in broken["error"] and broken["rows_before"] == 6


def test_a_preview_of_a_step_behind_a_failing_one_says_so(case, shipments) -> None:
    made = add_step(case, shipments, "formula", name="double", expr="units * 2")
    used = add_step(case, shipments, "filter", where={"col": "double", "op": ">", "value": 10})
    last = add_step(case, shipments, "sort", by=[{"col": "id"}])
    steps.update_step(case, shipments, made, enabled=False)
    again = engine.preview(case, shipments, "filter", {"where": {"col": "units", "op": ">", "value": 5}}, step_id=used)
    assert again["ok"] and again["rows_before"] == 6  # the failing step itself can be previewed: that is how it gets fixed
    with pytest.raises(UserError) as refused:
        engine.preview(case, shipments, "sort", {"by": [{"col": "id"}]}, step_id=last)
    assert "An earlier step fails" in refused.value.message and '"double"' in refused.value.message
    with pytest.raises(NotFound):
        engine.preview(case, shipments, "sort", {"by": [{"col": "id"}]}, step_id="s999")


# ---------------------------------------------------------------- 4: columns at a position


def test_start_is_the_table_before_its_first_step(case, shipments) -> None:
    add_step(case, shipments, "rename", map={"note": "remark"})
    add_step(case, shipments, "drop_columns", cols=["carrier"])
    start = engine.at_step(case, shipments, engine.START)
    assert [column["name"] for column in start["columns"]] == HEADER
    assert {column["family"] for column in start["columns"]} == {"text"}
    assert (start["rows"], start["stopped_at"]) == (6, None)
    assert engine.columns_at(case, shipments, engine.START) == start["columns"]
    read = case.query(f"SELECT units FROM {engine.ensure_at(case, shipments, engine.START)} ORDER BY {ORD}")[1]
    assert [row[0] for row in read] == [row[2] for row in ROWS]
    assert names(case, shipments) == ["id", "units", "delivered_date", "promised_date", "remark"]


def test_start_of_a_table_without_steps_is_the_table(case) -> None:
    nid = add_table(case, "plain", ["a"], [["1"], ["2"]])
    assert engine.ensure_at(case, nid, engine.START) == engine.ensure(case, nid)


def test_at_a_failing_or_skipped_step_the_columns_are_those_before_the_failing_step(case, shipments) -> None:
    typed = case.recipe["nodes"][shipments]["steps"][0]["id"]
    made = add_step(case, shipments, "formula", name="double", expr="units * 2")
    used = add_step(case, shipments, "filter", where={"col": "double", "op": ">", "value": 10})
    last = add_step(case, shipments, "drop_columns", cols=["note"])
    steps.update_step(case, shipments, made, enabled=False)
    assert status(case, shipments)["skipped_steps"] == [last]
    for at in (used, last, None):
        found = engine.at_step(case, shipments, at)
        assert found["stopped_at"] == used
        assert [column["name"] for column in found["columns"]] == HEADER  # no "double", and "note" is still there
        assert found["rows"] == 6
    assert engine.at_step(case, shipments, typed)["stopped_at"] is None
    assert engine.at_step(case, shipments, made)["stopped_at"] is None  # switched off: the table after the step before it
    with pytest.raises(NotFound):
        engine.at_step(case, shipments, "s999")


# ---------------------------------------------------------------- 8: numbers too long to read


def test_huge_and_tiny_numbers_are_written_the_short_way() -> None:
    assert describe_filter({"col": "units", "op": "<", "value": 1e308}) == "units < 1e+308"
    assert describe_filter({"col": "units", "op": ">", "value": -2.5e-9}) == "units > -2.5e-09"
    assert describe_filter({"col": "units", "op": "between", "value": [1e-7, 10**400]}) == "units Between 1e-07 AND 1e+400"
    assert describe_filter({"col": "units", "op": "in", "value": [1e300, 2]}) == "units In (1e+300, 2)"
    assert len(describe_filter({"col": "units", "op": "<", "value": 1.7976931348623157e308})) < 40


def test_numbers_a_person_can_read_are_written_in_full() -> None:
    assert describe_filter({"col": "units", "op": "<", "value": 1500000.0}) == "units < 1500000"
    assert describe_filter({"col": "id", "op": "=", "value": 123456789012345678}) == "id = 123456789012345678"
    assert describe_filter({"col": "rate", "op": ">=", "value": 0.0005}) == "rate ≥ 0.0005"
    assert describe_filter({"col": "units", "op": "=", "value": 0}) == "units = 0"
