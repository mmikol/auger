"""What every step is built from: the registry of steps, what a step sees, and the SELECT builders.

`app/steps.py` (clean-up steps and the recipe operations), `app/ops_window.py` and
`app/ops_values.py` all register their steps here, so none of them has to import another.

    StepCtx(src, columns, table="this table")     the relation a step reads and its visible columns
    @_op(name) / @_words(name)                    register a step's SQL and its sentence
    _select, _mapped, _with_new                   SELECTs that carry the hidden __rid and __ord along
    sort_keys(by, ctx) -> [ORDER BY key...]       for [{"col", "dir"}]: text like a spreadsheet, blanks last
    number_column(ctx, name), whole(p, key, what), amount(p, key, what), new_name(p, ctx, default),
    within(p), present(column)                    what the newer steps share: checked settings and words
    targets(p, ctx, pick=None) -> [column...]     the columns a step works on: `cols`, or the one `col` of an older recipe
    outputs(p, ctx, pairs, default) -> SELECT     where the values of those columns go: in place or next to each column
    by_kind(value, ctx) -> [name...] | None       {"families": [...]} in place of a list of names: every column of those kinds
    kinds_said(value) -> "all number columns"     the same in words
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

from app.errors import UserError
from app.sqlutil import ORD, RID, WS, blank_sql, check_new_name, find_column, listing, missing_column, norm, qi, unique_name


@dataclass
class StepCtx:
    """What a step sees: the relation it reads from and that relation's visible columns."""

    src: str
    columns: list[dict]
    table: str = "this table"  # the node's name, for messages
    kept: dict[str, str] | None = None  # only for `compare_step`: {column written anew: hidden column with its old cells}

    def col(self, name: Any) -> dict:
        column = find_column(self.columns, name)
        if column is None:
            raise missing_column(name, self.table) if isinstance(name, str) and name else UserError("Pick a column.")
        return column


_COMPILE: dict[str, Callable[[dict, StepCtx], str]] = {}
_DESCRIBE: dict[str, Callable[[dict], str]] = {}


def _op(name: str) -> Callable:
    def register(fn: Callable[[dict, StepCtx], str]) -> Callable[[dict, StepCtx], str]:
        _COMPILE[name] = fn
        return fn

    return register


def _words(name: str) -> Callable:
    def register(fn: Callable[[dict], str]) -> Callable[[dict], str]:
        _DESCRIBE[name] = fn
        return fn

    return register


# ---------------------------------------------------------------- building blocks


def _kept(ctx: StepCtx, items: list[tuple[str, str]], row: str = "") -> str:
    """What `compare_step` adds to a select list, and nothing for a plain compile: for every output
    column that takes the place of a column of that name (ignoring case) and is not simply a
    column passed on, moved or renamed, the cell as it was, in a hidden column __was<position>.
    `row` is the prefix ("s.") under which the SELECT knows the columns of the row it reads."""
    if ctx.kept is None:
        return ""
    passed_on = {qi(column["name"]) for column in ctx.columns}
    more = ""
    for position, (expr, name) in enumerate(items):
        old = find_column(ctx.columns, name)
        if old is not None and expr not in passed_on:
            ctx.kept[name] = f"__was{position}"
            more += f", {row}{qi(old['name'])} AS __was{position}"
    return more


def _select(ctx: StepCtx, items: list[tuple[str, str]], where: str | None = None) -> str:
    """SELECT for (expression, output name) pairs in output order; the hidden columns ride along."""
    columns = ", ".join(expr if expr == qi(name) else f"{expr} AS {qi(name)}" for expr, name in items)
    return f"SELECT {columns}, {RID}, {ORD}{_kept(ctx, items)} FROM {ctx.src}" + (f" WHERE {where}" if where else "")


def _mapped(ctx: StepCtx, exprs: dict[str, str], where: str | None = None) -> str:
    """Every column as it is, except the ones given a new expression (keyed by exact column name)."""
    return _select(ctx, [(exprs.get(c["name"], qi(c["name"])), c["name"]) for c in ctx.columns], where)


def _no_clash(names: list[str]) -> None:
    seen: set[str] = set()
    for name in names:
        if norm(name) in seen:
            raise UserError(f'There would be two columns called "{name}".', "Pick another name.")
        seen.add(norm(name))


def _with_new(ctx: StepCtx, new: list[tuple[str, str]], after: str | None = None) -> str:
    """Add (expression, name) columns. One whose name exists already (ignoring case) replaces that
    column where it stands; the others go after the column `after`, or to the end."""
    _no_clash([name for _, name in new])
    items = [(qi(c["name"]), c["name"]) for c in ctx.columns]
    fresh = []
    for expr, name in new:
        at = next((i for i, (_, old) in enumerate(items) if norm(old) == norm(name)), None)
        if at is None:
            fresh.append((expr, name))
        else:
            items[at] = (expr, name)
    spot = next((i + 1 for i, (_, name) in enumerate(items) if after and norm(name) == norm(after)), len(items))
    items[spot:spot] = fresh
    return _select(ctx, items)


def _strings(value: Any, what: str) -> list[str]:
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
        raise UserError(f"Pick at least one {what}.")
    return list(dict.fromkeys(value))


def _choice(p: dict, key: str, options: tuple[str, ...], default: str) -> str:
    value = p.get(key, default)
    if value not in options:
        listed = ", ".join(options) if len(options) <= 25 else ", ".join(options[:8]) + f" ... ({len(options)} in all)"
        raise UserError(f'"{value}" is not a choice for {key}. Use one of: {listed}.')
    return value


def sort_keys(by: Any, ctx: StepCtx) -> list[str]:
    """ORDER BY keys for a list of {"col", "dir"}: text like a spreadsheet, blanks last."""
    if not isinstance(by, list) or not by or not all(isinstance(item, dict) for item in by):
        raise UserError("Pick a column to sort by.")
    keys = []
    for item in by:
        column = ctx.col(item.get("col"))
        ref = qi(column["name"])
        if column["family"] == "text":  # like a spreadsheet: A before b, blanks last
            ref = f"lower(CASE WHEN trim({ref}, {WS}) = '' THEN NULL ELSE {ref} END)"
        keys.append(f"{ref} {'DESC' if _choice(item, 'dir', ('asc', 'desc'), 'asc') == 'desc' else 'ASC'} NULLS LAST")
    return keys


def number_column(ctx: StepCtx, name: Any) -> dict:
    """The named column, which must hold numbers."""
    column = ctx.col(name)
    if column["family"] not in ("int", "decimal"):
        raise UserError(f'"{column["name"]}" is not a number.', "Cast it to a number first.")
    return column


def amount(p: dict, key: str, what: str, default: Any = None, optional: bool = False) -> int | float | None:
    """A number typed into a form (also as text); None for an optional one left empty."""
    value = p.get(key, default)
    if isinstance(value, str) and value.strip():
        try:
            value = float(value.replace(",", ""))
        except ValueError:
            value = math.nan
    if value is None or value == "":
        if optional:
            return None
        raise UserError(f"Type {what}.")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise UserError(f"{what[0].upper()}{what[1:]} must be a number.")
    return int(value) if isinstance(value, float) and value.is_integer() else value


def whole(p: dict, key: str, what: str, default: Any = None, low: int = 1) -> int:
    value = amount(p, key, what, default)
    if not isinstance(value, int) or value < low:
        raise UserError(f"{what[0].upper()}{what[1:]} must be a whole number, {low} or more.")
    if value > 2**63 - 1:  # the database's largest whole number; above it a row count or offset cannot be read
        raise UserError(f"{what[0].upper()}{what[1:]} is too large.")
    return value


def new_name(p: dict, ctx: StepCtx, default: str) -> str:
    """The name of the column a step makes: the one typed (which replaces a column of that name),
    or `default`, numbered when the table has that name already."""
    if p.get("name"):
        return check_new_name(p["name"])
    return unique_name(default, [column["name"] for column in ctx.columns])


def present(column: dict) -> str:
    """SQL of a column's value, with blank text read as no value."""
    ref = qi(column["name"])
    return f"(CASE WHEN {blank_sql(ref, 'text')} THEN NULL ELSE {ref} END)" if column["family"] == "text" else ref


def within(p: dict) -> str:
    """The end of a sentence for a step that works group by group."""
    return f", partition by {listing(p['by'])}" if p.get("by") else ""


# ---------------------------------------------------------------- several columns at once

_KIND_WORDS = (({"int", "decimal"}, "number"), ({"text"}, "text"), ({"date", "datetime"}, "date"), ({"bool"}, "yes / no"))


def is_kinds(value: Any) -> bool:
    """True for {"families": [...]}: what a column picker sends for "all number columns"."""
    return isinstance(value, dict) and set(value) == {"families"} and isinstance(value["families"], list)


def kinds_said(value: dict) -> str:
    """"all number columns" for {"families": ["int", "decimal"]}."""
    wanted, words = set(value["families"]), []
    for kinds, word in _KIND_WORDS:
        if kinds & wanted:
            words.append(word)
    return f"all {' and '.join(words) or 'such'} columns"


def by_kind(value: Any, ctx: StepCtx) -> list[str] | None:
    """The names of every column of the kinds in {"families": [...]}, in table order; None for
    anything else (a list of names is left to the step). No such column is refused."""
    if not is_kinds(value):
        return None
    wanted = value["families"]
    if not wanted or not all(isinstance(kind, str) for kind in wanted):
        raise UserError("Pick a kind of column.")
    found = [column["name"] for column in ctx.columns if column["family"] in wanted]
    if not found:
        raise UserError(f"{ctx.table} has no {kinds_said(value)[4:]}.")
    return found


def targets(p: dict, ctx: StepCtx, pick: Callable[[StepCtx, Any], dict] | None = None) -> list[dict]:
    """The columns a step works on: its `cols`, or the single `col` of a recipe saved before the
    step took several. `pick(ctx, name)` checks one column (number_column ...)."""
    pick = pick or (lambda ctx, name: ctx.col(name))
    if p.get("cols") is not None:
        return [pick(ctx, name) for name in _strings(p["cols"], "column")]
    return [pick(ctx, p.get("col"))]


def _placed(ctx: StepCtx, new: list[tuple[str, str, str | None]]) -> str:
    """Add (expression, name, after) columns: one whose name is there already replaces that column
    where it stands, the others go right after the column `after` (or to the end)."""
    _no_clash([name for _, name, _ in new])
    items = [(qi(c["name"]), c["name"]) for c in ctx.columns]
    for expr, name, after in new:
        at = next((i for i, (_, old) in enumerate(items) if norm(old) == norm(name)), None)
        if at is not None:
            items[at] = (expr, name)
            continue
        spot = next((i + 1 for i, (_, old) in enumerate(items) if after and norm(old) == norm(after)), len(items))
        items.insert(spot, (expr, name))
    return _select(ctx, items)


def outputs(p: dict, ctx: StepCtx, pairs: list[tuple[dict, str]], default: str | None) -> str:
    """The SELECT for a step that works out one value per picked column: `pairs` are (column, SQL
    of its value). `default` is the ending of a made-up name (`<col>_<default>`), or None for a
    step that changes the column itself when no name is typed. One column: a typed `name` is the
    new column's name. Several: a typed `name` is the ending of each new name (`<col>_<name>`)."""
    typed, taken, new = p.get("name"), [column["name"] for column in ctx.columns], []
    for column, value in pairs:
        if typed:
            name = check_new_name(typed if len(pairs) == 1 else f"{column['name']}_{typed}")
        elif default is None:
            name = column["name"]
        else:
            name = unique_name(f"{column['name']}_{default}", taken)
        taken.append(name)
        new.append((value, name, column["name"]))
    return _placed(ctx, new)


def columns_said(p: dict) -> str:
    """The columns of a step in a sentence, whether it holds `cols` or the older `col`."""
    return listing(p["cols"]) if p.get("cols") else str(p["col"])
