"""The formal term for an aggregation, as sentences say it: "Sum units", "Count distinct region",
"Percentile 90 weight", "Weighted mean cost by units", "Percent where late is yes".

    AGG                 {agg: term}; the labels the catalog shows for the same aggregations
    agg_said(part)      an AggPart (SPEC 2.3), or {"kind": "share", "where": Filter}, in a sentence
"""

from __future__ import annotations

from typing import Any

from app.filters import describe_filter

AGG = dict(
    sum="Sum", avg="Mean", median="Median", min="Min", max="Max", count="Count", count_distinct="Count distinct",
    p90="90th percentile", stddev="Std dev", var="Variance", first="First", last="Last", mode="Mode", list="List",
    list_distinct="Distinct list", pct="Percentile", product="Product", wavg="Weighted mean", at_max="Arg max",
    at_min="Arg min", corr="Correlation", slope="Slope",
)  # fmt: skip
_SECOND = {"wavg": ("weight", "by"), "at_max": ("by", "by"), "at_min": ("by", "by"), "corr": ("with", "with"), "slope": ("with", "against")}


def agg_said(part: Any) -> str:
    if not isinstance(part, dict):
        return str(part)
    if part.get("kind") == "share":
        text = "Percent"
    else:
        agg = part.get("agg")
        text = AGG.get(agg, str(agg))
        if agg == "pct" and part.get("p") is not None:
            text += f" {part['p']:g}" if isinstance(part["p"], (int, float)) else f" {part['p']}"
        if part.get("col"):
            text += f" {part['col']}"
        key, word = _SECOND.get(agg, ("", ""))
        if key and part.get(key):
            text += f" {word} {part[key]}"
    return f"{text} where {describe_filter(part['where'])}" if part.get("where") else text
