"""The practice EDA from four dropped files to an exported deck, through the HTTP API only, the
way a user drives it: drop the files, take the offered fixes, join, explore, compare, size, pin,
export. Every number that reaches a sentence or a slide is compared with truth.json and with
`practice_plain`, which works the case out again from the csv files in plain Python.
"""

from __future__ import annotations

import io
import json
import re
import zipfile

import pytest

from tests.validation import practice_plain as plain_python
from tests.validation.kit import Desk, build, plain, said

TRUTH = json.loads((plain_python.FOLDER / "truth.json").read_text())
PLANTED = TRUTH["planted_segment"]
FILES = ("shipments.csv", "lanes.csv", "carriers.xlsx", "dc_daily.csv")
FIXES = ("exact_copies", "spellings:status", "spellings:carrier", "spellings:carrier:close", "repeated_key:shipment_id")
LATE = {"kind": "share", "name": "Late rate", "where": {"sql": '"delivered_date" > "promised_date"'}, "better": "lower"}
KESTREL = {"col": "carrier", "op": "=", "value": "Kestrel Logistics"}
RENO = {"col": "origin_dc", "op": "=", "value": "Reno NV"}
SPLIT = {"kind": "split", "col": "ship_date", "at": TRUTH["period"]["change_date"]}
COST = {"unit_cost": PLANTED["penalty_per_late_shipment"], "unit_name": "late shipment"}
CARRIER_KEY = [{"left": "carrier", "right": "Carrier Name"}]
LANE_KEY = [{"left": "origin_dc", "right": "origin_dc"}, {"left": "dest_region", "right": "dest_region"}]


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


@pytest.fixture(scope="module")
def raw(tmp_path_factory) -> Desk:
    """The four files dropped, nothing else done."""
    desk = build(tmp_path_factory, "as it arrives")
    with desk.at_work():
        desk.tables = desk.drop([plain_python.FOLDER / name for name in FILES])
    return desk


@pytest.fixture(scope="module")
def fixed(tmp_path_factory) -> Desk:
    """The files dropped, the offered fixes taken on the shipments, the carrier master joined on."""
    desk = build(tmp_path_factory, "practice")
    with desk.at_work():
        desk.tables = desk.drop([plain_python.FOLDER / name for name in FILES])
        ships = desk.tables["shipments"]
        desk.taken = [desk.take(ships, check, "Keep the last" if check.startswith("repeated_key") else None) for check in FIXES]
        joined = desk.post("nodes", {"kind": "join", "inputs": [ships, desk.tables["carriers"]], "params": {"on": CARRIER_KEY}})
        desk.tables["joined"] = joined["id"]
    return desk


@pytest.fixture(scope="module")
def truth_rows() -> list[dict]:
    return plain_python.cleaned()


def test_the_files_arrive_with_their_traps_named(raw, monkeypatch):
    desk, files = raw.open(monkeypatch), TRUTH["files"]["shipments.csv"]
    ships = desk.tables["shipments"]
    assert desk.table(ships)["rows"] == files["rows_in_file"] == len(plain_python.read("shipments.csv"))
    found = desk.checks(ships)
    assert found["exact_copies"]["rows"] == files["exact_duplicate_rows"]
    assert found["repeated_key:shipment_id"]["title"].startswith(f"{files['stale_in_transit_copies']} shipment_id values repeat")
    assert found["negatives:units"]["rows"] == files["negative_units_rows"] and found["far_out:units"]["rows"] == 1
    assert {"spellings:carrier", "spellings:carrier:close", "spellings:status", "mixed_units:weight_uom", "out_of_scope:status"} <= set(found)
    assert found["mixed_units:weight_uom"]["explained_by"]["values"] == ["Columbus OH"]
    for check in found.values():
        for text in said(check):
            plain(text)
    # the carrier master is read below its two title rows; the totals row of dc_daily is gone
    assert desk.table(desk.tables["carriers"])["rows"] == 4
    names = [column["name"] for column in desk.get(f"nodes/{desk.tables['carriers']}/columns")["columns"]]
    assert "Carrier Name" in names and "Penalty per Late Shipment" in names
    daily = plain_python.read("dc_daily.csv")
    assert desk.table(desk.tables["dc_daily"])["rows"] == len(daily) - 1 and daily[-1]["dc"].upper().startswith("TOTAL")
    assert "mixed_units:capacity_uom" in desk.checks(desk.tables["dc_daily"])
    assert any(check.startswith("repeated_key:") for check in desk.checks(desk.tables["lanes"]))


def test_the_offered_fixes_give_the_true_table(fixed, truth_rows, monkeypatch):
    desk = fixed.open(monkeypatch)
    ships = desk.tables["shipments"]
    assert desk.table(ships)["rows"] == TRUTH["files"]["shipments.csv"]["true_shipments"] == len(truth_rows)
    left = set(desk.checks(ships))
    assert not left & set(FIXES) and not any(check.startswith(("spellings", "repeated_key", "exact")) for check in left)
    # the saved table, read back as a csv file, is the plain-Python one row for row
    saved = desk.rows(ships)
    assert sorted(row["shipment_id"] for row in saved) == sorted(row["shipment_id"] for row in truth_rows)
    want = {row["shipment_id"]: row for row in truth_rows}
    for row in saved:
        mine = want[row["shipment_id"]]
        assert (row["carrier"], row["status"], row["origin_dc"]) == (mine["carrier"], mine["status"], mine["origin_dc"])
        assert (row["ship_date"], row["promised_date"]) == (mine["ship_date"].isoformat(), mine["promised_date"].isoformat())
        assert row["delivered_date"] == (mine["delivered_date"].isoformat() if mine["delivered"] else "")
    penalty = {row["Penalty per Late Shipment"] for row in desk.rows(desk.tables["carriers"])}
    assert {float(value) for value in penalty} == {PLANTED["penalty_per_late_shipment"]}


def test_the_joins_say_what_they_would_do(fixed, truth_rows, monkeypatch):
    desk = fixed.open(monkeypatch)
    ships, carriers, lanes = (desk.tables[name] for name in ("shipments", "carriers", "lanes"))
    edges = {(edge["from"], edge["to"]): edge for edge in desk.get("join/suggestions")["edges"]}
    assert edges[(ships, lanes)]["on"] == LANE_KEY and (ships, carriers) not in edges  # that join is built already
    best = desk.post("join/suggest", {"left": ships, "right": carriers})["pairs"][0]
    assert [{"left": best["left"], "right": best["right"]}] == CARRIER_KEY
    # the carrier master: one carrier is not in it, and no shipment is doubled
    orphans = sum(row["carrier"] == "Local Courier Co" for row in truth_rows)
    seen = desk.post("join/preview", {"left": ships, "right": carriers, "on": CARRIER_KEY})
    assert seen["relationship"] == "many-to-one" and seen["result_rows"] == len(truth_rows)
    assert [(miss["key"], miss["rows"]) for miss in seen["left"]["unmatched"]] == [(["Local Courier Co"], orphans)]
    assert desk.table(desk.tables["joined"])["rows"] == len(truth_rows)
    # the lanes: "Reno, NV" is spelled differently, and one lane is listed twice (rows would double)
    listed = [(row["origin_dc"], row["dest_region"]) for row in plain_python.read("lanes.csv")]
    matches = [listed.count((row["origin_dc"], row["dest_region"])) for row in truth_rows]
    seen = desk.post("join/preview", {"left": ships, "right": lanes, "on": LANE_KEY})
    assert seen["left"]["unmatched_rows"] == matches.count(0) == sum(row["origin_dc"] == "Reno NV" for row in truth_rows)
    assert seen["result_rows"] == sum(max(count, 1) for count in matches) > len(truth_rows)
    assert not seen["right"]["key_unique"] and seen["right"]["repeated_keys"] == 1
    assert all(miss["closest"][0] == "Reno, NV" and miss["fixes"] for miss in seen["left"]["unmatched"] if miss["key"][0] == "Reno NV")


def test_explore_tells_the_planted_story(fixed, truth_rows, monkeypatch):
    desk = fixed.open(monkeypatch)
    out = desk.explore(desk.tables["joined"], LATE)
    overall, delivered, late = plain_python.rate(truth_rows)
    assert out["rows"] == {"scope": len(truth_rows), "here": len(truth_rows)}
    assert (out["here"]["n"], out["here"]["a"]) == (delivered, late) == (TRUTH["delivered_shipments"], late)
    assert out["here"]["value"] == pytest.approx(overall, abs=1e-12) and round(overall, 4) == TRUTH["late_rate"]["overall"]
    assert out["here"]["left_out"]["rows"] == len(truth_rows) - delivered
    verdict = out["trend"]["verdict"]
    assert (verdict["kind"], verdict["label"], verdict["at"]) == ("jump", "solid", TRUTH["period"]["change_date"])
    assert out["suggest"]["split_at"] == TRUTH["period"]["change_date"]
    # what stands out: the step in time, then the combination Kestrel x Reno; nothing else is blamed
    told = [standout for standout in out["standouts"] if standout["kind"] not in ("caution", "bright_spot")]
    assert [standout["kind"] for standout in told] == ["time", "hot_spot"]
    spot = told[1]
    assert sorted(spot["filter"], key=lambda step: step["col"]) == [KESTREL, RENO] and spot["noise"]["label"] == "solid"
    both = [row for row in truth_rows if row["carrier"] == "Kestrel Logistics" and row["origin_dc"] == "Reno NV"]
    kestrel_elsewhere = [row for row in truth_rows if row["carrier"] == "Kestrel Logistics" and row["origin_dc"] != "Reno NV"]
    reno_others = [row for row in truth_rows if row["carrier"] != "Kestrel Logistics" and row["origin_dc"] == "Reno NV"]
    assert spot["sentence"].startswith(
        f"Kestrel Logistics + Reno NV: {pct(plain_python.rate(both)[0])} (Kestrel Logistics "
        f"elsewhere {pct(plain_python.rate(kestrel_elsewhere)[0])}, others on Reno NV {pct(plain_python.rate(reno_others)[0])})."
    )
    for text in said(out):
        plain(text)
    # drilled in, since the step: the planted segment itself
    since = desk.explore(desk.tables["joined"], LATE, path=[KESTREL, RENO, {"col": "ship_date", "op": ">=", "value": SPLIT["at"]}])
    assert since["here"]["n"] == PLANTED["delivered_after"] and round(since["here"]["value"], 4) == PLANTED["late_rate_after"]
    assert round(since["here"]["rest"]["value"], 4) != PLANTED["rest_late_rate_after"]  # the rest of ALL dates: not the benchmark


def test_before_and_after_the_step_agrees_with_truth(fixed, truth_rows, monkeypatch):
    desk = fixed.open(monkeypatch)
    before, after = plain_python.split(truth_rows)
    out = desk.explore(desk.tables["joined"], LATE, compare=SPLIT, dims=[{"col": "carrier"}, {"col": "origin_dc"}, {"col": "service_level"}])
    told = out["compare"]
    assert (told["a"]["n"], told["b"]["n"]) == (plain_python.rate(before)[1], plain_python.rate(after)[1])
    assert told["a"]["value"] == pytest.approx(plain_python.rate(before)[0], abs=1e-12)
    assert told["b"]["value"] == pytest.approx(plain_python.rate(after)[0], abs=1e-12)
    assert (round(told["a"]["value"], 4), round(told["b"]["value"], 4)) == (TRUTH["late_rate"]["before"], TRUTH["late_rate"]["after"])
    assert told["sentence"].startswith("Late rate went 6.6% → 12.4% (+5.9 points).") and told["noise"]["label"] == "solid"
    tables = {"carrier": "late_rate_by_carrier", "origin_dc": "late_rate_by_dc", "service_level": "late_rate_by_service"}
    for card in out["dims"]:
        column = card["dim"]["col"]
        mine = (plain_python.by(before, column), plain_python.by(after, column))
        assert {segment["key"] for segment in card["segments"]} == set(mine[0]) == set(TRUTH[tables[column]]["before"])
        for segment in card["segments"]:
            key, cmp = segment["key"], segment["cmp"]
            assert cmp["a_value"] == pytest.approx(mine[0][key][0], abs=1e-12) and cmp["b_value"] == pytest.approx(mine[1][key][0], abs=1e-12)
            assert round(cmp["a_value"], 4) == TRUTH[tables[column]]["before"][key]["late_rate"]
            assert round(cmp["b_value"], 4) == TRUTH[tables[column]]["after"][key]["late_rate"]
        assert sum(segment["cmp"]["contribution"] for segment in card["segments"]) == pytest.approx(told["delta"], abs=1e-12)
    drivers = {standout["filter"]["value"] for standout in out["standouts"] if standout["kind"] == "segment"}
    assert drivers == {"Kestrel Logistics", "Reno NV"}
    automatic = desk.explore(desk.tables["joined"], LATE, compare=SPLIT)
    assert {standout["filter"]["value"] for standout in automatic["standouts"] if standout["kind"] == "segment"} == {"Kestrel Logistics", "Reno NV"}
    for text in said(out):
        plain(text)
        assert "work shifting" not in text and "higher-" not in text and "lower-" not in text


def test_size_it_on_the_fixed_table_is_the_planted_answer(fixed, truth_rows, monkeypatch):
    desk = fixed.open(monkeypatch)
    desk.checks(desk.tables["joined"])  # the Data view has looked at the table: nothing open that changes the figure
    out = desk.size(desk.tables["joined"], LATE, [KESTREL, RENO], **COST)
    mine = plain_python.sizing(truth_rows)
    assert (out["rows"], out["days"], out["since"]) == (mine["volume"], mine["days"], SPLIT["at"]) == (PLANTED["delivered_after"], 21, "2026-03-09")
    assert out["level"] == pytest.approx(mine["level"], abs=1e-12) and out["target"] == pytest.approx(mine["target"], abs=1e-12)
    assert out["gain"] == pytest.approx(mine["gain"], abs=1e-9) and round(out["gain"], 1) == PLANTED["excess_late_shipments_after"]
    assert out["money"]["per_week"] == pytest.approx(mine["money_per_week"], abs=1e-9)
    assert round(out["money"]["per_week"], 2) == PLANTED["excess_penalty_per_week_usd"]
    assert (round(out["level"], 4), round(out["target"], 4)) == (PLANTED["late_rate_after"], PLANTED["rest_late_rate_after"])
    assert out["sentence"] == (
        "If Kestrel Logistics → Reno NV matched everything else since Mar 9, 2026 (47.2% → 6.2%): about 548 fewer late "
        "shipments in 21 days, 183 a week ($1,141–$2,283)."
    )
    assert out["math"] == (
        "(47.2% here − 6.2% everything else since Mar 9, 2026) × 1,334 of volume = 547.9 late shipments in 21 days; "
        "× 7 ÷ 21 = 182.6 a week; × $12.50 each = $2,283 a week; half-way: 273.9."
    )
    assert out["benchmark"]["label"] == "everything else since Mar 9, 2026" and out["guard"]["label"] == "holds"
    # one amount, one rounding, wherever it is told: the sentence, the sum, the short sum of the slide, the number tile
    weekly = f"${round(PLANTED['excess_penalty_per_week_usd']):,}"
    assert out["worth"] == {"per": "a week", "low": "$1,141", "high": weekly, "range": f"$1,141–{weekly}"} and weekly == "$2,283"
    assert out["math_short"] == "(47.2% − 6.2%) × 1,334 = 547.9 late shipments in 21 days = 182.6 a week × $12.50 = $2,283 a week"


def test_a_direction_that_was_guessed_is_never_a_silent_nothing_to_gain(fixed, monkeypatch):
    """A "% of rows where" measure sent without a name and without "better": its name has no word like
    "late", so higher is taken as better and the planted segment looks fine. The sentence says what it took."""
    desk = fixed.open(monkeypatch)
    unnamed = {"kind": "share", "where": LATE["where"]}
    out = desk.size(desk.tables["joined"], unnamed, [KESTREL, RENO])
    assert out["gain"] == 0 and out["sentence"] == (
        "Kestrel Logistics → Reno NV is already at or better than everything else since Mar 9, 2026 (47.2% vs 6.2%): nothing to gain. "
        "Takes higher as better, from the measure's name."
    )
    plain(out["sentence"])
    turned = desk.size(desk.tables["joined"], {**unnamed, "better": "lower"}, [KESTREL, RENO])
    assert round(turned["gain"], 1) == PLANTED["excess_late_shipments_after"] and "takes" not in turned["sentence"]


def test_size_it_on_the_table_as_it_arrives_is_a_different_figure_and_says_so(raw, monkeypatch):
    """The same clicks without the fixes: other spellings of Kestrel are outside the segment and
    inside "everything else", copies are counted twice. The arithmetic is right for those rows
    (plain Python agrees), the figure is not the one to defend, and the screen says so."""
    desk = raw.open(monkeypatch)
    ships = desk.tables["shipments"]
    open_now = desk.checks(ships)
    out = desk.size(ships, LATE, [KESTREL, RENO], **COST)
    mine = plain_python.sizing(plain_python.as_it_arrives())
    assert out["rows"] == mine["volume"] == 1237 and out["gain"] == pytest.approx(mine["gain"], abs=1e-9)
    assert round(out["gain"], 1) == 503.5 != PLANTED["excess_late_shipments_after"]
    assert round(out["money"]["per_week"], 2) == round(mine["money_per_week"], 2) == 2097.96
    assert out["sentence"] == (
        "If Kestrel Logistics → Reno NV matched everything else since Mar 9, 2026 (47.4% → 6.7%): about 504 fewer late "
        "shipments in 21 days, 168 a week ($1,049–$2,098). "
        "Not final: 4 open data problems."
    )
    assert out["math"].startswith("(47.4% here − 6.7% everything else since Mar 9, 2026) × 1,237 of volume = 503.5 late shipments")
    warned = [text for text in out["caveats"] if text.startswith("Open in Data - ")]
    titles = [open_now[check]["title"] for check in ("exact_copies", "spellings:carrier", "spellings:carrier:close", "repeated_key:shipment_id")]
    assert sorted(text.split(" - ", 1)[1].rsplit(": ", 1)[0] for text in warned) == sorted(titles)
    for text in said(out):
        plain(text)


def slide_texts(pptx: bytes) -> list[str]:
    """The text of every slide of an exported deck, in order."""
    with zipfile.ZipFile(io.BytesIO(pptx)) as book:
        names = sorted((name for name in book.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)),
                       key=lambda name: int(re.search(r"\d+", name).group(0)))  # fmt: skip
        return [" ".join(re.findall(r"<a:t>([^<]*)</a:t>", book.read(name).decode("utf-8"))) for name in names]


def test_pinned_slides_and_the_exported_deck_carry_the_same_numbers(fixed, truth_rows, monkeypatch):
    desk = fixed.open(monkeypatch)
    joined = desk.tables["joined"]
    asked = {"node": joined, "measure": LATE, "scope": None, "path": [], "compare": SPLIT}
    compared = desk.explore(joined, LATE, compare=SPLIT)
    driver = next(s for s in compared["standouts"] if s["kind"] == "segment" and s["filter"] == KESTREL)
    deck = desk.get("deck/view")["deck"]
    by_role = {slide["role"]: slide["id"] for slide in deck["slides"] if slide["group"] == "main"}
    pinned = desk.post("pin", {"chart": driver["chart"], "explore": asked, "slide": by_role["driver"]})
    before, after = (plain_python.by(part, "carrier")["Kestrel Logistics"][0] for part in plain_python.split(truth_rows))
    facts = {fact["key"]: fact["value"] for fact in pinned["chart"]["facts"]}
    assert pinned["slide"] == by_role["driver"] and "Kestrel Logistics" in pinned["chart"]["headline"]
    assert any(value == pytest.approx(after, abs=1e-12) for value in facts.values() if isinstance(value, float))
    assert any(value == pytest.approx(before, abs=1e-12) for value in facts.values() if isinstance(value, float))
    plain(pinned["chart"]["headline"])
    # Size it, kept on the Size slide the way the Explore view keeps it
    body = {"node": joined, "measure": LATE, "scope": None, "path": [KESTREL, RENO], "benchmark": "rest", **COST}
    sized = desk.post("explore/size", body)
    deck = desk.get("docs/deck")
    slide = next(slide for slide in deck["slides"] if slide["id"] == by_role["size"])
    slide.update(title="Matching the rest is worth about $2,283 a week", math=sized["math"], sizing=body,
                 tiles=[{"value": "$1,141–$2,283", "label": "a week", "basis": "from half-way to all the way"},
                        {"value": "183", "label": "fewer late shipments a week", "basis": sized["benchmark"]["label"]},
                        {"value": "47.2% → 6.2%", "label": "Late rate", "basis": "Kestrel Logistics → Reno NV"}])  # fmt: skip
    assert desk.client.put(f"{desk.root}/docs/deck", json=deck).status_code == 200
    notes = desk.get("docs/notes")
    notes.setdefault("assumptions", []).append({"id": "a1", "text": "Cost of one late shipment", "value": 12.5, "unit": "$ per late shipment", "source": "carriers.xlsx"})
    assert desk.client.put(f"{desk.root}/docs/notes", json=notes).status_code == 200

    appendix = {slide["id"]: slide for slide in desk.get("deck/auto")["slides"]}
    for slide in appendix.values():
        for text in said(slide):
            plain(text)
        for row in slide["table"]["rows"]:
            for cell in row:
                plain(str(cell))
    flat = {key: " | ".join(" | ".join(map(str, row)) for row in slide["table"]["rows"]) for key, slide in appendix.items()}
    mine = plain_python.sizing(truth_rows)
    for factor in (0.8, 1.2):  # the size with the cost of one late shipment a fifth lower and higher
        assert f"${mine['per_week'] * 12.5 * factor:,.0f}" in flat["A2"], flat["A2"]
    assert "36" in flat["A3"] and "18" in flat["A3"] and not appendix["A1"]["empty"] and not appendix["A5"]["empty"]
    # "Is it noise?" tests the driver chart's segment (Kestrel, all dates) against everything else
    here = plain_python.rate([row for row in truth_rows if row["carrier"] == "Kestrel Logistics"])
    rest = plain_python.rate([row for row in truth_rows if row["carrier"] != "Kestrel Logistics"])
    assert f"{here[1]:,} rows vs {rest[1]:,} elsewhere" in flat["A1"]
    assert f"The gap is {(here[0] - rest[0]) * 100:.1f} points;" in flat["A1"]
    assert f"Kestrel Logistics: {pct(here[0])} vs {pct(rest[0])} elsewhere" in flat["A4"]
    assert "(delivered_date > promised_date) Is not null" in flat["A5"] and "IS NOT" not in flat["A5"]  # the formal operator (SPEC 41)

    made = desk.client.post(f"{desk.root}/deck/export.pptx", json={"stamp": "20261117_1500"})
    assert made.status_code == 200 and ".pptx" in made.headers["content-disposition"]
    texts = slide_texts(made.content)
    whole = " ".join(texts)
    assert "$1,141–$2,283" in whole and sized["math"][:80] in whole  # a long sum is cut to fit its box
    assert "At 10 $ per late shipment the size is $1,826 a week; at 15 $ per late shipment, $2,739 (now $2,283)." in whole
    assert pinned["chart"]["headline"] in whole
    plain(whole)
