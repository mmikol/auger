"""Every kind of table as pandas (SPEC 36.2), on tables of its own: a French shop's sales (accents,
blanks, a decimal amount, a paid flag, times of day), its shops and a list of daily rates. The table's
generated pandas is run as a Python table over the same inputs (in the worker) and must give the
engine's table: names, types, identities, order, every cell. The engine is the reference."""

from __future__ import annotations

import pytest

from app import nodes
from tests.helpers import add_table
from tests.verification.code.test_code_tables import twin

SALES = [
    ["Lyon", "2026-01-05", "12.50", "3", "oui", "2026-01-05 09:15:00", "café; thé"],
    ["Lille", "2026-01-31", "8.00", "1", "non", "2026-01-31 17:40:00", "pain"],
    ["lyon ", "2026-02-02", "", "2", "oui", "2026-02-02 12:00:00", ""],
    [None, "2026-02-14", "5.25", "", "", "", "café"],
    ["Paris", "2026-03-30", "40.10", "7", "non", "2026-03-30 23:59:59", "thé; thé; sucre"],
    ["Lille", "2026-03-30", "8.00", "1", "oui", "2026-03-30 08:00:00", "pain;  ;pain"],
    ["Éze", "", "100", "10", "oui", "2026-04-01 10:30:00", None],
]
SALES_TYPES = {"jour": "date", "montant": "decimal", "qte": "int", "paye": "bool", "heure": "datetime"}
SHOPS = [["Lyon", "Rhône", "2019-05-01"], ["lille", "Nord", "2020-01-01"], ["Paris", "Paris", "2018-03-15"], ["Lyon", "doublon", "2021-01-01"], [None, "?", None]]
RATES = [["2026-01-01", "1.10"], ["2026-02-01", "1.15"], ["2026-03-15", "1.20"], [None, "9.9"]]

SAME = {"on": [{"left": "magasin", "right": "magasin"}]}
FORMS = [
    *[("join", 2, {**SAME, "how": how, "match": match}) for how in ("left", "inner", "full", "right", "left_only", "left_match") for match in ("exact", "loose")],
    ("join", 2, {**SAME, "how": "left", "match": "loose", "one": "first", "prefix": "m_", "take": ["region", "ouverture"]}),
    ("join", 2, {**SAME, "how": "inner", "match": "exact", "one": "last"}),
    ("join", 2, {**SAME, "how": "full", "match": "loose", "one": "first"}),
    ("join", 2, {"how": "cross"}),
    ("join", 2, {"on": [{"left": "jour", "right": "ouverture", "op": ">="}], "how": "inner"}),
    ("join", 2, {"on": [{"left": "jour", "right": "ouverture", "op": "<"}], "how": "left", "one": "last"}),
    *[("join", 2, {"on": [{"left": "magasin", "right": "magasin"}, {"left": "jour", "right": "ouverture", "op": op}], "how": how})
      for how in ("full", "right", "left_match", "left_only") for op in (">", "<=")],
    ("join", 2, {"on": [{"left": "jour", "right": "ouverture", "op": ">"}], "how": "full", "one": "first"}),
    ("join", 3, {"on": [{"left": "jour", "right": "debut", "op": "nearest_before"}], "how": "left"}),
    ("join", 3, {"on": [{"left": "jour", "right": "debut", "op": "nearest_before"}], "how": "inner", "prefix": "taux_"}),
    ("append", 2, {"by": "name"}),
    ("append", 2, {"by": "position", "columns": "all", "label": False}),
    ("lookup", 2, {"cols": ["magasin"], "key": "magasin", "value": "region", "default": "inconnu", "match": "loose"}),
    ("group", 1, {"by": [{"col": "magasin"}], "aggs": [{"agg": a, "col": "montant"} for a in ("sum", "avg", "median", "min", "max", "count", "count_distinct", "p90", "stddev", "var", "first", "last", "mode", "product")]}),
    ("group", 1, {"by": [{"col": "jour", "grain": "month"}], "aggs": [{"agg": "list", "col": "magasin", "sep": " / "}, {"agg": "list_distinct", "col": "magasin"}, {"agg": "pct", "col": "qte", "p": 25}]}),
    ("group", 1, {"by": [{"col": "heure", "grain": "hour"}], "aggs": [{"agg": "wavg", "col": "montant", "weight": "qte"}, {"agg": "at_max", "col": "magasin", "by": "montant"}, {"agg": "at_min", "col": "magasin", "by": "qte"}]}),
    ("group", 1, {"by": [{"col": "heure", "grain": "dow"}, {"col": "paye"}], "aggs": [{"agg": "corr", "col": "montant", "with": "qte"}, {"agg": "slope", "col": "montant", "with": "qte"}, {"agg": "count", "where": {"col": "paye", "op": "=", "value": True}}]}),
    ("group", 1, {"by": [{"col": "qte", "bins": [2, 5]}], "aggs": [{"agg": "sum", "col": "montant", "where": {"col": "magasin", "op": "contains", "value": "l"}}], "gaps": True}),
    ("group", 1, {"by": [{"col": "jour", "grain": "week"}], "aggs": [{"agg": "count"}], "gaps": True}),
    ("group", 1, {"by": [{"col": "magasin"}, {"col": "jour", "grain": "quarter"}], "aggs": [{"agg": "sum", "col": "qte"}], "subtotals": True}),
    ("group", 1, {"by": [], "aggs": [{"agg": "count"}, {"agg": "max", "col": "heure"}]}),
    ("pivot", 1, {"rows": [{"col": "magasin"}], "columns": {"col": "paye"}, "value": {"agg": "sum", "col": "montant"}}),
    ("pivot", 1, {"rows": [{"col": "jour", "grain": "month"}], "columns": {"col": "magasin"}, "value": {"agg": "count"}, "show": "col", "total_row": True, "total_col": True}),
    ("pivot", 1, {"rows": [{"col": "magasin"}], "columns": {"col": "jour", "grain": "year"}, "value": {"agg": "sum", "col": "montant"},
                  "more": [{"name": "Ventes", "agg": "count"}], "show": "all", "total_col": True}),
    ("pivot", 1, {"rows": [{"col": "magasin"}], "columns": {"col": "paye"}, "value": {"agg": "sum", "col": "qte"}, "only": ["true"], "total_col": True}),
    ("unpivot", 1, {"columns": ["montant", "qte"], "names_to": "mesure", "values_to": "valeur"}),
    ("explode", 1, {"col": "articles", "by": ";", "position": True}),
    ("transpose", 1, {"names": "magasin"}),
    ("count_values", 1, {"columns": ["magasin", "paye"]}),
    ("describe", 1, {"columns": None}),
    ("relate", 1, {"columns": None}),
    ("sequence", 0, {"what": "dates", "from": "2026-01-31", "to": "2026-07-01", "step": 1, "unit": "month", "name": "fin"}),
    ("sequence", 0, {"what": "numbers", "from": "0.5", "to": "2", "step": "0.25", "name": "pas"}),
    ("blank", 0, {"columns": ["nom", "prénom"]}),
]  # fmt: skip


@pytest.fixture
def inputs(case) -> list[str]:
    sales = add_table(case, "ventes", ["magasin", "jour", "montant", "qte", "paye", "heure", "articles"], SALES, types=SALES_TYPES)
    shops = add_table(case, "magasins", ["magasin", "region", "ouverture"], SHOPS, types={"ouverture": "date"})
    rates = add_table(case, "cours", ["debut", "taux"], RATES, types={"debut": "date", "taux": "decimal"})
    return [sales, shops, rates]


@pytest.mark.parametrize("kind, count, form", FORMS, ids=[f"{kind}-{number}" for number, (kind, _, _) in enumerate(FORMS)])
def test_every_kind_of_table_as_pandas_gives_the_engines_table(case, inputs, kind, count, form) -> None:
    chosen = [inputs[0], inputs[2]] if count == 3 else inputs[:count]
    entry = twin(case, nodes.add_node(case, kind, chosen, form), f"{kind} {form}")
    assert entry["how"] == "pandas" and "sql(" not in entry["code"] and "duckdb" not in entry["code"]


def test_a_list_column_explodes_as_json_items(case, inputs) -> None:
    from tests.helpers import add_step

    add_step(case, inputs[0], "formula", name="liste", expr="str_split(articles, ';')")
    add_step(case, inputs[0], "formula", name="nombres", expr="[qte, NULL, qte * 2]")
    for name in ("liste", "nombres"):
        entry = twin(case, nodes.add_node(case, "explode", [inputs[0]], {"col": name, "how": "json", "position": True}), f"explode {name}")
        assert entry["how"] == "pandas"
