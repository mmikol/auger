"""Tables with nothing in them: 30,000 orders, 12 columns to cut by, a late flag and a cost drawn
independently of all of them (tests/fixtures/generate_noise.py), 12 seeds, two measures = 24 views.
Whatever the app calls a finding here is a false alarm, so: nothing is told as Solid, "Likely
real" stays rare, and the words say "could be noise" / "no clear pattern".

Measured on these 24 views (2026-11-17; `pytest -s` prints the table again):

    what a user reads                          Solid       Likely real      of
    segments on the cards                      1           0                3,300   (0.03%: one 4.1-sigma draw)
    what stands out on opening                 0           1 (a step)       24 views
    combinations (hot spots)                   0           0                24 views
    trend by week / by day                     0 / 0       1 / 0            24 views each
    before / after, overall                    0           0                24 views
    before / after, segments named             0           3                24 views (judged on rows alone, and says so)
    headline after a click on the widest bar   0           0                24 drills

Before this wave the last line read 5 Solid and 23 Likely real of 40 drills, and 5 of 40 views
showed a "Likely real" combination (see docs/METHODS.md, section 12).
"""

from __future__ import annotations

from collections import Counter

import pytest

from tests.validation.kit import Desk, build, generator, plain, said

SEEDS = range(1, 13)
LATE = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}, "better": "lower"}
COST = {"kind": "agg", "agg": "avg", "col": "cost", "name": "Average cost", "better": "lower"}
HALFWAY = {"kind": "split", "col": "order_date", "at": "2026-02-16"}
REAL = ("solid", "likely")


@pytest.fixture(scope="module")
def census(tmp_path_factory) -> dict:
    """Every label and sentence of the 24 views, of their comparison of the two halves, and of a
    drill into the widest bar of the first card with Size it on top."""
    noise = generator("generate_noise")
    folder = tmp_path_factory.mktemp("noise files")
    desk: Desk = build(tmp_path_factory, "noise")
    labels: dict[str, Counter] = {name: Counter() for name in
                                  ("segments", "standouts", "pairs", "week", "day", "compare", "drivers", "drill")}  # fmt: skip
    texts: dict[str, list[str]] = {name: [] for name in ("segments", "standouts", "trend", "compare", "drill", "size", "all")}
    with desk.at_work():
        tables = desk.drop([noise.write(folder, seed) for seed in SEEDS])
        assert len(tables) == len(SEEDS)
        for nid in tables.values():
            assert desk.table(nid)["rows"] == 30000
            for measure in (LATE, COST):
                out = desk.explore(nid, measure)
                assert len(out["dims"]) >= len(noise.COLUMNS)  # all 12 columns were scanned (plus cuts of the date and the cost)
                for card in out["dims"]:
                    for segment in card["segments"]:
                        labels["segments"][segment["noise"]["label"]] += 1
                        texts["segments"].append(segment["noise"]["text"])
                found = [standout for standout in out["standouts"] if standout["kind"] != "caution"]
                labels["standouts"].update((standout["noise"] or {}).get("label") for standout in found)
                texts["standouts"] += [standout["sentence"] for standout in found]
                labels["pairs"].update(pair["noise"]["label"] for pair in out["pairs"])
                labels["week"][out["trend"]["verdict"]["label"]] += 1
                texts["trend"].append(out["trend"]["verdict"]["sentence"])
                by_day = desk.explore(nid, measure, time={"col": "order_date", "grain": "day"})["trend"]["verdict"]
                labels["day"][by_day["label"]] += 1
                texts["trend"].append(by_day["sentence"])

                halves = desk.explore(nid, measure, compare=HALFWAY)
                labels["compare"][halves["compare"]["noise"]["label"]] += 1
                texts["compare"].append(halves["compare"]["noise"]["text"])
                named = [standout for standout in halves["standouts"] if standout["kind"] in ("segment", "bright_spot", "hot_spot")]
                labels["drivers"].update(standout["noise"]["label"] for standout in named)

                first = out["dims"][0]["segments"]
                widest = max((segment for segment in first if segment["filter"] and segment["gap"] is not None), key=lambda segment: abs(segment["gap"]))
                inside = desk.explore(nid, measure, path=[widest["filter"]])
                labels["drill"][inside["here"]["noise"]["label"]] += 1
                texts["drill"].append(inside["here"]["noise"]["text"])
                assert inside["here"]["noise"]["label"] == widest["noise"]["label"]  # the click does not change the verdict
                sized = desk.size(nid, measure, [widest["filter"]], unit_cost=10)
                if sized["gain"] > 0 and inside["here"]["noise"]["label"] not in REAL:
                    texts["size"].append(sized["sentence"])
                for answer in (out, halves, inside, sized):
                    texts["all"] += said(answer)
    return {"labels": labels, "texts": texts, "views": 2 * len(SEEDS)}


def test_nothing_is_told_as_solid(census):
    labels = census["labels"]
    for told in ("standouts", "pairs", "week", "day", "compare", "drivers", "drill"):
        assert labels[told]["solid"] == 0, (told, labels[told])
    segments = labels["segments"]
    assert sum(segments.values()) > 3000 and segments["solid"] <= 1  # 1 of 3,301: a 4.1-sigma draw on the good side, never a standout


def test_likely_real_stays_rare(census, capsys):
    labels, views = census["labels"], census["views"]
    with capsys.disabled():
        print("\n  pure noise, 24 views - what a user reads: Solid / Likely real / of")
        for told, counted in labels.items():
            print(f"    {told:<10} {counted['solid']:>3} / {counted['likely']:>3} / {sum(counted.values())}")
    segments = labels["segments"]
    assert segments["likely"] + segments["solid"] <= sum(segments.values()) / 1000
    assert labels["standouts"]["likely"] <= 1 and labels["pairs"]["likely"] == 0
    assert labels["week"]["likely"] <= 1 and labels["day"]["likely"] == 0  # 1 of 24: a step by luck in 12 weekly points
    assert labels["compare"]["likely"] == 0 and labels["drivers"]["likely"] <= 3
    assert labels["drill"]["likely"] == 0
    told = sum(labels[name]["likely"] for name in ("standouts", "pairs", "week", "compare", "drill"))
    assert told <= views / 10  # the headline items of a view: under one view in ten


def test_the_words_say_noise_and_invent_no_story(census):
    labels, texts = census["labels"], census["texts"]
    quiet = [text for text in texts["segments"] if text.startswith(("Could be noise", "Too few rows", "Not enough rows"))]
    assert len(quiet) >= len(texts["segments"]) - 1
    assert texts["standouts"].count("No single cut explains much.") == census["views"]
    assert len(texts["standouts"]) <= census["views"] + 1  # and next to it, at most the one step found by luck
    flat = [text for text in texts["trend"] if ": no clear pattern over these " in text]
    assert len(flat) == len(texts["trend"]) - labels["week"]["likely"] - labels["day"]["likely"]
    assert all(text.startswith("Could be noise") for text in texts["compare"])
    assert sum(text.startswith("Could be noise") for text in texts["drill"]) >= len(texts["drill"]) - 1
    # a gap that could be luck is still sized when asked, and the sentence says what it rests on
    assert texts["size"] and all("could be noise" in text or "too few rows" in text for text in texts["size"])
    for text in texts["all"]:
        plain(text)
        assert "It is the combination" not in text
