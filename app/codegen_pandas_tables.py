"""Every kind of table as pandas (SPEC 33): what the Map shows for a table's start when its switch
says pandas. The rule is the engine's table: the same rows, order, identities (the index), column
names and types. The engine's own SELECT of the table (`base`) is asked for the names and types
it gives, so the code ends on exactly those.

    join       pd.merge on the key texts (joins.key_sql: exact or loose), how left / inner / outer /
               right / cross; left_only and left_match as an isin mask; as-of through pd.merge_asof;
               < <= > >= as every combination filtered
    append     pd.concat of the tables, columns lined up and cast to the type they share
    group      groupby(...).agg(name=(column, function)) - named aggregations
    pivot      groupby over the row and the across values, unstacked into columns
    unpivot    melt, kept in row order
    lookup     Series.map of a dict built from the second table
    sequence   range / pd.DateOffset;  blank: empty columns;  branch: the table as it is
    describe, relate, count_values, transpose, explode: plain pandas of their own
    sql        never here: an SQL table stays SQL (codegen_sql)

    base_pandas(case, cur, node, inputs, base) -> (code, how)   how "pandas", or "none" with code
        that raises NotImplementedError naming the reason
    TABLE_HELPERS                           the helper texts table code may write above `def node`

Formulas inside a table's settings (a dimension's date grain or ranges, a condition of a number,
the key of a join) go through app/codegen_formula.py, so they read exactly as the engine reads them.
"""

from __future__ import annotations

import math
from typing import Any, Callable

import duckdb

from app import codegen_formula as cf
from app import codegen_formula_kit as kit
from app import codegen_tidy as tidy
from app.errors import UserError
from app.sqlutil import ORD, RID, family, find_column, norm, qi

_IN = " " * 4
TEXT = "pd.ArrowDtype(pa.string())"
WS = " \t\n\r\xa0"
NoPandas = cf.NoPandas
q = cf.q


class Code:
    """The lines of one `def node(...)` and the helpers it needs."""

    def __init__(self, columns_out: list[dict]):
        self.lines: list[str] = []
        self.helpers: list[str] = []
        self.out = columns_out

    def add(self, *lines: str) -> None:
        self.lines.extend(lines)

    def helper(self, *texts: str) -> None:
        for text in texts:
            if text not in self.helpers:
                self.helpers.append(text)

    def use(self, *names: str) -> None:
        self.helper(*kit.source(list(names)))

    def text_of(self, sql_type: str, ref: str) -> str:
        """`ref` (a Series of this type) as DuckDB writes it as text: plain pandas for text, numbers,
        dates and yes / no, the general helper only for other types (agent codetidy)."""
        found = tidy.text_code(sql_type, ref)
        if found is None:
            self.use("as_text")
            return f"as_text({ref})"
        if found.startswith("moment_text("):
            self.helper(tidy.MOMENT_TEXT)
        return found

    def scalar_text(self, sql_type: str) -> str:
        """A function that writes one value of this type as DuckDB writes it as text (agent codetidy)."""
        found = tidy.scalar_text(sql_type)
        if found is None:
            self.use("text_of")
            return "text_of"
        return found

    def formula(self, expr: str, columns: list[dict], frame: str, mask: bool = False) -> str:
        found = (cf.condition if mask else cf.to_pandas)(expr, columns, frame)
        self.helper(*found.helpers)
        return found.code

    def typed(self, frame: str = "out") -> None:
        """The last line: every column in the engine's type."""
        listed = ", ".join(f"{q(column['name'])}: {cf.dtype_code(column['type'])}" for column in self.out)
        self.add(f"{frame} = {frame}.astype({{{listed}}})")

    def text(self, header: str, said: str) -> str:
        from app import codegen_tidy  # the operation first, its helpers after it (agent codetidy, SPEC 46)

        return codegen_tidy.cell(header, said, [], self.helpers, self.lines)


def col(name: str, frame: str = "df") -> str:
    return f"{frame}[{q(name)}]"


def _present(column: dict, frame: str = "df") -> str:
    """A column with blank text read as no value."""
    ref = col(column["name"], frame)
    if column.get("family", family(column["type"])) == "text":
        return f'{ref}.mask({ref}.str.strip({q(WS)}) == "")'
    return ref


# ---------------------------------------------------------------- helpers written into the code

KEY_IDS, JOIN_KEY, LOOSE = tidy.KEY_IDS, tidy.JOIN_KEY, tidy.LOOSE  # short, and written only when used (agent codetidy)


# ---------------------------------------------------------------- the kinds


def _branch(ctx: "_Ctx", code: Code) -> str:
    code.add("out = df")
    return "out"


def _blank(ctx: "_Ctx", code: Code) -> str:
    listed = ", ".join(f"{q(name)}: pd.Series(dtype={TEXT})" for name in ctx.node["params"]["columns"])
    code.add(f"out = pd.DataFrame({{{listed}}})")
    return "out"


def _sequence(ctx: "_Ctx", code: Code) -> str:
    from app import ops_combine

    p = ctx.node["params"]
    name = ctx.out[0]["name"]
    step = ops_combine._number(p.get("step", 1), "step")
    if p["what"] == "dates":
        first, last = ops_combine._day(p["from"], "start"), ops_combine._day(p["to"], "end")
        unit = p.get("unit") or "day"
        _, times, fewest = ops_combine.SEQUENCE_UNITS[unit]
        most = (last - first).days // (step * fewest) + 2
        offset = {"day": "days", "week": "weeks", "month": "months", "quarter": "months", "year": "years"}[unit]
        size = step * (3 if unit == "quarter" else 1)
        code.add(
            f"start, end = pd.Timestamp({q(first.isoformat())}), pd.Timestamp({q(last.isoformat())})",
            f"days = [start + pd.DateOffset({offset}=number * {size}) for number in range({most})]  # a day past the month's end becomes its last day",
            "days = [day for day in days if day <= end]",
            f"out = pd.DataFrame({{{q(name)}: pd.Series(days, dtype=\"timestamp[s][pyarrow]\").astype(\"date32[pyarrow]\")}})",
        )
    else:
        first, last = ops_combine._number(p["from"], "start"), ops_combine._number(p["to"], "end")
        count = math.floor((last - first) / step + 1e-9) + 1
        if isinstance(first, int) and isinstance(step, int):
            code.add(f"out = pd.DataFrame({{{q(name)}: pd.Series(range({first}, {first} + {count} * {step}, {step}), dtype=\"int64[pyarrow]\")}})")
        else:
            code.add(f"out = pd.DataFrame({{{q(name)}: np.round({first!r} + np.arange({count}) * {float(step)!r}, 10)}})")
    code.add("out.index = (out.index + 1).astype(str)  # rows are numbered from 1")
    return "out"


def _append(ctx: "_Ctx", code: Code) -> str:
    from app import nodes
    from app.sqlutil import unique_name

    node, inputs = ctx.node, ctx.inputs
    by_position = node["params"]["by"] == "position"
    sent: list[dict[str, str]] = [{} for _ in inputs]
    for output, sources in (node["params"].get("mapping") or {}).items():
        for index, source in enumerate(inputs):
            if source.id in sources:
                sent[index][source.col(sources[source.id])["name"]] = output
    slots: list[tuple[str, list[dict | None]]] = []
    for index, source in enumerate(inputs):
        for position, column in enumerate(source.columns):
            target = sent[index].get(column["name"])
            if by_position and target is None:
                slot = position if position < len(slots) else None
            else:
                wanted = norm(target or column["name"])
                slot = next((i for i, (name, _) in enumerate(slots) if norm(name) == wanted), None)
            if slot is None:
                slots.append((target or unique_name(column["name"], [name for name, _ in slots]), [None] * len(inputs)))
                slot = len(slots) - 1
            slots[slot][1][index] = column
    keep = node["params"].get("columns") or "all"
    if keep != "all":
        slots = [slot for slot in slots if (slot[1][0] is not None if keep == "first" else None not in slot[1])]
    label = unique_name("source_table", [name for name, _ in slots]) if node["params"].get("label", True) else None
    parts = []
    for index, source in enumerate(inputs):
        frame = ctx.frames[index]
        items = []
        for name, members in slots:
            target = nodes.common_type([member for member in members if member is not None])
            member = members[index]
            if member is None:
                items.append(f"{q(name)}: pd.Series(pd.NA, index={frame}.index, dtype={cf.dtype_code(target)})")
            elif member["type"] == target:
                items.append(f"{q(name)}: {col(member['name'], frame)}")
            else:
                items.append(f"{q(name)}: {code.formula(f'CAST({qi(member['name'])} AS {target})', source.columns, frame)}")
        if label:
            items.append(f"{q(label)}: pd.Series({q(source.name)}, index={frame}.index, dtype={TEXT})")
        code.add(f"part_{index} = pd.DataFrame({{{', '.join(items)}}})")
        code.add(f"part_{index}.index = {q(f'{index}:')} + {frame}.index  # the identity says which table a row comes from")
        parts.append(f"part_{index}")
    code.add(f"out = pd.concat([{', '.join(parts)}])")
    return "out"


def _unpivot(ctx: "_Ctx", code: Code) -> str:
    from app import nodes

    source, p = ctx.inputs[0], ctx.node["params"]
    stacked = [source.col(name) for name in p["columns"]]
    chosen = {norm(column["name"]) for column in stacked}
    kept = [column["name"] for column in source.columns if norm(column["name"]) not in chosen]
    target = nodes.common_type(stacked)
    casts = {column["name"]: code.formula(f"CAST({qi(column['name'])} AS {target})", source.columns, "df") for column in stacked if column["type"] != target}
    if casts:
        listed = ", ".join(f"{q(name)}: {value}" for name, value in casts.items())
        code.add(f"df = df.assign(**{{{listed}}})")
    names = [column["name"] for column in stacked]
    code.add(
        "place = {rid: number for number, rid in enumerate(df.index)}",
        f"out = df.melt(id_vars={kept!r}, value_vars={names!r}, var_name={q(p['names_to'])}, value_name={q(p['values_to'])}, ignore_index=False)",
        "out = out.iloc[np.argsort(out.index.map(place), kind=\"stable\")]  # row by row, the columns in their order",
        f"out.index = out.index + \":\" + out[{q(p['names_to'])}]",
    )
    return "out"


def _explode(ctx: "_Ctx", code: Code) -> str:
    from app.sqlutil import unique_name

    source, p = ctx.inputs[0], ctx.node["params"]
    column = source.col(p["col"])
    ref = col(column["name"])
    how = p.get("how", "text")
    if how == "json":
        tree = cf._type_tree(column["type"])
        if column["family"] == "text" or tree[0] == "JSON":
            _json_items(code, ref)
        elif tree[0] == "LIST":  # a list column: its items, each as text (a list or a record inside it as JSON)
            if tidy.plain_json(tree) is None:  # as DuckDB's to_json writes them (agent codetidy)
                code.helper(tidy.AS_JSON)
                written = "as_json(item).strip('\"')"  # a date or a date-time item as its text, as json_extract_string gives it
            else:
                code.helper("import json")
                written = "json.dumps(item, separators=(\",\", \":\"), ensure_ascii=False, default=str)"
            code.add(
                f"found = [None if cell is pd.NA or cell is None else [item if isinstance(item, str) or item is None else {written} for item in cell] for cell in {ref}]",
                "lists = pd.Series([items or [None] for items in found], index=df.index, dtype=object)  # a cell with no item keeps its row, blank",
            )
        else:  # a record or a map (agent codetidy): no list, so every row stays, its cell written as JSON
            inner = tree[1] if tree[0] == "MAP" else tree
            odd = tidy.plain_json(inner[0]) or tidy.plain_json(inner[1]) if tree[0] == "MAP" else tidy.plain_json(tree) if tree[0] == "STRUCT" else tree[0]
            if odd:
                raise NoPandas(f'Explode of "{column["name"]}" as JSON has no pandas form: its values of type {odd} are written as JSON by DuckDB in a way of its own.')
            code.helper(tidy.AS_JSON)
            cell = "dict(cell)" if tree[0] == "MAP" else "cell"  # a map comes as its (key, value) pairs
            code.add(
                "found = [None] * len(df)  # a record is no list",
                f"lists = pd.Series([[None if cell is pd.NA else as_json({cell})] for cell in {ref}], index=df.index, dtype=object)",
            )
    else:
        text = ref if column["family"] == "text" else code.formula(f"CAST({qi(column['name'])} AS VARCHAR)", source.columns, "df")
        code.add(
            f"found = [None if cell is pd.NA else [part.strip({q(WS)}) for part in cell.split({q(p['by'])}) if part.strip({q(WS)})] for cell in {text}]  # trimmed, empty items left out",
            "lists = pd.Series([items or [None] for items in found], index=df.index, dtype=object)  # a cell with no item keeps its row, blank",
        )
    code.add("counts = pd.Series([len(items) if items else 0 for items in found], index=df.index)")
    numbered = unique_name(f"{column['name']}_item", [c["name"] for c in source.columns]) if p.get("position") else None
    code.add(
        f"out = df.assign(**{{{q(column['name'])}: lists}}).explode({q(column['name'])})",
        "number = out.groupby(level=0, sort=False).cumcount() + 1",
    )
    if numbered:
        code.add(f"out.insert(out.columns.get_loc({q(column['name'])}) + 1, {q(numbered)}, number.where(out.index.map(counts) > 0))")
    code.add("out.index = out.index + \":\" + number.astype(str)")
    return "out"


def _json_items(code: Code, ref: str) -> None:
    """The items of a text cell that holds a JSON list (as Explode with how json reads it)."""
    code.helper(tidy.ITEMS_OF)  # after the operation (agent codetidy)
    code.add(
        f"found = [None if cell is pd.NA else items_of(cell) for cell in {ref}]",
        "# a cell that is no list keeps its text; a cell with no item keeps its row, blank",
        f"lists = pd.Series([items if items else [None if items is not None or cell is pd.NA else cell] for items, cell in zip(found, {ref})], index=df.index, dtype=object)",
    )


def _transpose(ctx: "_Ctx", code: Code) -> str:
    from app import nodes

    source, p = ctx.inputs[0], ctx.node["params"]
    header = source.col(p["names"]) if p.get("names") else None
    body = [column for column in source.columns if header is None or column["name"] != header["name"]]
    target = nodes.common_type(body)
    names = [column["name"] for column in ctx.out]
    casts = [code.formula(f"CAST({qi(column['name'])} AS {target})", source.columns, "df") if column["type"] != target else col(column["name"]) for column in body]
    listed = ", ".join(f"{q(column['name'])}: {cast}" for column, cast in zip(body, casts))
    code.add(
        f"cells = pd.DataFrame({{{listed}}})",
        "out = cells.astype(object).T  # one row per column, one column per row",
        f"out.columns = {names[1:]!r}",
        f"out.insert(0, {q(names[0])}, out.index)",
    )
    return "out"


def _count_values(ctx: "_Ctx", code: Code) -> str:
    from app import ops_tables

    source = ctx.inputs[0]
    columns = ops_tables._picked(source, ctx.node["params"]["columns"])
    names = [column["name"] for column in columns]
    made = [column["name"] for column in ctx.out[len(columns) :]]
    keys = ", ".join(_present(column) for column in columns)
    code.helper(KEY_IDS)
    code.add(
        f"out = df.groupby([{keys}], dropna=False, sort=False).size().reset_index(name={q(made[0])})",
        f"out = out.sort_values([{q(made[0])}, *{names!r}], ascending=[False{', True' * len(names)}], na_position=\"last\", kind=\"stable\")",
        f"out[{q(made[1])}] = 100.0 * out[{q(made[0])}] / out[{q(made[0])}].sum()",
        f"out[{q(made[2])}] = 100.0 * out[{q(made[0])}].cumsum() / out[{q(made[0])}].sum()",
        f"out.index = key_ids({', '.join(code.text_of(column['type'], col(column['name'], 'out')) for column in columns)})",
    )
    return "out"


DESCRIBE = '''def described(values, name, kind, number, text):
    """One row of Describe: the column's name and kind, how many cells are filled and blank, the
    different values, the lowest and highest as text (`text` writes a value), for numbers the average and quarters."""
    filled = values.dropna()
    counts = filled.value_counts().reset_index()
    counts.columns = ["value", "count"]
    common = counts.sort_values(["count", "value"], ascending=[False, True], kind="stable")["value"]
    numbers = filled.astype("float64") if number else None
    return {
        "column": name, "type": kind, "filled": len(filled), "blank": len(values) - len(filled), "different values": filled.nunique(),
        "lowest": text(filled.min()) if len(filled) else None, "highest": text(filled.max()) if len(filled) else None,
        "average": numbers.mean() if number and len(filled) else None,
        "lower quarter": numbers.quantile(0.25) if number and len(filled) else None,
        "median": numbers.quantile(0.5) if number and len(filled) else None,
        "upper quarter": numbers.quantile(0.75) if number and len(filled) else None,
        "most common": text(common.iloc[0]) if len(common) else None,
    }'''


def _describe(ctx: "_Ctx", code: Code) -> str:
    from app import ops_tables
    from app.sqlutil import FAMILY_LABEL

    source = ctx.inputs[0]
    columns = ops_tables._picked(source, ctx.node["params"]["columns"])
    code.helper(DESCRIBE)
    rows = ", ".join(
        f"described({_present(column)}, {q(column['name'])}, {q(FAMILY_LABEL.get(column['family'], column['type']))}, {column['family'] in ('int', 'decimal')}, {code.scalar_text(column['type'])})"
        for column in columns
    )
    code.add(f"out = pd.DataFrame([{rows}], columns={list(ops_tables.DESCRIBE_COLUMNS)!r})", "out.index = out[\"column\"]")
    return "out"


def _relate(ctx: "_Ctx", code: Code) -> str:
    from app import ops_tables

    source, names = ctx.inputs[0], ctx.node["params"]["columns"]
    columns = [column for column in ops_tables._picked(source, names) if names is not None or column["family"] in ("int", "decimal")]
    pairs = [(a["name"], b["name"]) for i, a in enumerate(columns) for b in columns[i + 1 :]]
    code.add(
        f"numbers = df[{[column['name'] for column in columns]!r}].astype(\"float64\")",
        "rows = []",
        f"for a, b in {pairs!r}:",
        "    both = numbers[[a, b]].dropna()",
        "    strength = both[a].corr(both[b]) if len(both) else float(\"nan\")",
        '    rows.append({"column a": a, "column b": b, "strength": None if pd.isna(strength) else max(-1.0, min(1.0, strength)), "rows": len(both)})',
        'out = pd.DataFrame(rows, columns=["column a", "column b", "strength", "rows"])',
        'out.index = out["column a"] + "\\x1f" + out["column b"]',
        'strength = out["strength"].astype("float64")',
        "out = out.iloc[np.lexsort((np.arange(len(out)), strength.isna(), -strength.abs().fillna(0)))]  # the strongest first",
    )
    return "out"


def _lookup(ctx: "_Ctx", code: Code) -> str:
    from app import nodes

    table, mapping = ctx.inputs
    p = ctx.node["params"]
    key, value, match = mapping.col(p["key"]), mapping.col(p["value"]), p.get("match") or "exact"
    loose = match == "loose"
    left, right = ctx.frames
    code.add(
        f"keys = {_key(code, key, col(key['name'], right), loose)}",
        "first = keys.notna() & ~keys.duplicated()  # a key that repeats: its first row",
        f"out = {left}.copy()",
    )
    for name in dict.fromkeys(table.col(name)["name"] for name in p["cols"]):
        column = table.col(name)
        kind = nodes.common_type([column, value])
        found = col(value["name"], right) if value["type"] == kind else code.formula(f"CAST({qi(value['name'])} AS {kind})", mapping.columns, right)
        code.add(f"table = dict(zip(keys[first], {cf._wrap(found)}[first]))", f"looked = {_key(code, column, col(name, left), loose)}")
        own = col(name, left) if column["type"] == kind else code.formula(f"CAST({qi(name)} AS {kind})", table.columns, left)
        if p.get("default") is not None:
            own = cf.literal(p["default"]) if kind == "VARCHAR" else cf.literal(_typed_default(p["default"], kind))
        code.add(f"out[{q(name)}] = looked.map(table).where(looked.isin(table.keys()), {own})")
    return "out"


def _key(code: Code, column: dict, ref: str, loose: bool) -> str:
    """The text a join or a lookup compares, a blank being no key (joins.key_sql), written for the
    column's type; only the helpers it needs (agent codetidy)."""
    text = code.text_of(column["type"], ref)
    if loose:
        code.helper(LOOSE)
        text = f"loose({text})"
    elif column.get("family", family(column["type"])) != "text" and not text.startswith("as_text("):
        return text  # a number, a date or yes / no written as text is never blank (and is "string[pyarrow]", as join_key gives)
    code.helper(JOIN_KEY)
    return f"join_key({text})"


def _typed_default(text: str, kind: str) -> Any:
    from app.sqlutil import lit

    with cf._lock:
        return cf._db().execute(f"SELECT TRY_CAST({lit(text)} AS {kind})").fetchone()[0]


# ---- join


def _join(ctx: "_Ctx", code: Code) -> str:
    from app import joins

    left, right = ctx.inputs
    p = ctx.node["params"]
    how, one, prefix = p["how"], p.get("one") or "all", p.get("prefix") or ""
    loose = (p.get("match") or "exact") == "loose"
    a, b = ctx.frames
    pairs = [] if how == "cross" else [(left.col(pair["left"]), right.col(pair["right"]), joins.pair_op(pair)) for pair in p["on"]]
    names = [column["name"] for column in left.columns]
    equal = [(x, y) for x, y, op in pairs if op == "="]
    other = [(x, y, op) for x, y, op in pairs if op not in ("=", "nearest_before")]
    nearest = [(x, y) for x, y, op in pairs if op == "nearest_before"]
    lines = [f"l = {a}.assign(__lrid={a}.index, __lord=range(len({a})))", f"r = {b}.assign(__rrid={b}.index, __rord=range(len({b})))"]
    keys = []
    for number, (x, y) in enumerate(equal):
        lines += [
            f"l[\"__key{number}\"] = {cf._wrap(_key(code, x, col(x['name'], 'l'), loose))}.fillna(\"\\x00left \" + l[\"__lrid\"])  # a blank key matches nothing",
            f"r[\"__key{number}\"] = {cf._wrap(_key(code, y, col(y['name'], 'r'), loose))}.fillna(\"\\x00right \" + r[\"__rrid\"])",
        ]
        keys.append(f"__key{number}")
    if nearest:
        (x, y), = nearest if len(nearest) == 1 else (None,)  # type: ignore[misc]
        if x is None:
            raise NoPandas("A join with two as-of pairs has no pandas form.")
        by = f", by={keys!r}" if keys else ""
        if x["family"] in ("int", "decimal", "date", "datetime") and y["family"] in ("int", "decimal", "date", "datetime"):
            kind = "\"float64\"" if x["family"] in ("int", "decimal") else "\"datetime64[us]\""
            lines += [
                f"l[\"__on\"] = {col(x['name'], 'l')}.astype({kind})  # merge_asof reads plain numbers and moments",
                f"r[\"__on\"] = {col(y['name'], 'r')}.astype({kind})",
            ]
        else:  # text or yes / no (agent codetidy): each value's place in the order DuckDB compares them, a number merge_asof reads
            lines += [
                f"order = {{value: place for place, value in enumerate(sorted(set({col(x['name'], 'l')}.dropna()) | set({col(y['name'], 'r')}.dropna())))}}",
                f"l[\"__on\"] = {col(x['name'], 'l')}.map(order).astype(\"float64\")",
                f"r[\"__on\"] = {col(y['name'], 'r')}.map(order).astype(\"float64\")",
            ]
        lines += [
            "have = l[l[\"__on\"].notna()].sort_values(\"__on\", kind=\"stable\")",
            f"there = r[r[\"__on\"].notna()].sort_values(\"__on\", kind=\"stable\").drop_duplicates([\"__on\"{''.join(', ' + q(k) for k in keys)}])  # of equal rows the first, as DuckDB's ASOF JOIN takes",
            f"closest = pd.merge_asof(have[[\"__on\", \"__lrid\"{''.join(', ' + q(k) for k in keys)}]], there[[\"__on\", \"__rrid\"{''.join(', ' + q(k) for k in keys)}]],"
            f" on=\"__on\"{by}, direction=\"backward\")  # the closest row at or before",
            "l[\"__match\"] = l[\"__lrid\"].map(dict(zip(closest[\"__lrid\"], closest[\"__rrid\"]))).fillna(\"\\x00none \" + l[\"__lrid\"])",
            "r[\"__match\"] = r[\"__rrid\"]",
        ]
        keys = ["__match"]
    if how in joins.LEFT_ALONE:
        if other:  # every pair that the keys allow, kept where the comparisons hold
            extra = [f"r[\"__o{number}\"] = {col(y['name'], 'r')}" for number, (x, y, op) in enumerate(other)]
            tests = " & ".join(f"({col(x['name'], 'both')} {op} both[\"__o{number}\"]).fillna(False)" for number, (x, y, op) in enumerate(other))
            on = f"on={keys!r}" if keys else "how=\"cross\""
            lines += [*extra, f"both = l.merge(r[[*{keys!r}, *{[f'__o{n}' for n in range(len(other))]!r}]], {on})", f"matched = l.index.isin(both[{tests}][\"__lrid\"])"]
            kept = "" if how == "left_match" else "~"
            lines += [f"out = {a}[{kept}matched]", 'out.index = out.index + "-"']
            code.add(*lines)
            return "out"
        test = f"l.set_index({keys!r}).index.isin(r.set_index({keys!r}).index)" if keys else "pd.Series(len(r) > 0, index=l.index)"
        kept = "" if how == "left_match" else "~"
        lines += [f"out = {a}[{kept}{test if keys else 'np.full(len(l), len(r) > 0)'}]", 'out.index = out.index + "-"']
        code.add(*lines)
        return "out"
    right_keys = {norm(y["name"]) for x, y, op in pairs if op == "="}
    wanted = right.columns if p.get("take") is None else list({column["name"]: column for column in map(right.col, p["take"])}.values())
    added = joins.added_names(names, wanted, right_keys, right.name, how, prefix)
    renamed = {column["name"]: f"__r{number}" for number, (column, _) in enumerate(added)}
    lines.append(f"r = r.rename(columns={renamed!r})" if renamed else "r = r.copy()")
    taken = [*renamed.values(), "__rrid", "__rord", *keys]
    for x, y, op in other:
        if y["name"] not in renamed:
            lines.append(f"r[\"__o{len(taken)}\"] = {col(y['name'], 'r')}")
            renamed[y["name"]] = f"__o{len(taken)}"
            taken.append(renamed[y["name"]])
    if one != "all" and how in ("left", "inner") and keys and not other and not nearest:
        lines.append(f"r = r.drop_duplicates({keys!r}, keep={q(one)})  # one match per key: the {one} by the second table's order")
    merge_how = {"left": "left", "inner": "inner", "full": "outer", "right": "right", "cross": "cross"}[how]
    if other:  # every pair the keys allow, then the comparisons; the rows without a match come back after
        merge_how = "inner" if keys else "cross"
    on = f", on={keys!r}" if keys and merge_how != "cross" else ""
    lines.append(f"both = l.merge(r[{list(dict.fromkeys(taken))!r}], how={q(merge_how)}{on}, sort=False)")
    if other:
        tests = " & ".join(f"({col(x['name'], 'both')} {op} {col(renamed[y['name']], 'both')}).fillna(False)" for x, y, op in other)
        lines.append(f"both = both[{tests}]")
        if how in ("left", "full"):
            lines.append("both = pd.concat([both, l[~l[\"__lrid\"].isin(both[\"__lrid\"])]])  # a row with no match keeps its place, blank")
        if how in ("right", "full"):
            lines.append(f"both = pd.concat([both, r[~r[\"__rrid\"].isin(both[\"__rrid\"])][{list(dict.fromkeys(taken))!r}]])  # so does a row of the second table")
    if one != "all" and not (how in ("left", "inner") and keys and not other and not nearest):
        down = "False" if one == "last" else "True"
        lines += [
            f"both = both.sort_values([\"__lord\", \"__rord\"], ascending=[True, {down}], na_position=\"last\", kind=\"stable\")",
            "both = both[~both[\"__lrid\"].duplicated() | both[\"__lrid\"].isna()]  # one match per row of the first table",
        ]
    first, second = ("__rord", "__lord") if how == "right" else ("__lord", "__rord")
    lines += [
        f"both = both.sort_values([{q(first)}, {q(second)}], na_position=\"last\", kind=\"stable\")",
        f"out = both[{names!r}].assign(**{{{', '.join(f'{q(name)}: both[{q(renamed[column['name']])}]' for column, name in added)}}})" if added else f"out = both[{names!r}].copy()",
        'out.index = both["__lrid"].fillna("") + "-" + both["__rrid"].fillna("")',
    ]
    code.add(*lines)
    return "out"


# ---- group by and pivot


def _dims(ctx: "_Ctx", code: Code, dims_list: list, frame: str = "df") -> list[tuple[str, str, str]]:
    """(name, key code, order code) of each dimension, through the formula translator; a plain
    column as itself (text with its blanks as no value). `code.dim_types` gets the DuckDB type of each."""
    from app import dims
    from app.sqlutil import unique_name

    source = ctx.inputs[0]
    found, names = [], []
    code.dim_types = []
    for dim in dims_list:
        value, _ = dims.dim_sql(dim, source.columns, source.name)
        order = dims.dim_order_sql(dim, source.columns, source.name)
        names.append(unique_name(dims.dim_name(dim), names))
        plain = find_column(source.columns, dim) if isinstance(dim, str) else find_column(source.columns, dim.get("col")) if not (dim.get("grain") or dim.get("bins")) else None
        if plain is not None and order == value:  # a column as it is (agent codetidy: no translated CASE for a plain key)
            key = rank = _present(plain, frame)
            code.dim_types.append(plain["type"])
        else:
            key = code.formula(value, source.columns, frame)
            rank = key if order == value else code.formula(order, source.columns, frame)
            code.dim_types.append(cf.result_type(value, source.columns))
        found.append((names[-1], key, rank))
    return found


def _values(ctx: "_Ctx", code: Code, part: dict, number: int, extra_mask: str | None = None) -> tuple[str, str, Any]:
    """(the name of the column the aggregation reads, the function, what an empty group gives) of
    an aggregation part; the column is added to `work`."""
    from app import measures
    from app.filters import compile_filter

    source = ctx.inputs[0]
    agg = part.get("agg")
    name = f"__v{number}"
    conditions = [compile_filter(part.get("where"), source.columns, source.name)] if part.get("where") and part.get("kind") != "share" else []
    mask = code.formula(" AND ".join(f"({c})" for c in conditions if c), source.columns, "df", mask=True) if any(conditions) else None
    if extra_mask:
        mask = f"({mask}) & ({extra_mask})" if mask else extra_mask
    if part.get("kind") == "share":  # the share of rows where the condition holds, 0 to 1
        test = code.formula(compile_filter(part.get("where"), source.columns, source.name), source.columns, "df", mask=True)
        code.add(f"work[{q(name)}] = {cf._wrap(test)}.astype(\"double[pyarrow]\")" + (f".where({extra_mask})" if extra_mask else ""))
        return name, '"mean"', None
    if agg == "count" and not part.get("col"):
        value = "pd.Series(1, index=df.index, dtype=\"int64[pyarrow]\")"
        code.add(f"work[{q(name)}] = {value}" + (f".where({mask})" if mask else ""))
        return name, '"count"', 0
    column = find_column(source.columns, part["col"])
    if column is None:
        raise UserError(f'The column "{part["col"]}" no longer exists.')
    value = _present(column)
    shown = f"{cf._wrap(value)}.where({mask})" if mask else value
    code.add(f"work[{q(name)}] = {shown}")
    other = None
    if agg in measures.OTHER_COLUMN:
        other = find_column(source.columns, part.get(measures.OTHER_COLUMN[agg]))
        if other is None:
            raise UserError("Pick the second column.")
        second = _present(other)
        code.add(f"work[{q(name + 'b')}] = {cf._wrap(second)}.where({mask})" if mask else f"work[{q(name + 'b')}] = {second}")
        return name, "", None  # worked out over the rows of a group: _pair_function
    if agg in ("sum",):
        return name, '"sum"', 0
    if agg in ("count",):
        return name, '"count"', 0
    if agg == "count_distinct":
        return name, '"nunique"', 0
    if agg in ("avg", "median", "min", "max"):
        return name, {"avg": '"mean"'}.get(agg, q(agg)), None
    if agg in ("p90", "pct"):
        share = 0.9 if agg == "p90" else measures.percent_of(part) / 100
        return name, f"lambda values: values.astype(\"float64\").quantile({share!r})", None
    if agg == "stddev":
        return name, '"std"', None
    if agg == "var":
        return name, '"var"', None
    if agg == "product":
        return name, "lambda values: values.prod() if values.notna().any() else None", None
    if agg in ("first", "last"):
        return name, q(agg), None  # the first (last) filled cell, in the order of the table
    if agg == "mode":
        return name, "lambda values: values.value_counts().sort_index(kind=\"stable\").idxmax() if values.notna().any() else None", None
    if agg in ("list", "list_distinct"):  # each value written as text, for its type (agent codetidy)
        separator = part.get("sep") or measures.SEP
        written = code.scalar_text(column["type"])
        listed = "values.dropna()" if agg == "list" else "sorted(values.dropna().unique())"
        joined = f"{q(separator)}.join({listed if column['type'] == 'VARCHAR' else f'map({written}, {listed})'})"
        return name, f"lambda values: {joined} if values.notna().any() else None" if agg == "list" else f"lambda values: {joined}", None
    raise NoPandas(f"The calculation {agg} in a group has no pandas form yet.")


def _group(ctx: "_Ctx", code: Code) -> str:
    from app import measures, ops_reshape, dims

    source, p = ctx.inputs[0], ctx.node["params"]
    taken = [dims.dim_name(dim) for dim in p["by"]] + [agg["name"] for agg in p["aggs"]]
    parts = [*p["aggs"], *ops_reshape.each_parts(source, p, taken)]
    gaps = p["by"] if p["by"] and p.get("gaps") else None  # with subtotals too: the totals of the empty groups (agent codetidy)
    return _summary(ctx, code, p["by"], [(part["name"], part, None) for part in parts], bool(p["by"] and p.get("subtotals")), gaps)


def _summary(ctx: "_Ctx", code: Code, by: list, parts: list[tuple[str, dict, str | None]], subtotals: bool = False, gaps: list | None = None) -> str:
    """One row per group of the dimensions: named aggregations, then the identity and order. With
    `subtotals` a total row after each level and a grand total (GROUP BY ROLLUP), every dimension as text."""
    from app import measures

    keyed = _dims(ctx, code, by)
    code.add("work = pd.DataFrame(index=df.index)")
    for number, (name, key, rank) in enumerate(keyed):
        code.add(f"work[{q(name)}] = {key}")
        if rank != key or subtotals:
            code.add(f"work[\"__order{number}\"] = {rank if rank != key else col(name, 'work')}")
    if subtotals or gaps:
        keyed = [(name, key, f"__order{number}") for number, (name, key, _) in enumerate(keyed)]
        for number, (name, key, rank) in enumerate(keyed):
            if f'work["__order{number}"]' not in "\n".join(code.lines):
                code.add(f"work[\"__order{number}\"] = work[{q(name)}]")
    aggregations = []
    for number, (name, part, mask) in enumerate(parts):
        column, function, empty = _values(ctx, code, part, number, mask)
        if part.get("agg") in measures.OTHER_COLUMN:
            aggregations.append((name, _pair_function(part["agg"], column), empty))
            continue
        aggregations.append((name, f"({q(column)}, {function})", empty))
    groups = [name for name, _, _ in keyed] + [f"__order{number}" for number, (_, key, rank) in enumerate(keyed) if rank != key]
    if subtotals:
        return _rolled(code, keyed, aggregations, gaps)
    if keyed:
        plain = [(name, value) for name, value, _ in aggregations if value.startswith("(")]
        special = [(name, value) for name, value, _ in aggregations if not value.startswith("(")]
        code.add(f"grouped = work.groupby({groups!r}, dropna=False, sort=False)")
        if plain:
            code.add(f"out = grouped.agg({', '.join(f'{_kw(name)}={value}' for name, value in plain)})" if all(_kw(name) == name for name, _ in plain)
                     else f"out = grouped.agg(**{{{', '.join(f'{q(name)}: {value}' for name, value in plain)}}})")
        else:
            code.add("out = grouped.size().to_frame(\"__rows\")[[]]")
        for name, value in special:
            code.add(f"out[{q(name)}] = grouped.apply({value}, include_groups=False)")
        code.add("out = out.reset_index()")
        if gaps:
            _gaps(code, keyed, gaps, [(name, empty) for name, _, empty in aggregations])
        order = [f"__order{number}" if rank != key else name for number, (name, key, rank) in enumerate(keyed)]
        code.add(f"out = out.sort_values({order!r}, na_position=\"last\", kind=\"stable\")")
        code.helper(KEY_IDS)
        code.add(f"out.index = key_ids({', '.join(code.text_of(kind, col(name, 'out')) for (name, _, _), kind in zip(keyed, code.dim_types))})")
        names = [name for name, _, _ in keyed] + [name for name, _, _ in aggregations]
        code.add(f"out = out[{names!r}]")
    else:
        cells = []
        for name, value, empty in aggregations:
            if value.startswith("("):
                column, function = value[1:-1].split(", ", 1)
                cells.append(f"{q(name)}: [work[{column}].agg({function})]")
            else:
                cells.append(f"{q(name)}: [({value})(work)]")
        code.add(f"out = pd.DataFrame({{{', '.join(cells)}}}, index=[\"{_md5_empty()}\"])")
    return "out"


def _rolled(code: Code, keyed: list[tuple[str, str, str]], aggregations: list[tuple[str, str, Any]], gaps: list | None = None) -> str:
    """Group by with subtotals: the groups, then a total row after each level, then the grand total.
    With `gaps` (empty groups) every combination the dimensions can take, and the totals of each level
    over them, as the engine's ROLLUP over the grid (agent codetidy)."""
    names = [name for name, _, _ in keyed]
    plain = [(name, value) for name, value, _ in aggregations if value.startswith("(")]
    special = [(name, value) for name, value, _ in aggregations if not value.startswith("(")]
    levels = [[part for number in range(depth) for part in (names[number], f"__order{number}")] for depth in range(len(names) + 1)]
    code.helper(KEY_IDS)
    if gaps:
        _grid(code, keyed, gaps)
    code.add(
        "work[\"__all\"] = 0",
        "",
        "def summarize(keys):",
        '    grouped = work.groupby(["__all", *keys], dropna=False, sort=False)',
        f"    found = grouped.agg(**{{{', '.join(f'{q(name)}: {value}' for name, value in plain)}}})" if plain else "    found = grouped.size().to_frame(\"__rows\")[[]]",
        *(f"    found[{q(name)}] = grouped.apply({value}, include_groups=False)" for name, value in special),
    )
    if gaps:
        code.add(
            '    every = grid.assign(__all=0)[["__all", *keys]].drop_duplicates()  # the groups with no rows too',
            '    return every.merge(found.reset_index(), on=["__all", *keys], how="left").drop(columns="__all")',
        )
    else:
        code.add('    return found.reset_index().drop(columns="__all")')
    code.add(
        "",
        "parts = []",
        f"for depth, keys in reversed(list(enumerate({levels!r}))):  # the groups, then a total after each level",
        "    found = summarize(keys)",
        f"    for number in range({len(names)}):",
        '        found[f"__g{number}"] = int(number >= depth)',
        "    parts.append(found)",
        "out = pd.concat(parts, ignore_index=True)",
    )
    for name, kind in zip(names, code.dim_types):
        text = code.text_of(kind, col(name, "out"))
        if text != col(name, "out"):
            code.add(f"out[{q(name)}] = {text}  # every key as text: a total row says Total")
    for name, _, empty in aggregations:
        if gaps and empty == 0:
            code.add(f"out[{q(name)}] = out[{q(name)}].fillna(0)")
    code.add(
        f"out = out.sort_values({[part for number in range(len(names)) for part in (f'__g{number}', f'__order{number}')]!r}, na_position=\"last\", kind=\"stable\")",
        f"depth = sum(out[f\"__g{{number}}\"] for number in range({len(names)}))",
        f"keys = [out[name] for name in {names!r}]",
        f"out.index = np.where(out[\"__g{len(names) - 1}\"] == 1, [\"total:\" + found for found in key_ids(*keys, tail=depth.astype(str))], key_ids(*keys))",
        f"for number, name in enumerate({names!r}):  # the first level that is rolled up says Total",
        '    first = (out[f"__g{number}"] == 1) & ((out[f"__g{number - 1}"] == 0) if number else True)',
        '    out[name] = out[name].mask(first, "Total")',
        f"out = out[{names + [name for name, _, _ in aggregations]!r}]",
    )
    return "out"


def _gaps(code: Code, keyed: list[tuple[str, str, str]], dims_list: list, zeros: list[tuple[str, Any]]) -> None:
    """The groups with the groups that have no rows (`_grid`): 0 for a count or a total."""
    _grid(code, keyed, dims_list)
    keys = [part for number, (name, _, _) in enumerate(keyed) for part in (name, f"__order{number}")]
    code.add(f"out = grid.merge(out, on={keys!r}, how=\"left\")  # a group with no rows is a row too")
    for name, empty in zeros:
        if empty == 0:
            code.add(f"out[{q(name)}] = out[{q(name)}].fillna(0)")


def _grid(code: Code, keyed: list[tuple[str, str, str]], dims_list: list) -> None:
    """`grid`: every combination of the values each dimension can take - the ones it holds, and for a
    date grain every period between the first and the last, for an hour 0 to 23, for a day of the week
    all seven, for ranges every range."""
    from app import dims

    code.add("grid = None")
    for number, ((name, _, _), dim) in enumerate(zip(keyed, dims_list)):
        dim = {"col": dim} if isinstance(dim, str) else dim
        grain, edges = dim.get("grain"), dim.get("bins")
        pair = [name, f"__order{number}"]
        code.add(f"held = work[{pair!r}].drop_duplicates()")
        if grain in dims.STEPS:
            every = {"day": "D", "week": "7D", "month": "MS", "quarter": "QS", "year": "YS", "datehour": "h", "minute": "min", "second": "s"}[grain]
            kind = "timestamp[us][pyarrow]" if grain in dims.MOMENTS else "date32[pyarrow]"
            code.add(
                f"ends = held[{q(name)}].dropna()",
                f"every = pd.Series(pd.date_range(pd.Timestamp(ends.min()), pd.Timestamp(ends.max()), freq={q(every)}) if len(ends) else [], dtype=\"timestamp[us][pyarrow]\").astype({q(kind)})",
                f"held = pd.concat([held, pd.DataFrame({{{q(name)}: every, \"__order{number}\": every}})]).drop_duplicates()",
            )
        elif grain == "hour":
            code.add(f"held = pd.concat([held, pd.DataFrame({{{q(name)}: range(24), \"__order{number}\": range(24)}}).astype(held.dtypes.to_dict())]).drop_duplicates()")
        elif grain == "dow":
            code.add(f"held = pd.concat([held, pd.DataFrame({{{q(name)}: {list(dims.DOW)!r}, \"__order{number}\": {list(dims.DOW)!r}}}).astype(held.dtypes.to_dict())]).drop_duplicates()")
        elif edges:
            labels = dims.bin_labels(edges)
            code.add(f"held = pd.concat([held, pd.DataFrame({{{q(name)}: {labels!r}, \"__order{number}\": {list(range(len(labels)))!r}}}).astype(held.dtypes.to_dict())]).drop_duplicates()")
        code.add("grid = held if grid is None else grid.merge(held, how=\"cross\")")


def _kw(name: str) -> str:
    return name if name.isidentifier() and not name.startswith("__") else ""


def _md5_empty() -> str:
    import hashlib

    return hashlib.md5(b"").hexdigest()


def _pair_function(agg: str, column: str) -> str:
    second = column + "b"
    if agg == "wavg":
        return f"lambda rows: (rows[{q(column)}].astype(\"float64\") * rows[{q(second)}].astype(\"float64\")).where(rows[{q(column)}].notna() & rows[{q(second)}].notna()).sum() / (rows[{q(second)}].astype(\"float64\").where(rows[{q(column)}].notna() & rows[{q(second)}].notna()).sum() or float(\"nan\"))"
    if agg in ("at_max", "at_min"):
        pick = "idxmax" if agg == "at_max" else "idxmin"
        return f"lambda rows: rows.loc[rows[{q(second)}].dropna().{pick}(), {q(column)}] if rows[{q(second)}].notna().any() else None"
    if agg == "corr":
        return f"lambda rows: rows[{q(column)}].astype(\"float64\").corr(rows[{q(second)}].astype(\"float64\"))"
    return f"lambda rows: (lambda both: both.cov().iloc[0, 1] / both.iloc[:, 1].var() if len(both) > 1 and both.iloc[:, 1].var() else None)(rows[[{q(column)}, {q(second)}]].astype(\"float64\").dropna())"


def _pivot(ctx: "_Ctx", code: Code) -> str:
    from app import dims, measures, nodes

    source, p = ctx.inputs[0], ctx.node["params"]
    show, total_row, total_col = p.get("show", "value"), bool(p.get("total_row")), bool(p.get("total_col"))
    layout = nodes.pivot_layout(ctx.node, nodes.NodeCtx(ctx.case, ctx.cur, ctx.inputs))
    across, _ = dims.dim_sql(p["columns"], source.columns, source.name)
    across_code = code.formula(across, source.columns, "df")
    code.add(f"across = {across_code}")
    parts = [(measures.part_name(p["value"], measures.naming_of(p)), p["value"]), *((part["name"], part) for part in p.get("more") or [])]
    cells, totals, shown_cells = [], [], []
    for m, (number, part) in enumerate(parts):
        mine = []
        for cell in layout.cells:
            if cell["value"] != number:
                continue
            if cell.get("total"):
                continue
            value = cell["across"]
            test = "across.isna()" if value is None else f"(across == {cf.literal(value)}).fillna(False)"
            mine.append((cell["name"], part, test))
        total_name = next((cell["name"] for cell in layout.cells if cell.get("total") and cell["value"] == number), f"__t{m}")
        shown = " | ".join(f"({test})" for _, _, test in mine) if p.get("only") and mine else None
        cells += mine
        totals.append((total_name, part, shown))
        shown_cells.append(([name for name, _, _ in mine], total_name))
    if show == "value" and not total_row and not total_col:
        return _summary(ctx, code, p["rows"], cells)
    every = cells + totals
    _summary(ctx, code, p["rows"], every)
    row_types = list(getattr(code, "dim_types", []))
    if p["rows"]:
        code.add("groups = out")
        _summary(ctx, code, [], every)
        code.add("grand = out.iloc[0]  # the total of every row", "out = groups")
        named = [column["name"] for column in ctx.out[: len(p["rows"])]]
        if total_row:
            first = named[0]
            text = code.text_of(row_types[0], col(first, "out"))
            if text != col(first, "out"):
                code.add(f"out[{q(first)}] = {text}  # the first row column says Total in the total row")
            code.add(
                f"total = pd.DataFrame([grand]).drop(columns={named!r}, errors=\"ignore\")",
                f"total[{q(first)}] = \"Total\"",
                "total.index = [\"total\"]",
                f"out = pd.concat([out, total])[out.columns]",
            )
    else:
        code.add("grand = out.iloc[0]")
    if show != "value":
        for cell_names, total_name in shown_cells:
            for name in cell_names:
                of = {"row": f"out[{q(total_name)}]", "col": f"grand[{q(name)}]", "all": f"grand[{q(total_name)}]"}[show]
                code.add(f"out[{q(name)}] = 100 * out[{q(name)}].astype(\"float64\") / {of}.astype(\"float64\") if {of} != 0 else np.nan" if show != "row"
                         else f"out[{q(name)}] = 100 * out[{q(name)}].astype(\"float64\") / {of}.astype(\"float64\").replace(0, np.nan)")
            if total_col:
                of = {"row": f"out[{q(total_name)}]", "col": f"grand[{q(total_name)}]", "all": f"grand[{q(total_name)}]"}[show]
                code.add(f"out[{q(total_name)}] = 100 * out[{q(total_name)}].astype(\"float64\") / {of}.astype(\"float64\") if {of} != 0 else np.nan" if show != "row"
                         else f"out[{q(total_name)}] = 100 * out[{q(total_name)}].astype(\"float64\") / out[{q(total_name)}].astype(\"float64\").replace(0, np.nan)")
    if not total_col:
        code.add(f"out = out.drop(columns={[total for _, total in shown_cells]!r})")
    elif len(parts) > 1:
        code.add(f"out = out[{[column['name'] for column in ctx.out]!r}]  # each number's total after its columns")
    return "out"


# ---------------------------------------------------------------- dispatch


class _Ctx:
    def __init__(self, case: Any, cur: duckdb.DuckDBPyConnection, node: dict, inputs: list, base: str):
        self.case, self.cur, self.node, self.inputs, self.base = case, cur, node, inputs, base
        described = cur.execute(f"DESCRIBE {base}").fetchall()
        self.out = [{"name": row[0], "type": row[1]} for row in described if row[0] not in (RID, ORD)]
        count = len(inputs)
        self.frames = [] if count == 0 else ["df"] if count == 1 else ["left", "right"] if count == 2 else [f"tables[{i}]" for i in range(count)]
        self.header = {0: "def node():", 1: "def node(df):", 2: "def node(left, right):"}.get(count, "def node(*tables):")


_KINDS: dict[str, Callable[[_Ctx, Code], str]] = {
    "branch": _branch, "blank": _blank, "sequence": _sequence, "append": _append, "unpivot": _unpivot, "explode": _explode,
    "transpose": _transpose, "count_values": _count_values, "describe": _describe, "relate": _relate, "lookup": _lookup,
    "join": _join, "group": _group, "pivot": _pivot,
}  # fmt: skip


def base_pandas(case: Any, cur: duckdb.DuckDBPyConnection, node: dict, inputs: list, base: str) -> tuple[str, str]:
    """(the pandas that makes a table before its steps, how): see the top of this file."""
    from app import codegen, nodes

    said = codegen._comment(nodes.describe(node, case.recipe, case.files))
    kind = node["kind"]
    ctx = _Ctx(case, cur, node, inputs, base)
    try:
        maker = _KINDS.get(kind)
        if maker is None:
            raise NoPandas(f"A {kind} table has no pandas form here.")
        code = Code(ctx.out)
        result = maker(ctx, code)
        if kind != "branch":
            code.out = ctx.out
            code.typed(result)
        code.add(f"return {result}")
        return code.text(ctx.header, said), "pandas"
    except NoPandas as exc:
        reason = exc.sentence()
        return f"{ctx.header}\n{_IN}{said}\n{_IN}raise NotImplementedError({q(reason)})\n", "none"
