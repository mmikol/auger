#!/usr/bin/env python3
"""Write the worst-case fixture deck as a PowerPoint file, for eyeballing.

    .venv/bin/python tools/demo_deck.py OUT.pptx [--split]

The deck uses every layout with the longest text each box is meant to take, a full plan
table, appendix tables that run over several pages, a chart whose picture is missing, pictures
of the wrong shape, slides with empty fields, one slide that is deliberately too full, and
unicode and quotes in the text. Open OUT.pptx in PowerPoint and in Keynote once and look for
text outside its box.

--split also writes every page as its own one-slide file next to OUT (OUT_01.pptx, ...).
macOS Quick Look draws only the first slide of a file, so that is what it needs:

    qlmanage -t -s 1600 -o thumbs OUT_*.pptx        (run outside the Claude Code sandbox)

Prints the pages written and everything check_fit reports. The same fixture is used by
tests/verification/deck/test_pptx_export.py (worst_case()).
"""
from __future__ import annotations

import datetime
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from app import pptx_export  # noqa: E402

WHEN = datetime.datetime(2026, 11, 16, 19, 30)
CASE = "Late deliveries"


def chart_png(width: int, height: int, rows=None, mark: int = 0) -> bytes:
    """A stand-in for a chart capture: ranked bars on white, one bar marked, a faint frame."""
    rows = rows or [("Kestrel Logistics", 47), ("Northline Freight", 9), ("Summit Carriers", 7),
                    ("Pacific Road", 6), ("Bluewater Transport", 6), ("Hightail Express", 5),
                    ("Tri-State Cartage", 4), ("Other (12 carriers)", 5)]
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, width - 1, height - 1), outline="#E1E0D9")
    scale = min(width / 768.0, height / 461.0)
    font = ImageFont.load_default(size=max(10, int(16 * scale)))
    draw.text((int(16 * scale), int(10 * scale)), "Late rate, % of delivered shipments", fill="#52514E", font=font)
    top, step = int(52 * scale), (height - int(64 * scale)) / len(rows)
    label_w, most = int(width * 0.30), max(v for _, v in rows)
    for i, (label, value) in enumerate(rows):
        y = int(top + i * step)
        bar = int((width - label_w - int(90 * scale)) * value / most)
        draw.text((int(16 * scale), y), label, fill="#0B0B0B", font=font)
        draw.rectangle((label_w, y, label_w + bar, y + int(min(24 * scale, step * 0.6))),
                       fill="#2A78D6" if i == mark else "#C3C2B7")
        draw.text((label_w + bar + int(8 * scale), y), f"{value}%", fill="#0B0B0B", font=font)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def worst_case() -> tuple[dict, dict, dict]:
    """(deck, charts, images): the worst-case deck, its chart specs by id, PNG bytes by chart id."""
    source = ("Source: shipments_carriers (shipments_q1.xlsx) · 22,600 shipments · "
              "Feb 2–Mar 29 2026 · excludes cancelled orders")
    charts = {
        "ch1": {"id": "ch1", "type": "bar",
                "headline": "Kestrel out of Reno is late 47% of the time, 41 points above the rest",
                "subtitle": "Late rate by carrier, delivered shipments, Mar 9 - Mar 29",
                "source": "shipments_carriers, 22,600 rows, Feb 2 - Mar 29 2026"},
        "ch2": {"id": "ch2", "type": "bar", "headline": "On Reno lanes only Kestrel is late more than 1 time in 10",
                "subtitle": "Late rate by carrier, Reno lanes, Mar 9 - Mar 29"},
        "ch3": {"id": "ch3", "type": "line",
                "headline": "Kestrel's Reno late rate stepped up in the week of March 9 and has stayed there",
                "subtitle": "Weekly late rate, Kestrel out of Reno vs everyone else",
                "source": "shipments_carriers, 22,600 rows, Feb 2 - Mar 29 2026"},
        "ch4": {"id": "ch4", "type": "heatmap", "headline": "A square picture in a 5:3 slot",
                "source": "shipments_carriers, 22,600 rows, Feb 2 - Mar 29 2026"},
        "ch5": {"id": "ch5", "type": "line", "headline": "A very wide picture in a 5:3 slot",
                "source": "invoices, 9,114 rows, Jan 5 - Mar 29 2026"},
    }
    images = {
        "ch1": chart_png(2304, 1383),
        "ch2": chart_png(1704, 1023, [("Kestrel Logistics", 47), ("Northline Freight", 8), ("Summit Carriers", 6),
                                      ("Pacific Road", 6), ("Other (9 carriers)", 5)]),
        # ch3 has no picture on purpose
        "ch4": chart_png(1200, 1200),
        "ch5": chart_png(2000, 500, [("Before Mar 9", 6), ("After Mar 9", 47)], mark=1),
    }
    main = [
        {"id": "sl1", "group": "main", "role": "answer", "layout": "numbers", "kicker": "Answer", "edited": True,
         "title": ("Fix Kestrel Logistics out of Reno first: it explains 61% of the drop in on-time delivery (94% → 87%) "
                   "and costs about $1.2M a year"),
         "tiles": [
             {"label": "On-time delivery across the network, 8 weeks before and after March 9",
              "value": "94% → 87%",
              "basis": "22,600 delivered shipments, Feb 2–Mar 29 2026; cancelled orders are left out"},
             {"label": "Share of the drop that is Kestrel Logistics out of Reno", "value": "61%",
              "basis": "4.3 of the 7 points; the other 2.7 points are spread over 13 carriers"},
             {"label": "Cost per year if nothing changes", "value": "$1.2M",
              "basis": "about 310 extra late shipments a quarter × $950 each × 4"}],
         "math": "310 extra late shipments per quarter × $950 each × 4 = $1,178,000 a year",
         "bullets": [
             "Move Reno volume off Kestrel for four weeks, starting with the 12 lanes that carry 70% of its late "
             "shipments, and hold the carrier to a weekly on-time review.",
             "Based on 22,600 delivered shipments from Feb 2 to Mar 29 2026; the last week is partial and is left "
             "out of every claim about the trend.",
             "Main caveat: the cost of a late shipment ($950) is my estimate from the penalty clause in the "
             "prompt, not a figure from the invoices."],
         "source": source,
         "notes": {"say": "On-time delivery fell seven points in March, and one carrier on one origin explains "
                          "most of it. Fixing Kestrel out of Reno is worth about $1.2M a year.",
                   "numbers": ["On-time 93.8% → 86.9%: delivered on or before the promised date ÷ "
                               "all delivered shipments.",
                               "22,600 shipments, Feb 2 – Mar 29 2026, cancelled orders excluded."],
                   "assumptions": ["A late shipment costs $950 (my estimate from the penalty clause).",
                                   "No seasonal swing: eight weeks scaled to a year."],
                   "if_asked": [{"q": "Is it noise?",
                                 "a": "No: 9 of 10 weeks since are worse than the typical week before",
                                 "page": "A1"},
                                {"q": "What did you assume?", "a": "Seven things, two of them numbers",
                                 "page": "A2"}]}},
        {"id": "sl2", "group": "main", "role": "driver", "layout": "chart", "kicker": "Driver",
         "title": "Kestrel out of Reno is late 47% of the time, 41 points above the rest of the network",
         "charts": ["ch1"], "callout": {"number": "41 points", "text": "above every other carrier on the same "
                                                                       "Reno lanes since March 9"},
         "bullets": ["Where: Kestrel out of Reno runs 47% late vs 6% elsewhere (2,570 shipments).",
                     "When: since March 9, 9 of 10 weeks are worse than the typical week before.",
                     "Not: region, product family and weekday all show gaps under 2 points."],
         "source": "auto",
         "notes": "SAY: Almost half of Kestrel's Reno shipments arrive late. No other carrier is close.\n"
                  "ASSUMPTIONS\nBlank delivery dates are treated as still in transit.\n"
                  "IF ASKED: Could it be the lanes, not the carrier? → Other carriers on the same lanes "
                  "run 6% → A4"},
        {"id": "sl3", "group": "main", "role": "driver", "layout": "two_charts", "kicker": "Driver",
         "title": "Late deliveries stepped up in the week of March 9, and only on Kestrel’s Reno lanes",
         "subheads": ["Where: late rate by carrier, Reno lanes only",
                      "When: weekly late rate, Kestrel vs everyone else"],
         "charts": ["ch2", "ch3"],
         "strip": "Takeaway: one carrier on one origin explains the step. Nothing else moved by more than 2 "
                  "points in the same weeks, so the fix is local to Reno and not a change to the whole network.",
         "source": "auto"},
        {"id": "sl4", "group": "main", "role": "size", "layout": "numbers", "kicker": "Size",
         "title": "Bringing Kestrel’s Reno lanes up to the rest of the network is worth about $1.2M a year "
                  "(1,240 fewer late shipments)",
         "tiles": [{"label": "Gap to the rest of the network", "value": "41 points",
                    "basis": "47% late on Kestrel’s Reno lanes vs 6% everywhere else"},
                   {"label": "Extra late shipments per quarter", "value": "310",
                    "basis": "41 points × 756 Kestrel shipments out of Reno a quarter"},
                   {"label": "Cost per year", "value": "$1,178,000",
                    "basis": "low $740K at $600 a shipment, high $1.5M at $1,200"}],
         "math": "310 extra late shipments per quarter × $950 each × 4 = $1,178,000",
         "bullets": ["Range: about $740K to $1.5M a year, depending on what a late shipment really costs.",
                     "Left out: lost orders from customers who stopped buying, and the cost of expediting."],
         "source": source},
        {"id": "sl5", "group": "main", "role": "plan", "layout": "plan", "kicker": "Plan and owners",
         "title": "Three actions recover about $1.2M a year; the first shows in the Reno late rate within "
                  "three weeks",
         "plan": [
             {"action": "Stop it now: move the 12 worst Reno lanes from Kestrel to the two backup carriers that "
                        "are already under contract",
              "owner": "Transportation manager, West region", "when": "By April 17",
              "kpi": "Reno late rate: 47% → 20% within three weeks"},
             {"action": "Fix the cause: agree a recovery plan with Kestrel for the driver shortage at its Reno "
                        "terminal, with a weekly on-time review",
              "owner": "Carrier procurement lead", "when": "By May 1",
              "kpi": "Kestrel’s Reno late rate: 47% → 6%, the rest-of-network level"},
             {"action": "Keep it fixed: add a weekly late-rate alert by carrier and origin, so that a step "
                        "like this one is seen within two weeks",
              "owner": "Logistics analytics lead", "when": "By May 15",
              "kpi": "Weeks to notice a 10-point step: 8 → 2"},
             {"action": "Recover the money: claim service credits under the late-delivery clause of the "
                        "contract for March and April",
              "owner": "Finance business partner", "when": "By May 29",
              "kpi": "Credits claimed: $0 → about $190K"}],
         "strip": "Expected result: on-time delivery back to about 93% by the end of May, worth about $1.2M a "
                  "year, with the first effect visible in the Reno late rate within three weeks.",
         "source": source},
        {"id": "sl6", "group": "main", "role": "risks", "layout": "two_columns", "kicker": "Risks and next steps",
         "title": "Three risks could shrink the prize; each has a check that takes less than a week",
         "left": {"head": "Risks", "items": [
             {"bold": "The backup carriers may not have room for 12 more lanes",
              "text": "How I’d check: ask both for committed weekly loads before moving any volume, and "
                      "start with the five largest lanes."},
             {"bold": "The cause may be the Reno terminal, not the carrier",
              "text": "How I’d check: compare other carriers’ Reno pick-ups in the same weeks. So far "
                      "they show no step."},
             {"bold": "$950 for a late shipment may be too high",
              "text": "How I’d check: pull the penalty invoices for March. At $600 the prize is still "
                      "about $740K a year."}]},
         "right": {"head": "Next steps", "items": [
             {"bold": "This week: confirm the driver shortage with Kestrel",
              "text": "One call with the Reno terminal manager; ask for staffing by week since February."},
             {"bold": "Next two weeks: move the first five lanes",
              "text": "Track the Reno late rate every week against the 20% target."},
             {"bold": "By the end of May: decide whether Kestrel keeps Reno",
              "text": "Use the results of the recovery plan and the credits claimed as the basis."}]},
         "strip": "Biggest assumption: a late shipment costs $950. At $600 the yearly size falls from about "
                  "$1.2M to about $740K, and the recommendation does not change.",
         "source": source},
        {"id": "sl7", "group": "main", "role": "custom", "layout": "table", "kicker": "Driver · detail",
         "title": "Twelve Reno lanes carry 70% of Kestrel’s late shipments, and five of them carry half",
         "table": {"columns": ["Lane", "Shipments", "Late", "Late rate", "Share of late", "Typical delay"],
                   "rows": [["Reno → Sacramento", "412", "221", "54%", "18%", "2 days"],
                            ["Reno → Salt Lake City", "388", "190", "49%", "16%", "2 days"],
                            ["Reno → Boise", "301", "152", "50%", "13%", "3 days"],
                            ["Reno → Fresno", "267", "118", "44%", "10%", "1 day"],
                            ["Reno → Las Vegas", "254", "109", "43%", "9%", "1 day"],
                            ["Reno → Portland", "198", "87", "44%", "7%", "2 days"],
                            ["Reno → Bakersfield", "176", "70", "40%", "6%", "1 day"],
                            ["All other Reno lanes (5)", "574", "256", "45%", "21%", "2 days"]]},
         "strip": "Takeaway: moving the first five lanes removes half of the late shipments with the fewest "
                  "changes for the warehouse.",
         "source": source},
        {"id": "sl8", "group": "main", "role": "custom", "layout": "two_charts", "kicker": "Pictures of the wrong shape",
         "title": "A square picture and a very wide one keep their shape and sit in the middle of their slots",
         "subheads": ["Square picture", "Very wide picture"], "charts": ["ch4", "ch5"], "strip": "", "source": "auto"},
        {"id": "sl9", "group": "main", "role": "custom", "layout": "numbers", "kicker": "Too full on purpose: " * 12,
         "title": ("This headline is far too long for two lines at twenty-four points, so it has to be cut off "
                   "with an ellipsis, and the readout check has to say so in plain words before anybody "
                   "presents it to a room full of people who will not wait for a third line of text"),
         "tiles": [{"label": "A label that runs on and on " * 6, "value": "about $1,178,000 a year",
                    "basis": "A note under the number that is much longer than two lines can hold " * 3},
                   {"label": "Short", "value": "61%", "basis": ""},
                   {"label": "", "value": "94.2% → 86.9% (−7.3 points) over 8 weeks", "basis": "x"},
                   {"label": "A fourth number", "value": "4", "basis": "does not fit"}],
         "math": "310 extra late shipments per quarter × $950 each × 4 = $1,178,000 " * 4,
         "bullets": ["Bullet %d says the same long thing again and again so that it needs more room than a "
                     "slide can give to one bullet, however small the type is made to be." % i
                     for i in range(1, 9)],
         "source": "Source: a very long source line " * 12},
        {"id": "sl10", "group": "main", "role": "custom", "layout": "chart",
         "title": "A slide with only a headline: empty fields draw nothing and nothing moves"},
        {},
    ]
    appendix = [
        {"id": "A1", "group": "appendix", "role": "custom", "layout": "table", "kicker": "Appendix",
         "title": "Is it noise?",
         "table": {"columns": ["Check", "What I found", "Reading"],
                   "rows": [["Size against normal wobble",
                             "The change is 41 points; the late rate moved about 3 points week to week before",
                             "Well outside normal"],
                            ["Consistency", "9 of 10 weeks since are worse than the typical week before "
                                            "(about 1 in 100 by coin flip)", "Holds"],
                            ["Enough rows", "2,570 shipments; luck alone moves this about ±2 points, "
                                            "and the gap is 41", "Plenty"],
                            ["Not one bad week", "Without the worst week the gap is still 39 points "
                                                 "(95% of it remains)", "Holds"]]},
         "strip": "Looks real: all four checks pass. Say: “The step is far outside the normal week-to-week "
                  "wobble and has held for nine of ten weeks.”",
         "source": "auto", "charts": ["ch1"],
         "notes": "The fourth check matters most if somebody points at the storm in the week of March 16."},
        {"id": "A2", "group": "appendix", "role": "custom", "layout": "table", "kicker": "Appendix",
         "title": "What did I assume?",
         "table": {"columns": ["Assumption", "Comes from", "Why reasonable", "If wrong"],
                   "rows": [["A late shipment costs $950", "my estimate",
                             "The penalty clause in the prompt is $950 for each late delivery",
                             "At −20% the size is $942K a year; at +20% it is $1.41M"],
                            ["Eight weeks can be scaled to a year (× 6.5)", "my estimate",
                             "Volumes in the eight weeks are flat; there is no sign of a seasonal swing",
                             "A slower summer would shrink the size in proportion"],
                            ["Cancelled orders are left out", "data",
                             "They were never shipped, so they cannot be late", "On-time moves by 0.2 points"],
                            ["Blank delivery dates mean “still in transit”", "data",
                             "All 412 blanks are in the last two weeks", "The late rate rises by 0.3 points"],
                            ["Cartons × 10 = units for the Reno file", "prompt",
                             "The prompt says Reno reports in cartons of ten", "Volumes for Reno would be 10× off"],
                            ["Carrier names that differ only by spelling are one carrier", "data",
                             "“Kestrel Logistics” and “KESTREL LOGISTICS INC.” share one ID",
                             "Kestrel’s volume would be split in two"],
                            ["Rows without a matching invoice are dropped from the cost", "data",
                             "97% of shipments matched an invoice", "The cost could be about 3% higher"]]},
         "source": ""},
        {"id": "A3", "group": "appendix", "role": "custom", "layout": "table", "kicker": "Appendix",
         "title": "What was wrong with the data, and what did I do?",
         "table": {"columns": ["What I found", "Where", "Rows", "What I did", "Effect on the answer"],
                   "rows": [["Delivery dates stored as text in two formats (3/9/2026 and 2026-03-09)",
                             "shipments, Delivered", "22,600", "Read both formats as dates; 37 that could be "
                             "either day or month first were left as they are", "None on the headline number"],
                            ["Carrier names with extra spaces and mixed case", "shipments, Carrier", "418",
                             "Removed the extra spaces and made the case the same", "Kestrel is one carrier, not three"],
                            ["Duplicate shipment rows after the join to carriers", "shipments_carriers", "1,204",
                             "Added up carriers to one row per Carrier Name before joining",
                             "Without this the late count is 5% too high"],
                            ["Units in cartons for the Reno file only", "shipments, Units", "3,870",
                             "Multiplied by 10, as the prompt says", "Reno volume is right; the rate does not move"],
                            ["Cancelled orders mixed in with delivered ones", "shipments, Status", "1,150",
                             "Left them out of every rate", "On-time moves from 86.7% to 86.9%"],
                            ["Blank delivery dates", "shipments, Delivered", "412",
                             "Treated as still in transit and left out", "The late rate would rise by 0.3 points"],
                            ["A total row at the bottom of the sheet", "shipments, last row", "1",
                             "Removed it", "Counts are no longer doubled"],
                            ["Promised dates before the order date", "shipments, Promised", "23",
                             "Left as they are and flagged", "Too few to change anything"],
                            ["Invoice amounts with a currency sign and thousands commas (“$1,250.00”)",
                             "invoices, Amount", "9,114", "Turned into numbers", "Costs can be added up"]]},
         "source": "auto"},
        {"id": "A4", "group": "appendix", "role": "custom", "layout": "table", "kicker": "Appendix",
         "title": "What else did I check?",
         "table": {"columns": ["Dimension", "Largest gap", "Why it is not the story"],
                   "rows": [["Region", "0.8 points", "Inside the normal wobble"],
                            ["Product family", "1.6 points", "Inside the normal wobble"],
                            ["Weekday", "1.9 points", "Mondays are a little worse every week, before and after"],
                            ["Warehouse shift", "1.1 points", "No change at March 9"],
                            ["Customer size", "2.4 points", "Follows the Reno lanes; gone once Kestrel is taken out"],
                            ["Order size", "0.5 points", "Inside the normal wobble"]]},
         "source": "auto"},
        {"id": "A5", "group": "appendix", "role": "custom", "layout": "table", "kicker": "Appendix",
         "title": "How is each number defined?",
         "table": {"columns": ["Number", "Top", "Bottom", "Filters and dates"],
                   "rows": [["Late rate", "Shipments delivered after the promised date", "All delivered shipments",
                             "Delivered only; Feb 2 – Mar 29 2026"],
                            ["On-time delivery", "Shipments delivered on or before the promised date",
                             "All delivered shipments", "Delivered only; Feb 2 – Mar 29 2026"],
                            ["Cost of late (物流コスト)", "Late shipments × $950", "",
                             "Kestrel out of Reno; 97% of shipments matched an invoice"],
                            ["Zürich & Søn “naïve” café \U0001F69A", "€1.250,00 ≥ ¥150",
                             "n/a", "Quotes: \"straight\", 'single', ‘curly’ <tag> & ampersand"]]},
         "source": "auto"},
        {"id": "A6", "group": "appendix", "role": "custom", "layout": "numbers", "kicker": "Appendix",
         "title": "With more time",
         "bullets": ["Ask Kestrel for driver staffing at the Reno terminal by week since February.",
                     "Check the 37 dates that could be read either way against the carrier’s own file.",
                     "Request penalty invoices to replace my $950 estimate; it is the widest-range assumption."],
         "source": ""},
    ]
    return {"seq": 7, "title": CASE, "slides": main + appendix}, charts, images


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1:
        print(__doc__)
        return 2
    out = Path(args[0]).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    deck, charts, images = worst_case()
    out.write_bytes(pptx_export.build_pptx(deck, charts, images, case_name=CASE, when=WHEN))
    pages = pptx_export.deck_pages(deck, charts)
    print(f"{out}  ({len(pages)} pages)")
    if "--split" in argv:
        for i, page in enumerate(pages, 1):
            one = out.with_name(f"{out.stem}_{i:02d}.pptx")
            one.write_bytes(pptx_export.build_pptx({"title": CASE, "slides": [page]}, charts, images,
                                                   case_name=CASE, when=WHEN))
            print(f"  {one.name}  page {page['page']}  ({page.get('layout', '-')})")
    for item in pptx_export.check_fit(deck, charts):
        print(f"  check: page {item['page']} {item['name']}: {item['text']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
