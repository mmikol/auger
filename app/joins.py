"""Joins: which columns two tables can be joined on, and what a join would do before it is built
(SPEC 7, 13 and 14).

Keys are always compared as text and a blank key never matches. Every count and total is exact
(all rows are read); only two searches are capped, by the constants below: the look for a similar
key behind an unmatched one, and the value overlap behind a suggestion. Table arguments are SQL
references of materialized tables as the engine names them (`x.m_<hash>`) and are pasted as they
are; column names are always quoted here. Nothing is built or saved (the preview works in
temporary tables of its cursor and drops them).

Public API
----------

key_sql(col_sql: str, match: str) -> str
    SQL for the text a join compares, given the SQL of one key column; NULL for a blank key.
    match is "exact" or "loose" (see its docstring for exactly what each compares). The join
    table is built with it too, so a preview and the join it describes cannot disagree.

suggest(cur, left_table, left_cols, right_table, right_cols, limit=6) -> list[dict]
    Key pairs for two tables, best first: same-name pairs, then by score. *_cols are the visible
    columns as [{"name", "type"}]. Each item is
        {"left": column, "right": column, "score": 0-1, "why": sentence, ...}        one pair, or
        {"pairs": [[left, right], [left, right]], "score": 0-1, "why": sentence, ...}  a two-column key
    and also carries "overlap" (0-1: share of the smaller side's different values found on the
    other side), "same_name" (bool) and "unique" ("left" | "right" | "both" | None: the side on
    which the key identifies rows). score = 0.5 * name similarity + 0.5 * overlap; nothing below 0.3.

on_sql(pairs, match, left="l", right="r") -> str;  added_names(...) -> [(column, name)];  pair_op(pair);  check_ops(pairs)
    The ON clause of a join for (left column, right column, op) triples and the names its added
    columns get: the join table (app/ops_combine.py) and the preview both go through them.
    HOWS, PAIR_OPS, ONES, CROSS_MAX, LEFT_ALONE: the ways to join, to compare a pair and to keep matches.

preview(cur, left, right, on, how="left", match="exact", take=None, one="all", prefix=None) -> dict
    left / right = {"name": shown name, "table": materialized table, "columns": [{"name", "type"}]},
    on = [{"left": column, "right": column, "op"?}], how = one of HOWS,
    match = "exact" | "loose", take = right columns to bring in (None = all), one = one of ONES,
    prefix = text before the names of the added columns. Raises UserError for
    a request that cannot be previewed (unknown column, how or match; no pair). A join that is not a
    plain match of keys ("cross", a pair whose op is not "=") only has its rows counted: the same
    shape with "plain": True and the lists about keys, "totals" and "fix" empty. Returns
        {"left": Side, "right": Side,
         "relationship": "one-to-one" | "many-to-one" | "one-to-many" | "many-to-many",
         "how", "match",
         "one",
         "result_rows": rows the join would have, "result_rows_by_how": {every one of HOWS: rows},
         "result_columns": [{"name", "type", "family", "side": "left" | "right", "source": name in its table}],
         "match_gain": more left rows that would match under "loose" (0 when match is "loose"),
         "ignore_case_gain": the same number under its first name,
         "totals": [{"column", "side", "before", "after"}]   number columns whose total would move by more than 0.5%,
         "fix": None | Fix                                   when the right table would multiply rows,
         "warnings": [{"level": "warn" | "info", "message": sentence}]   most important first}
    Side = {"name", "key": [columns], "rows", "key_blank", "key_distinct", "key_unique": bool,
            "matched_rows", "unmatched_rows" (blank keys included), "unmatched_keys",
            "unmatched": [Unmatched]   up to 20, most rows first,
            "near_misses": [Unmatched] up to 20 further unmatched keys that have a close key,
            "repeated_keys", "max_rows_per_key",
            "repeats": [{"key": [...], "rows", "matched": bool, "show": Filter}]   up to 5,
            "blank_show": Filter | None   the rows with a blank key}
    Unmatched = {"key": [text per key column], "rows", "show": Filter, "closest": [text...] | None}
        and, with a closest key: "closest_rows", "closeness": "loose" | "zeros" | "spelling",
        "offer": 'Treat "Springfield IL" and "Springfield, IL" as the same',
        "fixes": [{"side": "left" | "right", "label", "steps": [{"op": "map_values", "params": {"col", "map"}}]}]
        (one fix per side that can be rewritten: the side's differing key column must be text).
    Fix = {"label": "Add up stores per Store Name",
           "group": {"by": [{"col"}], "aggs": [{"name", "agg": "sum" | "min" | "count", "col"?}]}  (a group table),
           "added": [columns summed], "kept": [columns the same within every key], "dropped": [the rest],
           "says": sentences about the three,
           "instead": {"label", "step": {"op": "dedupe", "params": {"keys", "keep": "first"}}}}
    Filter is the filter model of SPEC 2.1; steps are recipe steps of SPEC 3.5.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Callable

import duckdb

from app.config import limits
from app.errors import UserError
from app.sqlutil import (
    FAMILY_LABEL,
    MAX_SAFE_INT,
    WS,
    family,
    find_column,
    listing,
    lit,
    missing_column,
    norm,
    qi,
    unique_name,
)

HOWS = ("left", "inner", "full", "left_only", "right", "left_match", "cross")
MATCHES = ("exact", "loose")
PAIR_OPS = ("=", "<", "<=", ">", ">=", "nearest_before")  # how the left column of a pair stands to the right one
ONES = ("all", "first", "last")  # the matches a left row keeps: every one, or one, by the order of the right table
CROSS_MAX = limits.CROSS_JOIN_ROWS  # most rows "every combination" may make (AUGER_CROSS_JOIN_ROWS)
LEFT_ALONE = ("left_only", "left_match")  # joins that give rows of the left table and nothing of the right

LISTED = 20  # unmatched keys listed per side
NEAR_KEYS = 200  # unmatched keys per side that are looked up for a similar key on the other side
NEAR_CANDIDATES = 5000  # keys of the other side each of them is compared with, letter by letter
NEAR_SCORE = 0.92  # jaro_winkler_similarity from which two spellings count as similar
NEAR_LENGTH = 80  # longer keys are not compared letter by letter (the cost grows with the square of the length)
REPEATS_LISTED = 5  # repeated keys listed per side
SPELLINGS_READ = 2000  # spellings read back for the listed keys under loose matching
TOTAL_SLACK = 0.005  # a total may move by this share before the totals guard reports it
OVERLAP_VALUES = 5000  # different values per column used to measure how far two columns overlap
UNIQUE_SHARE = 0.9  # a key identifies rows when this share of its rows have a value of their own
MIN_SCORE = 0.3  # suggestions below this are not worth showing
HALVES_TRIED = 4  # repeating pairs (per kind) tried as halves of a two-column key

# Spaces and punctuation: ASCII ones, the no-break space, the soft hyphen, the typographic spaces, dashes
# and quotes (U+2000-206F), the wide space and the byte order mark. Spelled out, because RE2 needs about
# a millisecond to build a class such as \p{L} every time a query uses one, and a suggestion uses dozens.
_PUNCTUATION = r"[\x00-\x2f\x3a-\x40\x5b-\x60\x7b-\x7f\x{a0}\x{ad}\x{2000}-\x{206f}\x{3000}\x{feff}]"
# All of it goes, but a decimal point inside a number stays, and so does the minus sign of a value that
# is a number as a whole (-5 is not 5, while A-5 is A5).
_SQUASH = rf"^[\s\x{{a0}}]*(-\d+(?:\.\d+)?)[\s\x{{a0}}]*$|(\d+(?:\.\d+)+)|{_PUNCTUATION}+"
_WHOLE = r"^(-?\d+)\.0+$"  # 123.0 is the whole number 123
_SCRATCH = {name: f'temp.main."__joins_{name}"' for name in ("l", "r", "j")}
_NOT_SAID = object()  # a key value that a plain filter condition cannot state exactly
_RELATIONSHIP = {
    (True, True): "one-to-one",
    (False, True): "many-to-one",
    (True, False): "one-to-many",
    (False, False): "many-to-many",
}


# ---------------------------------------------------------------- the text of a key


def key_sql(col_sql: str, match: str) -> str:
    """SQL for the text a join compares, given the SQL of one key column. NULL for a blank key.

    Keys are always compared as text (CAST(... AS VARCHAR)), whatever the column types: the whole
    number 123 is "123", the decimal 123.0 is "123.0", a date is "2026-03-09", yes/no is "true" /
    "false". A blank key (NULL, or text that is empty or only white space) becomes NULL, so it
    never equals anything, not even another blank.

    "exact"  the text as it is, character for character: "Springfield IL" is not "Springfield, IL",
             "springfield il" or "Springfield IL " (trailing space), "00123" is not "123", and the
             whole number 5 ("5") is not the decimal 5.0 ("5.0").
    "loose"  the text in lower case with every space and punctuation character removed, so
             "Springfield, IL" = "springfield il" = " SPRINGFIELD  IL " = "Springfield-IL" =
             "SpringfieldIL". Removed are the ASCII punctuation, symbol and control characters, the no-break space, the soft hyphen,
             U+2000 to U+206F (typographic spaces, dashes and quotes), the wide space and the byte
             order mark; letters of any alphabet and digits stay, accents included. Two things are
             kept: a decimal point between digits ("1.5" is not "15") and the minus sign of a value
             that is a number as a whole ("-5" is not "5", but "A-5" = "A5"). A whole number loses a
             trailing ".0" ("123.0" = "123.00" = "123"). Leading zeros stay ("00123" is not "123").
             Text made of punctuation only keeps its trimmed self.

    Two keys that are equal under "exact" are equal under "loose". The join table and its preview
    both go through here, so they cannot disagree.
    """
    text = f"CAST({col_sql} AS VARCHAR)"
    trimmed = f"trim({text}, {WS})"
    if match == "exact":
        return f"(CASE WHEN {trimmed} = '' THEN NULL ELSE {text} END)"
    if match == "loose":
        squashed = f"regexp_replace(regexp_replace(lower({text}), '{_SQUASH}', '\\1\\2', 'g'), '{_WHOLE}', '\\1')"
        return f"(CASE WHEN {trimmed} = '' THEN NULL ELSE coalesce(nullif({squashed}, ''), {trimmed}) END)"
    raise UserError(f'"{match}" is not a way to match keys. Use "exact" or "loose".')


# ---------------------------------------------------------------- the condition of a join

_COMPARED = {"int": "number", "decimal": "number", "date": "date", "datetime": "date", "text": "text", "bool": "yes/no"}


def pair_op(pair: Any) -> str:
    """The "op" of a key pair; a pair saved before pairs had one is "="."""
    return (pair.get("op") if isinstance(pair, dict) else None) or "="


def check_ops(pairs: list[dict]) -> None:
    """UserError when the operators of the pairs cannot go together: an unknown one, more than one
    "nearest_before", or "nearest_before" next to another comparison of sizes."""
    ops = [pair_op(pair) for pair in pairs]
    for op in ops:
        if op not in PAIR_OPS:
            raise UserError(f'"{op}" is not a way to compare two columns. Use one of: {", ".join(PAIR_OPS)}.')
    if "nearest_before" in ops and any(op not in ("=", "nearest_before") for op in ops) or ops.count("nearest_before") > 1:
        raise UserError('"Closest earlier" takes one pair of columns; the other pairs must be "is".')


def on_sql(pairs: list[tuple[dict, dict, str]], match: str, left: str = "l", right: str = "r") -> str:
    """The ON clause for (left column, right column, op) triples; "TRUE" for none.

    "=" compares the two keys as text through `key_sql`, so a blank key matches nothing. The other
    operators compare the values themselves (number with number, date with date, text with text;
    a blank on either side matches nothing): left < right, left <= right and so on.
    "nearest_before" is written as left >= right: an ASOF join then keeps the closest such row,
    a join that only asks whether there is a match needs no more than that.
    """
    tests = []
    for a, b, op in pairs:
        mine, theirs = f"{left}.{qi(a['name'])}", f"{right}.{qi(b['name'])}"
        if op == "=":
            tests.append(f"{key_sql(mine, match)} = {key_sql(theirs, match)}")
            continue
        kinds = [_COMPARED.get(c.get("family") or family(c["type"])) for c in (a, b)]
        if kinds[0] is None or kinds[0] != kinds[1]:
            raise UserError(
                f'"{a["name"]}" and "{b["name"]}" are different types.',
                "Cast one of them first.",
            )
        tests.append(f"{mine} {'>=' if op == 'nearest_before' else op} {theirs}")
    return " AND ".join(tests) or "TRUE"


def added_names(left_names: list[str], brought: list[dict], right_keys: set[str], right_name: str, how: str, prefix: str = "") -> list[tuple[dict, str]]:
    """The right columns a join adds, each with the name it gets: (column, name). A key column of
    the right table only comes along when rows of the right table can stand alone ("full",
    "right") or nothing is matched on ("cross"); `prefix` goes before every name; a name that is
    taken gets " (<right table>)". The join table and its preview both name their columns here."""
    if how in LEFT_ALONE:
        return []
    names, found = list(left_names), []
    for column in brought:
        if how not in ("full", "right") and norm(column["name"]) in right_keys:
            continue  # the key is already there from the left side
        name = f"{prefix}{column['name']}"
        if norm(name) in map(norm, names):
            name = unique_name(f"{name} ({right_name})", names)
        names.append(name)
        found.append((column, name))
    return found


# ---------------------------------------------------------------- words


def _rows(count: int, table: str, verb: tuple[str, str] | None = None) -> str:
    """"1 stores row", "2,192 orders rows"; with a (singular, plural) verb, the right one follows."""
    text = f"{count:,} {table} row{'' if count == 1 else 's'}"
    return text if verb is None else f"{text} {verb[0] if count == 1 else verb[1]}"


def _amount(value: float) -> str:
    """A number as it reads in a sentence: thousands separated, at most two decimals once it is large."""
    if isinstance(value, int) or float(value).is_integer():
        return f"{int(value):,}"
    return f"{value:,.{2 if abs(value) >= 1 else 4}f}".rstrip("0").rstrip(".")


def _share(part: float, whole: float) -> str:
    """part / whole as a percentage that never rounds a little to 0% or almost all to 100%."""
    if not whole or not part:
        return "0%"
    share = 100 * part / whole
    if share < 0.1:
        return "less than 0.1%"
    if share > 99.9 and part < whole:
        return "more than 99.9%"
    text = f"{share:.1f}" if share < 10 or 99 < share < 100 else f"{share:.0f}"
    return text.removesuffix(".0") + "%"


def _key_text(parts: list) -> str:
    return " + ".join(str(part) for part in parts)


def _quoted(parts: list) -> str:
    return f'"{_key_text(parts)}"'


# ---------------------------------------------------------------- preview: the two sides


@dataclass(frozen=True)
class _Side:
    tag: str  # "l" or "r": the prefix of this side's columns in the scratch tables
    word: str  # "left" or "right"
    name: str  # the table's name as the user sees it
    table: str  # SQL reference of the materialized table
    columns: list[dict]  # visible columns as {"name", "type", "family"}
    keys: list[dict]  # the key columns, one per pair
    brought: list[dict]  # the columns that reach the result: all of the left, the chosen ones of the right
    numbers: list[dict]  # whole-number and decimal columns among them that are not keys: the totals guard watches them

    @property
    def key_names(self) -> list[str]:
        return list(dict.fromkeys(key["name"] for key in self.keys))


def _columns(columns: list[dict]) -> list[dict]:
    return [{"name": c["name"], "type": c["type"], "family": c.get("family") or family(c["type"])} for c in columns]


def _side(spec: dict, tag: str, key_names: list[Any], take: Any = None) -> _Side:
    columns = _columns(spec["columns"])

    def named(name: Any) -> dict:
        column = find_column(columns, name)
        if column is None:
            raise missing_column(name, spec["name"])
        return column

    if take is not None and not (isinstance(take, list) and all(isinstance(name, str) for name in take)):
        raise UserError("The columns to bring in must be a list of names.")
    keys = [named(name) for name in key_names]
    brought = columns if take is None else list({column["name"]: column for column in map(named, take)}.values())
    taken = {norm(key["name"]) for key in keys}
    numbers = [c for c in brought if c["family"] in ("int", "decimal") and norm(c["name"]) not in taken]
    return _Side(tag, "left" if tag == "l" else "right", spec["name"], spec["table"], columns, keys, brought, numbers)


def _blank(tag: str, parts: int) -> str:
    """SQL that is true for a scratch row whose key on this side has a blank part (or is absent)."""
    return "(" + " OR ".join(f"{tag}m{i} IS NULL" for i in range(parts)) + ")"


# ---------------------------------------------------------------- preview: scratch tables


def _number_sql(column: dict) -> str:
    """A number column in the form its total is kept in: exact whole numbers, finite decimals.
    Whole numbers wider than 64 bits are added up as decimals: their exact total may not fit anywhere."""
    ref = qi(column["name"])
    if column["family"] == "int" and "HUGEINT" not in column["type"].upper():
        return f"TRY_CAST({ref} AS HUGEINT)"
    return f"(CASE WHEN isfinite(TRY_CAST({ref} AS DOUBLE)) THEN TRY_CAST({ref} AS DOUBLE) END)"


def _keys_sql(side: _Side, loose: bool) -> str:
    """One row per key of one side as it is written (t), with its rows (n) and the totals of its
    number columns (s); under loose matching also the form the key is matched in (m)."""
    parts, numbers = range(len(side.keys)), range(len(side.numbers))
    group = ", ".join(f"t{i}" for i in parts)
    inner = [f"{key_sql(qi(key['name']), 'exact')} AS t{i}" for i, key in enumerate(side.keys)]
    inner += [f"{_number_sql(column)} AS v{i}" for i, column in enumerate(side.numbers)]
    outer = [group, "count(*) AS n", *(f"sum(v{i}) AS s{i}" for i in numbers)]
    sql = f"SELECT {', '.join(outer)} FROM (SELECT {', '.join(inner)} FROM {side.table}) GROUP BY {group}"
    if loose:
        matched = ", ".join(f"{key_sql(f't{i}', 'loose')} AS m{i}" for i in parts)
        sql = f"SELECT *, {matched} FROM ({sql})"
    return sql


def _per_key(side: _Side, loose: bool) -> tuple[str, list[str]]:
    """(relation, its columns): one row per key in the form it is matched in. Under loose matching
    the spellings of a key are folded into one row that shows the commonest spelling (d)."""
    parts, sums = range(len(side.keys)), [f"s{i}" for i in range(len(side.numbers))]
    table = _SCRATCH[side.tag]
    if not loose:
        select = [*(f"t{i} AS m{i}" for i in parts), "n", *sums]
        return f"(SELECT {', '.join(select)} FROM {table})", [*(f"m{i}" for i in parts), "n", *sums]
    group = [f"m{i}" for i in parts]
    commonest = f"struct_pack(a := -n, {', '.join(f'b{i} := t{i}' for i in parts)})"
    shown = [f"arg_min(t{i}, {commonest}) AS d{i}" for i in parts]
    select = [*group, *shown, "sum(n) AS n", "count(*) AS v", *(f"sum({s}) AS {s}" for s in sums)]
    columns = [*group, *(f"d{i}" for i in parts), "n", "v", *sums]
    return f"(SELECT {', '.join(select)} FROM {table} GROUP BY {', '.join(group)})", columns


def _full_join_sql(left: _Side, right: _Side, loose: bool) -> str:
    """The FULL JOIN of the per-key rows: one row per key that either side has, with both sides'
    row counts and totals (NULL where a side does not have the key). Blank keys never pair up."""
    (l_sql, l_cols), (r_sql, r_cols) = _per_key(left, loose), _per_key(right, loose)
    select = [f"l.{c} AS l{c}" for c in l_cols] + [f"r.{c} AS r{c}" for c in r_cols]
    same = " AND ".join(f"l.m{i} = r.m{i}" for i in range(len(left.keys)))
    return f"SELECT {', '.join(select)} FROM {l_sql} l FULL JOIN {r_sql} r ON {same}"


def _build(cur: duckdb.DuckDBPyConnection, left: _Side, right: _Side, loose: bool) -> dict:
    """Fills the scratch tables (per-key rows of each side, then their FULL JOIN) and returns the counts."""
    for side in (left, right):
        cur.execute(f'CREATE OR REPLACE TEMP TABLE "__joins_{side.tag}" AS {_keys_sql(side, loose)}')
    cur.execute(f'CREATE OR REPLACE TEMP TABLE "__joins_j" AS {_full_join_sql(left, right, loose)}')
    return _counts(cur, left, right, loose)


def _drop_scratch(cur: duckdb.DuckDBPyConnection) -> None:
    for table in _SCRATCH.values():
        try:
            cur.execute(f"DROP TABLE IF EXISTS {table}")
        except duckdb.Error:
            return  # the cursor was closed under us; its scratch tables went with it


# ---------------------------------------------------------------- preview: counts and totals


def _counts(cur: duckdb.DuckDBPyConnection, left: _Side, right: _Side, loose: bool) -> dict:
    """Every number of the preview that is a plain count or total, from one pass over the key pairs."""
    parts = len(left.keys)
    cols = {"inner": "coalesce(sum(ln * rn), 0)"}
    for side, o in ((left, "r"), (right, "l")):
        s, blank = side.tag, _blank(side.tag, parts)
        cols |= {
            f"{s}_rows": f"coalesce(sum({s}n), 0)",
            f"{s}_blank": f"coalesce(sum({s}n) FILTER (WHERE {blank}), 0)",
            f"{s}_keys": f"count(*) FILTER (WHERE {s}n IS NOT NULL AND NOT {blank})",
            f"{s}_most": f"coalesce(max({s}n) FILTER (WHERE NOT {blank}), 0)",
            f"{s}_repeated": f"count(*) FILTER (WHERE {s}n > 1 AND NOT {blank})",
            f"{s}_matched": f"coalesce(sum({s}n) FILTER (WHERE {o}n IS NOT NULL), 0)",
            f"{s}_orphans": f"count(*) FILTER (WHERE {s}n IS NOT NULL AND {o}n IS NULL AND NOT {blank})",
            # rows that come out more than once; repeated keys that find a partner, and their biggest
            f"{s}_again": f"coalesce(sum({s}n) FILTER (WHERE {o}n > 1), 0)",
            f"{s}_multi": f"count(*) FILTER (WHERE {s}n > 1 AND {o}n IS NOT NULL)",
            f"{s}_multi_most": f"coalesce(max({s}n) FILTER (WHERE {s}n > 1 AND {o}n IS NOT NULL), 0)",
        }
        if loose:  # repeated keys that find a partner and are written in more than one way
            cols[f"{s}_multi_spelled"] = f"count(*) FILTER (WHERE {s}n > 1 AND {o}n IS NOT NULL AND {s}v > 1)"
        for i in range(len(side.numbers)):
            cols |= {
                f"{s}_all{i}": f"coalesce(sum({s}s{i}), 0)",
                f"{s}_in{i}": f"coalesce(sum({s}s{i} * {o}n), 0)",
                f"{s}_out{i}": f"coalesce(sum({s}s{i}) FILTER (WHERE {o}n IS NULL), 0)",
            }
    select = ", ".join(f"{expr} AS {name}" for name, expr in cols.items())
    return dict(zip(cols, cur.execute(f"SELECT {select} FROM {_SCRATCH['j']}").fetchone()))


def _number(value: Any) -> int | float:
    """A total in its JSON form: a whole number while JavaScript can hold it, else a decimal."""
    if isinstance(value, int) and abs(value) <= MAX_SAFE_INT:
        return value
    return round(float(value), 6)


def _totals(left: _Side, right: _Side, counts: dict, how: str) -> list[dict]:
    """The totals guard: number columns whose total after the join is not their total before it.
    Left columns first, then right ones; within a side the biggest change first."""
    found = []
    for side in (left,) if how in LEFT_ALONE else (left, right):
        for i, column in enumerate(side.numbers):
            before, paired, alone = (counts[f"{side.tag}_{part}{i}"] for part in ("all", "in", "out"))
            if side is left:
                after = {
                    "left": paired + alone, "full": paired + alone, "inner": paired, "right": paired,
                    "left_only": alone, "left_match": before - alone,
                }[how]  # fmt: skip
            else:
                after = paired + alone if how in ("full", "right") else paired
            moved = abs(after - before)
            if moved > max(TOTAL_SLACK * abs(before), 1e-9):
                rank = (side is right, -(moved / abs(before)) if before else float("-inf"))
                entry = {"column": column["name"], "side": side.word}
                found.append((rank, entry | {"before": _number(before), "after": _number(after)}))
    return [entry for _, entry in sorted(found, key=lambda item: item[0])]


def _result_columns(left: _Side, right: _Side, how: str, prefix: str = "", ops: list[str] | None = None) -> list[dict]:
    """The columns the join table will have, named as the join names them (`added_names`). `ops`
    are the operators of the pairs: only the right column of an "=" pair repeats what the left has."""
    result = [{**column, "side": "left", "source": column["name"]} for column in left.columns]
    ops = ["="] * len(right.keys) if ops is None else ops
    names, keys = [column["name"] for column in left.columns], {norm(key["name"]) for key, op in zip(right.keys, ops) if op == "="}
    for column, name in added_names(names, right.brought, keys, right.name, how, prefix):
        result.append({**column, "name": name, "side": "right", "source": column["name"]})
    return result


# ---------------------------------------------------------------- preview: unmatched and repeated keys


def _near_sql(side: _Side, other: _Side, loose: bool, with_gain: bool) -> str:
    """The biggest unmatched keys of one side, each with the closest key of the other side.

    A key of the other side is close when every part is the same once capitals, spaces, punctuation
    and leading zeros are ignored (looked up among all its keys), or is spelled alike
    (jaro_winkler_similarity >= NEAR_SCORE on the squashed text without accents, never when the
    digits differ or a part is longer than NEAR_LENGTH; compared with at most NEAR_CANDIDATES
    keys: unmatched ones first, then the most used).
    `with_gain` adds how many unmatched rows would match under loose matching.
    """
    s, o, parts = side.tag, other.tag, range(len(side.keys))
    scratch = _SCRATCH["j"]

    def carry(tag: str) -> str:  # a key as m (matched form), d (shown form), a (squashed form) and n (rows)
        squashed = [f"{tag}m{i}" if loose else key_sql(f"{tag}m{i}", "loose") for i in parts]
        cols = [f"{tag}m{i} AS m{i}" for i in parts] + [f"{tag}{'d' if loose else 'm'}{i} AS d{i}" for i in parts]
        return ", ".join(cols + [f"{expr} AS a{i}" for i, expr in enumerate(squashed)] + [f"{tag}n AS n"])

    def grade(i: int, spelled: bool) -> str:  # how alike part i of an unmatched key t and a candidate c are
        spelling = f"least(jaro_winkler_similarity(t.p{i}, c.p{i}), 0.98)"
        alike = f"WHEN t.g{i} = c.g{i} AND t.w{i} AND c.w{i} THEN {spelling} ELSE 0 END"
        zeros = f"WHEN t.z{i} = c.z{i} THEN 0.99 {alike}" if spelled else "ELSE 0.99 END"
        return f"CAST(CASE WHEN t.m{i} = c.m{i} THEN 1 WHEN t.a{i} = c.a{i} THEN 0.999 {zeros} AS DOUBLE) AS x{i}"

    order = ", ".join(f"d{i}" for i in parts)
    marks = [f"ltrim(a{i}, '0') AS z{i}" for i in parts]  # without leading zeros; the digits alone;
    marks += [f"regexp_replace(a{i}, '[^0-9]+', '', 'g') AS g{i}" for i in parts]  # without accents; short enough
    marks += [f"strip_accents(a{i}) AS p{i}" for i in parts] + [f"length(a{i}) <= {NEAR_LENGTH} AS w{i}" for i in parts]
    candidate = ["t.pos", *(f"c.d{i} AS c{i}" for i in parts), *(f"c.m{i} AS cm{i}" for i in parts), "c.n AS cn"]
    grades = [f"x{i}" for i in parts]
    weakest = grades[0] if len(grades) == 1 else f"least({', '.join(grades)})"
    gain = "0"
    if with_gain:
        same = " AND ".join(f"c.a{i} = u.a{i}" for i in parts)
        gain = f"(SELECT coalesce(sum(u.n), 0) FROM u WHERE EXISTS (SELECT 1 FROM c WHERE {same}))"
    out = [*(f"t.m{i}" for i in parts), *(f"t.d{i}" for i in parts), "t.n"]
    out += [*(f"b.c{i}" for i in parts), *(f"b.cm{i}" for i in parts), "b.cn", "b.score"]
    return f"""
        WITH u AS MATERIALIZED (
            SELECT {carry(s)} FROM {scratch}
            WHERE {s}n IS NOT NULL AND {o}n IS NULL AND NOT {_blank(s, len(parts))}),
        c AS MATERIALIZED (
            SELECT {carry(o)}, {s}n IS NULL AS spare FROM {scratch}
            WHERE {o}n IS NOT NULL AND NOT {_blank(o, len(parts))}),
        t AS MATERIALIZED (
            SELECT *, {', '.join(marks)}, row_number() OVER (ORDER BY n DESC, {order}) AS pos
            FROM (SELECT * FROM u ORDER BY n DESC, {order} LIMIT {NEAR_KEYS})),
        near AS MATERIALIZED (
            SELECT *, {', '.join(marks)}
            FROM (SELECT * FROM c ORDER BY spare DESC, n DESC, {order} LIMIT {NEAR_CANDIDATES})),
        found AS (
            SELECT {', '.join(candidate)}, {', '.join(grade(i, False) for i in parts)}
            FROM t JOIN c ON {' AND '.join(f"ltrim(c.a{i}, '0') = t.z{i}" for i in parts)}
            UNION ALL
            SELECT {', '.join(candidate)}, {', '.join(grade(i, True) for i in parts)} FROM t CROSS JOIN near c),
        best AS (
            SELECT *, {weakest} AS score FROM found WHERE {weakest} >= {NEAR_SCORE}
            QUALIFY row_number() OVER (
                PARTITION BY pos
                ORDER BY {' + '.join(grades)} DESC, cn DESC, {', '.join(f'c{i}' for i in parts)}) = 1)
        SELECT {gain} AS gain, {', '.join(out)} FROM t LEFT JOIN best b ON b.pos = t.pos ORDER BY t.pos"""


def _unmatched(
    cur: duckdb.DuckDBPyConnection, side: _Side, other: _Side, loose: bool, with_gain: bool
) -> tuple[list[dict], int]:
    """(the biggest unmatched keys of one side with their closest key, the gain of loose matching).

    A key is {"m": matched form, "key": shown form, "rows", "closest": the same three plus "how"},
    where "how" says why the closest key is close: "loose" (same letters and digits), "zeros"
    (same but for leading zeros) or "spelling".
    """
    rows, k = cur.execute(_near_sql(side, other, loose, with_gain)).fetchall(), len(side.keys)
    keys = []
    for _, *row in rows:
        key = {"m": tuple(row[:k]), "key": list(row[k : 2 * k]), "rows": row[2 * k], "closest": None}
        shown, matched, close_rows, score = row[2 * k + 1 : 3 * k + 1], row[3 * k + 1 : 4 * k + 1], *row[4 * k + 1 :]
        if close_rows is not None:
            how = "loose" if score >= 0.999 else "zeros" if score >= 0.99 else "spelling"
            key["closest"] = {"m": tuple(matched), "key": list(shown), "rows": close_rows, "how": how}
        keys.append(key)
    return keys, int(rows[0][0]) if rows else 0


def _repeats(cur: duckdb.DuckDBPyConnection, side: _Side, other: _Side, loose: bool) -> list[dict]:
    """The keys one side has on more than one row: those that find a partner first, then the biggest."""
    s, k = side.tag, len(side.keys)
    shown = [f"{s}{'d' if loose else 'm'}{i}" for i in range(k)]
    select = [*(f"{s}m{i}" for i in range(k)), *shown, f"{s}n", f"{other.tag}n IS NOT NULL"]
    rows = cur.execute(
        f"SELECT {', '.join(select)} FROM {_SCRATCH['j']} WHERE {s}n > 1 AND NOT {_blank(s, k)} "
        f"ORDER BY {other.tag}n IS NOT NULL DESC, {s}n DESC, {', '.join(shown)} LIMIT {REPEATS_LISTED}"
    ).fetchall()
    return [{"m": tuple(r[:k]), "key": list(r[k : 2 * k]), "rows": r[2 * k], "matched": r[2 * k + 1]} for r in rows]


def _spellings(cur: duckdb.DuckDBPyConnection, side: _Side, keys: set[tuple]) -> dict[tuple, list[list[str]]] | None:
    """Loose matching only: per listed key, every way each of its parts is written on this side,
    commonest first. None when there are too many to read back."""
    if not keys:
        return {}
    parts = range(len(side.keys))
    matched, written = ", ".join(f"m{i}" for i in parts), ", ".join(f"t{i}" for i in parts)
    wanted = ", ".join("(" + ", ".join(lit(part) for part in key) + ")" for key in sorted(keys))
    rows = cur.execute(
        f"SELECT {matched}, {written} FROM {_SCRATCH[side.tag]} WHERE ({matched}) IN ({wanted}) "
        f"ORDER BY n DESC, {written} LIMIT {SPELLINGS_READ + 1}"
    ).fetchall()
    if len(rows) > SPELLINGS_READ:
        return None
    ways: dict[tuple, list[list[str]]] = {}
    for row in rows:
        per_part = ways.setdefault(tuple(row[: len(parts)]), [[] for _ in parts])
        for seen, text in zip(per_part, row[len(parts) :]):
            if text not in seen:
                seen.append(text)
    return ways


# ---------------------------------------------------------------- preview: filters and fixes


def _filter_value(text: str, fam: str) -> Any:
    """A key's text as the value a filter on its column takes; _NOT_SAID when only SQL is exact."""
    if fam in ("text", "date"):
        return text
    if fam == "int":
        return int(text) if abs(int(text)) <= MAX_SAFE_INT else text
    if fam == "bool":
        return text == "true"
    return _NOT_SAID


def _key_filter(side: _Side, match: str, key: tuple, ways: list[list[str]] | None) -> dict:
    """The Filter (SPEC 2.1) that shows the rows of one key in its own table."""
    conditions = []
    for i, column in enumerate(side.keys):
        values = [_filter_value(text, column["family"]) for text in ways[i]] if ways else []
        if not values or any(value is _NOT_SAID for value in values):
            conditions.append({"sql": f"{key_sql(qi(column['name']), match)} = {lit(key[i])}"})
        elif len(values) == 1:
            conditions.append({"col": column["name"], "op": "=", "value": values[0]})
        else:
            conditions.append({"col": column["name"], "op": "in", "value": values})
    return conditions[0] if len(conditions) == 1 else {"all": conditions}


def _blank_filter(side: _Side) -> dict:
    conditions = [{"col": name, "op": "is_blank"} for name in side.key_names]
    return conditions[0] if len(conditions) == 1 else {"any": conditions}


def _same_fixes(
    side: _Side, other: _Side, key: dict, ways: list[list[str]] | None, close_ways: list[list[str]] | None
) -> list[dict]:
    """Ready-made steps that make an unmatched key and its closest key the same: one fix rewrites
    this side, one the other side. A side whose differing key column is not text gets none."""
    close = key["closest"]
    differs = [i for i in range(len(side.keys)) if key["m"][i] != close["m"][i]]
    fixes = []
    for table, spellings, target in ((side, ways, close["key"]), (other, close_ways, key["key"])):
        if spellings is None or any(table.keys[i]["family"] != "text" for i in differs):
            continue
        steps, changes = [], []
        for i in differs:
            recode = {text: target[i] for text in spellings[i] if text != target[i]}
            if recode:
                steps.append({"op": "map_values", "params": {"col": table.keys[i]["name"], "map": recode}})
                changes += [f'"{text}" to "{target[i]}"' for text in recode]
        if steps:
            label = f"Change {listing(changes, 3)} in {table.name}"
            fixes.append({"side": table.word, "label": label, "steps": steps})
    return fixes


def _listed(side: _Side, other: _Side, match: str, key: dict, ways: Callable, other_ways: Callable) -> dict:
    """One unmatched key as the preview returns it."""
    close = key["closest"]
    show = _key_filter(side, match, key["m"], ways(key["m"]))
    entry = {"key": key["key"], "rows": key["rows"], "closest": None, "show": show}
    if close:
        differs = [i for i in range(len(side.keys)) if key["m"][i] != close["m"][i]]
        mine, theirs = ([k["key"][i] for i in differs] for k in (key, close))
        entry |= {
            "closest": close["key"],
            "closest_rows": close["rows"],
            "closeness": close["how"],
            "offer": f"Treat {_quoted(mine)} and {_quoted(theirs)} as the same",
            "fixes": _same_fixes(side, other, key, ways(key["m"]), other_ways(close["m"])),
        }
    return entry


def _add_up_fix(cur: duckdb.DuckDBPyConnection, right: _Side) -> dict:
    """The offer for a right table that repeats keys: a group table with one row per key.

    Number columns are added up, unless every row of a key carries the same number: that is a
    property of the key (a rate, a price), not an amount, and is kept once. Other columns are kept
    when they are the same on every row of a key and left out when they are not.
    """
    keys = {norm(key["name"]) for key in right.keys}
    others = [c for c in right.columns if norm(c["name"]) not in keys]
    judged = [c for c in others if c["family"] != "other"]
    steady: dict[str, bool] = {}
    if judged:
        parts = range(len(right.keys))
        inner = [f"{key_sql(qi(key['name']), 'exact')} AS k{i}" for i, key in enumerate(right.keys)]
        inner += [f"{qi(c['name'])} AS c{i}" for i, c in enumerate(judged)]
        same = [f"min(c{i}) IS NOT DISTINCT FROM max(c{i}) AS e{i}" for i in range(len(judged))]
        row = cur.execute(
            f"SELECT {', '.join(f'coalesce(bool_and(e{i}), TRUE)' for i in range(len(judged)))} FROM ("
            f"SELECT {', '.join(same)} FROM (SELECT {', '.join(inner)} FROM {right.table}) "
            f"WHERE {' AND '.join(f'k{i} IS NOT NULL' for i in parts)} GROUP BY {', '.join(f'k{i}' for i in parts)})"
        ).fetchone()
        steady = {c["name"]: bool(flag) for c, flag in zip(judged, row)}
    added = [c["name"] for c in judged if c["family"] in ("int", "decimal") and not steady[c["name"]]]
    kept = [c["name"] for c in judged if steady[c["name"]]]
    dropped = [c["name"] for c in others if c["name"] not in added and c["name"] not in kept]
    aggs = [{"name": name, "agg": "sum", "col": name} for name in added]
    aggs += [{"name": name, "agg": "min", "col": name} for name in kept]
    order = [c["name"] for c in others]
    aggs.sort(key=lambda agg: order.index(agg["col"]))
    says = []
    if added:
        says.append(f"Adds up {listing(added)}.")
    if kept:
        says.append(f"Keeps {listing(kept)}.")
    if dropped:
        says.append(f"Drops {listing(dropped)}: several values per key.")
    per_key = _key_text(right.key_names)
    return {
        "label": f"Add up {right.name} per {per_key}",
        "group": {
            "by": [{"col": name} for name in right.key_names],
            "aggs": aggs or [{"name": unique_name("rows", right.key_names), "agg": "count"}],
        },
        "added": added,
        "kept": kept,
        "dropped": dropped,
        "says": " ".join(says),
        "instead": {
            "label": f"Keep the first row per {per_key}",
            "step": {"op": "dedupe", "params": {"keys": right.key_names, "keep": "first"}},
        },
    }


# ---------------------------------------------------------------- preview: warnings


def _changed(totals: list[dict], word: str) -> str:
    """"units 202,708 → 220,999 (9% more), weight ..." for the moved totals of one side."""
    items = []
    for entry in (e for e in totals if e["side"] == word):
        before, after = entry["before"], entry["after"]
        if before > 0 and after >= 3 * before:
            by = f" ({after / before:,.{0 if after >= 10 * before else 1}f}×)"
        elif before:
            by = f" ({_share(abs(after - before), abs(before))} {'more' if after > before else 'less'})"
        else:
            by = ""
        items.append(f"{entry['column']} {_amount(before)} → {_amount(after)}{by}")
    return listing(items, 3)


def _warnings(
    left: _Side, right: _Side, how: str, counts: dict, totals: list[dict], gain: int, lists: dict, repeats: dict,
    one_spelling: bool,
) -> list[dict]:
    """What to know before applying the join, as plain sentences, most important first."""
    notes: list[dict] = []
    lname, rname = left.name, right.name
    l_alone, r_alone = counts["l_rows"] - counts["l_matched"], counts["r_rows"] - counts["r_matched"]
    extra = counts["inner"] - counts["l_matched"]

    def say(level: str, message: str) -> None:
        notes.append({"level": level, "message": message})

    if extra and how not in LEFT_ALONE:
        used = [_key_text(r["key"]) for r in repeats["r"] if r["matched"]]
        if counts["r_multi"] == 1 and used:
            who = f"{rname} has {counts['r_multi_most']:,} rows for {used[0]}"
        else:
            keys = f"{counts['r_multi']:,} key{'' if counts['r_multi'] == 1 else 's'}"
            who = f"{rname} has up to {counts['r_multi_most']:,} rows for {keys}"
            who += f" ({listing(used, 3)})" if used else ""
        if how == "left":
            effect = f"{extra:,} more row{'' if extra == 1 else 's'} than {lname}"
        else:
            again = _rows(counts["l_again"], lname, ("repeats", "repeat"))
            effect = f"{again} ({extra:,} extra row{'' if extra == 1 else 's'})"
        spelled = "" if one_spelling else f" {rname} spells some of these keys several ways."
        say("warn", f"{who}: {effect}. Totals double-count.{spelled}")
    moved = how not in LEFT_ALONE and any(e["side"] == "left" for e in totals)
    if moved and extra:  # counted twice: the totals show by how much. Otherwise rows were lost, and that comes first
        say("warn", f"{lname} totals change: {_changed(totals, 'left')}.")

    if counts["l_keys"] and counts["r_keys"] and not counts["l_matched"]:
        result = {
            "inner": "the result is empty", "left_match": "the result is empty", "left_only": f"the result is all of {lname}",
            "right": f"every {lname} column stays blank",
        }  # fmt: skip
        check = f"{_key_text(left.key_names)} and {_key_text(right.key_names)} hold the same kind of value"
        if left.key_names == right.key_names:
            check = f"{_key_text(left.key_names)} is written the same way in both tables"
        effect = result.get(how, f"every {rname} column stays blank")
        say("warn", f"No {lname} row matches {rname}: {effect}. Check that {check}.")
    elif how == "left_only" and l_alone:
        share = _share(l_alone, counts["l_rows"])
        say("info", f"{l_alone:,} of {_rows(counts['l_rows'], lname)} unmatched in {rname} ({share}): the result.")
    elif how == "left_only":
        say("info", f"Every {lname} row matches {rname}: the result is empty.")
    elif l_alone:
        alone = f"{_rows(l_alone, lname)} unmatched in {rname} ({_share(l_alone, counts['l_rows'])})"
        say("warn", f"{alone}: {'left out' if how in ('inner', 'right', 'left_match') else f'{rname} columns stay blank'}.")
    if moved and not extra:
        say("warn", f"{lname} totals change: {_changed(totals, 'left')}.")
    if gain:
        near = next((k for k in lists["l"] if k["closest"] and k["closest"]["how"] == "loose"), None)
        example = ""
        if near:
            differs = [i for i in range(len(left.keys)) if near["m"][i] != near["closest"]["m"][i]]
            mine, theirs = ([k["key"][i] for i in differs] for k in (near, near["closest"]))
            example = f" ({_quoted(mine)} and {_quoted(theirs)})"
        more = _rows(gain, lname).replace(" ", " more ", 1)
        say("info", f"{more} {'matches' if gain == 1 else 'match'} ignoring capitals, spaces and punctuation{example}.")
    for a, b in zip(left.keys, right.keys):
        if a["family"] != b["family"]:
            kinds = f"{a['name']} is {FAMILY_LABEL[a['family']]} in {lname}"
            kinds += f" and {b['name']} is {FAMILY_LABEL[b['family']]} in {rname}"
            say("info", f"Key types differ: {kinds}; compared as text.")
    if counts["l_blank"]:
        blank = _rows(counts["l_blank"], lname, ("has", "have"))
        say("info", f"{blank} a blank {' or '.join(left.key_names)}: never matched.")
    if how in LEFT_ALONE:
        return notes
    if r_alone and how in ("full", "right"):
        say("info", f"{_rows(r_alone, rname)} unmatched in {lname}: added with blank {lname} columns.")
    elif r_alone:
        say("info", f"{_rows(r_alone, rname)} not used.")
    if any(e["side"] == "right" for e in totals):
        why = " Its rows repeat per match." if counts["r_again"] else ""
        say("info", f"{rname} totals change: {_changed(totals, 'right')}.{why}")
    if counts["r_blank"]:
        blank = _rows(counts["r_blank"], rname, ("has", "have"))
        say("info", f"{blank} a blank {' or '.join(right.key_names)}: never matched.")
    return notes


# ---------------------------------------------------------------- preview


def _plain_side(side: _Side, rows: int, matched: int) -> dict:
    """One side of a preview that only counts rows: everything about keys is left empty."""
    return {
        "name": side.name, "key": [key["name"] for key in side.keys], "rows": rows, "key_blank": 0, "key_distinct": 0,
        "key_unique": False, "matched_rows": matched, "unmatched_rows": rows - matched, "unmatched_keys": 0, "unmatched": [],
        "near_misses": [], "repeated_keys": 0, "max_rows_per_key": 0, "repeats": [], "blank_show": None,
    }  # fmt: skip


def _plain_preview(
    cur: duckdb.DuckDBPyConnection, lside: _Side, rside: _Side, pairs: list[dict], how: str, match: str, one: str, prefix: str,
    others: dict | None = None,
) -> dict:
    """The preview of a join that is not a plain match of keys: every combination, pairs that
    compare sizes, the closest earlier row. The rows are counted by running the condition itself;
    the lists about keys (unmatched, close and repeated ones), the totals and the fix stay empty,
    and "plain": True says so."""
    l_rows, r_rows = (cur.execute(f"SELECT count(*) FROM {side.table}").fetchone()[0] for side in (lside, rside))
    nearest = any(pair_op(pair) == "nearest_before" for pair in pairs)
    if how == "cross":
        inner, l_matched, r_matched = l_rows * r_rows, l_rows if r_rows else 0, r_rows if l_rows else 0
        l_most, r_most = r_rows, l_rows
    else:
        triples = [(lkey, rkey, pair_op(pair)) for lkey, rkey, pair in zip(lside.keys, rside.keys, pairs)]
        kind = "ASOF JOIN" if nearest else "JOIN"
        inner, l_matched, r_matched, l_most, r_most = cur.execute(
            f"WITH j AS MATERIALIZED (SELECT l.__rid AS a, r.__rid AS b FROM {lside.table} l {kind} {rside.table} r "
            f"ON {on_sql(triples, match)}) "
            "SELECT (SELECT count(*) FROM j), (SELECT count(*) FROM (SELECT DISTINCT a FROM j)), "
            "(SELECT count(*) FROM (SELECT DISTINCT b FROM j)), "
            "(SELECT coalesce(max(n), 0) FROM (SELECT count(*) AS n FROM j GROUP BY a)), "
            "(SELECT coalesce(max(n), 0) FROM (SELECT count(*) AS n FROM j GROUP BY b))"
        ).fetchone()
    if one != "all" and how != "cross":
        inner, l_most = l_matched, min(l_most, 1)
    l_alone, r_alone = l_rows - l_matched, r_rows - r_matched
    by_how = {
        "left": inner + l_alone, "inner": inner, "full": inner + l_alone + r_alone, "left_only": l_alone,
        "right": inner + r_alone, "left_match": l_matched, "cross": l_rows * r_rows,
    }  # fmt: skip
    if how == "cross":  # the other ways need pairs: counted with them when there are some, else not known
        by_how = {name: None for name in by_how} | (others or {}) | {"cross": l_rows * r_rows}
    return {
        "left": _plain_side(lside, l_rows, l_matched),
        "right": _plain_side(rside, r_rows, r_matched),
        "relationship": _RELATIONSHIP[(r_most <= 1, l_most <= 1)],
        "how": how, "match": match, "one": one, "plain": True,
        "result_rows": by_how[how], "result_rows_by_how": by_how,
        "result_columns": _result_columns(lside, rside, how, prefix, [pair_op(pair) for pair in pairs]),
        "match_gain": 0, "ignore_case_gain": 0, "totals": [], "fix": None, "warnings": [],
    }  # fmt: skip


def _one_match(counts: dict, lside: _Side) -> None:
    """The counts of a join in which every left row keeps one match at most: no row comes out
    twice, so a matched left row counts once, also in the totals of the left number columns."""
    counts["inner"] = counts["l_matched"]
    for name in ("l_again", "r_again", "r_multi", "r_multi_most", "r_multi_spelled"):
        counts[name] = 0
    for i in range(len(lside.numbers)):
        counts[f"l_in{i}"] = counts[f"l_all{i}"] - counts[f"l_out{i}"]


def preview(
    cur: duckdb.DuckDBPyConnection, left: dict, right: dict, on: list[dict], how: str = "left", match: str = "exact",
    take: list[str] | None = None, one: str = "all", prefix: str | None = None,
) -> dict:
    """What joining `left` with `right` on the `on` pairs would give; nothing is built or saved.

    `left` / `right` are {"name": shown name, "table": materialized table, "columns": [{"name", "type"}]},
    `on` is [{"left": column, "right": column, "op"?: one of PAIR_OPS}] (none for "cross"), `how` one
    of HOWS, `match` one of MATCHES, `take` the right columns to bring in (None = all), `one` one of
    ONES and `prefix` the text put before the names of the added columns, as in the join table's
    settings. Returns the shape of SPEC 7 plus "totals", "fix" and "match_gain" (SPEC 13), and "one".
    A join that is not a plain match of keys ("cross", a pair whose op is not "=") is answered by
    counting rows only: the same shape with "plain": True and the lists about keys empty. For
    "cross" without pairs the other ways of "result_rows_by_how" are None.
    With `one` other than "all" the totals of the right table's numbers are not worked out.
    """
    if how not in HOWS:
        raise UserError(f'"{how}" is not a way to join. Use one of: {", ".join(HOWS)}.')
    if match not in MATCHES:
        raise UserError(f'"{match}" is not a way to match keys. Use "exact" or "loose".')
    if one not in ONES:
        raise UserError(f'"{one}" is not a choice for the matches to keep. Use one of: {", ".join(ONES)}.')
    prefix = prefix or ""
    pairs = on if isinstance(on, list) else []
    if how == "cross":
        others = preview(cur, left, right, pairs, "inner", match, take, one, prefix)["result_rows_by_how"] if pairs else None
        return _plain_preview(cur, _side(left, "l", []), _side(right, "r", [], take), [], how, match, one, prefix, others)
    if not pairs or not all(isinstance(pair, dict) and "left" in pair and "right" in pair for pair in pairs):
        raise UserError("Pick at least one pair of columns to match the two tables on.")
    check_ops(pairs)
    lside = _side(left, "l", [pair["left"] for pair in pairs])
    rside = _side(right, "r", [pair["right"] for pair in pairs], take)
    if any(pair_op(pair) != "=" for pair in pairs):
        return _plain_preview(cur, lside, rside, pairs, how, match, one, prefix)
    if one != "all":
        rside = replace(rside, numbers=[])  # which of several right rows is kept is not known per key
    loose, missed = match == "loose", []  # missed: sentences about parts of the answer that could not be worked out

    def attempt(what: str, work: Callable[[], Any], otherwise: Any) -> Any:
        """One part of the answer that the rest can do without: when the database refuses it, the
        preview says so in a sentence and goes on. Being cancelled is not a refusal."""
        try:
            return work()
        except duckdb.InterruptException:
            raise
        except duckdb.Error:
            missed.append(what)
            return otherwise

    try:
        try:
            counts = _build(cur, lside, rside, loose)
        except duckdb.InterruptException:
            raise
        except duckdb.Error:
            if not (lside.numbers or rside.numbers):
                raise
            lside, rside = replace(lside, numbers=[]), replace(rside, numbers=[])  # count again without the totals
            counts = _build(cur, lside, rside, loose)
            missed.append("The totals of the number columns could not be checked for this join.")
        if one != "all":
            _one_match(counts, lside)
        both = ((lside, rside), (rside, lside))
        lists, repeats, gain = {"l": [], "r": []}, {"l": [], "r": []}, 0
        for side, other in both:
            if counts[f"{side.tag}_orphans"]:
                with_gain = side is lside and not loose
                lists[side.tag], found = attempt(
                    f"The {side.name} keys with no match could not be listed.",
                    lambda: _unmatched(cur, side, other, loose, with_gain), ([], 0))
                gain = found if side is lside else gain
            if counts[f"{side.tag}_repeated"]:
                repeats[side.tag] = attempt(
                    f"The repeated keys of {side.name} could not be listed.",
                    lambda: _repeats(cur, side, other, loose), [])
        # the keys the answer lists: the biggest unmatched ones, then further ones that have a close key
        shown = {
            tag: keys[:LISTED] + [k for k in keys[LISTED:] if k["closest"]][:LISTED] for tag, keys in lists.items()
        }
        spelled: dict[str, dict | None] = {}
        if loose:
            for side, other in both:
                mine = {k["m"] for k in shown[side.tag]} | {r["m"] for r in repeats[side.tag]}
                theirs = {k["closest"]["m"] for k in shown[other.tag] if k["closest"]}
                try:
                    spelled[side.tag] = _spellings(cur, side, mine | theirs)
                except duckdb.InterruptException:
                    raise
                except duckdb.Error:
                    spelled[side.tag] = None  # the filters then state the key itself instead of its spellings
        fix, multiplies = None, how not in LEFT_ALONE and counts["inner"] > counts["l_matched"]
        one_spelling = not counts.get("r_multi_spelled")
        if multiplies and one_spelling:
            fix = attempt(
                f"No table that adds up {rside.name} could be put together.", lambda: _add_up_fix(cur, rside), None)
    finally:
        _drop_scratch(cur)

    def ways(tag: str) -> Callable[[tuple], list[list[str]] | None]:  # how a key is written on its side, per part
        if not loose:
            return lambda key: [[part] for part in key]
        return lambda key: None if spelled[tag] is None else spelled[tag].get(key)

    def report(side: _Side, other: _Side) -> dict:
        s = side.tag
        entries = [_listed(side, other, match, key, ways(s), ways(other.tag)) for key in shown[s]]
        return {
            "name": side.name,
            "key": [key["name"] for key in side.keys],
            "rows": counts[f"{s}_rows"],
            "key_blank": counts[f"{s}_blank"],
            "key_distinct": counts[f"{s}_keys"],
            "key_unique": counts[f"{s}_most"] <= 1,
            "matched_rows": counts[f"{s}_matched"],
            "unmatched_rows": counts[f"{s}_rows"] - counts[f"{s}_matched"],
            "unmatched_keys": counts[f"{s}_orphans"],
            "unmatched": entries[:LISTED],
            "near_misses": entries[LISTED:],
            "repeated_keys": counts[f"{s}_repeated"],
            "max_rows_per_key": counts[f"{s}_most"],
            "repeats": [
                {**{name: r[name] for name in ("key", "rows", "matched")},
                 "show": _key_filter(side, match, r["m"], ways(s)(r["m"]))}
                for r in repeats[s]
            ],
            "blank_show": _blank_filter(side) if counts[f"{s}_blank"] else None,
        }

    inner = counts["inner"]
    l_alone, r_alone = counts["l_rows"] - counts["l_matched"], counts["r_rows"] - counts["r_matched"]
    by_how = {
        "left": inner + l_alone, "inner": inner, "full": inner + l_alone + r_alone, "left_only": l_alone,
        "right": inner + r_alone, "left_match": counts["l_matched"], "cross": counts["l_rows"] * counts["r_rows"],
    }  # fmt: skip
    totals = _totals(lside, rside, counts, how)
    return {
        "left": report(lside, rside),
        "right": report(rside, lside),
        "relationship": _RELATIONSHIP[(counts["l_most"] <= 1, counts["r_most"] <= 1)],
        "how": how,
        "match": match,
        "one": one,
        "result_rows": by_how[how],
        "result_rows_by_how": by_how,
        "result_columns": _result_columns(lside, rside, how, prefix),
        "match_gain": gain,
        "ignore_case_gain": gain,
        "totals": totals,
        "fix": fix,
        "warnings": _warnings(lside, rside, how, counts, totals, gain, lists, repeats, one_spelling)
        + [{"level": "info", "message": message} for message in missed],
    }


# ---------------------------------------------------------------- suggest

_KEY_FAMILIES = ("text", "int", "date")  # dates only as the second half of a two-column key
_PLAIN_WORDS = frozenset({"id", "key", "code", "no", "num", "number", "nr", "ref", "name"})  # say little alone


def _words(name: str) -> list[str]:
    """The words of a column name: "OrderID", "order_id" and "Order Id" all give order, id."""
    return re.findall(r"[^\W_]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).lower())


def _same_word(a: str, b: str) -> bool:
    """Equal, singular and plural, or one a short form of the other (cust / customer)."""
    short, long = sorted((a, b), key=len)
    return long in (short, short + "s") or (len(short) >= 3 and long.startswith(short))


def _weight(word: str) -> float:
    return 0.3 if word in _PLAIN_WORDS else 1.0


def _name_similarity(left: str, right: str) -> float:
    """0-1. 1 for the same name ignoring case, spaces, underscores and punctuation; below that, the
    share of words the two names have in common, where words such as id, name or code count little."""
    a, b = _words(left), _words(right)
    if not a or not b:
        return 1.0 if left.strip().lower() == right.strip().lower() else 0.0
    if "".join(a) == "".join(b):
        return 1.0
    free, shared = list(b), 0.0
    for word in a:
        twin = next((other for other in free if _same_word(word, other)), None)
        if twin is not None:
            free.remove(twin)
            shared += min(_weight(word), _weight(twin))
    return min(0.95, shared / (sum(map(_weight, a)) + sum(map(_weight, b)) - shared))


def _values_sql(table: str, columns: list[dict]) -> str:
    """Per column (c): its different values in their loose form (v) with the rows each one has (n).
    The blank rows of a column come along as one row with v NULL: a WHERE on v would be moved below
    the GROUP BY, and the loose form would then be worked out for every row instead of every value."""
    return " UNION ALL ".join(
        f"SELECT {i} AS c, v, CAST(sum(n) AS BIGINT) AS n FROM (SELECT {key_sql('t', 'loose')} AS v, n FROM "
        f"(SELECT CAST({qi(column['name'])} AS VARCHAR) AS t, count(*) AS n FROM {table} GROUP BY 1)) GROUP BY v"
        for i, column in enumerate(columns)
    )


def _overlaps(
    cur: duckdb.DuckDBPyConnection, left_table: str, lcols: list[dict], right_table: str, rcols: list[dict]
) -> tuple[dict, dict, dict]:
    """What the columns hold and share, from one query.

    Returns (seen, shared, rows): seen[(side, column index)] = (different values, filled rows,
    most rows on one value); shared[(left index, right index)] = [left values found on the right,
    right values found on the left], each counted on at most OVERLAP_VALUES values of the first
    side (picked by hash, so the same ones every time) against all values of the second;
    rows[side] = rows of the table.
    """
    filled = "FILTER (WHERE v IS NOT NULL)"
    sample = f"SELECT c, unnest(arg_min(v, hash(v), {OVERLAP_VALUES}) {filled}) AS v FROM {{}} GROUP BY c"
    stats = f"count(v), coalesce(sum(n) {filled}, 0), coalesce(max(n) {filled}, 0)"
    fetched = cur.execute(
        f"""
        WITH lv AS MATERIALIZED ({_values_sql(left_table, lcols)}),
             rv AS MATERIALIZED ({_values_sql(right_table, rcols)}),
             ls AS MATERIALIZED ({sample.format('lv')}),
             rs AS MATERIALIZED ({sample.format('rv')})
        SELECT 'l' AS part, c AS a, -1 AS b, {stats} FROM lv GROUP BY c
        UNION ALL SELECT 'r', c, -1, {stats} FROM rv GROUP BY c
        UNION ALL SELECT 'lr', s.c, f.c, count(*), 0, 0 FROM ls s JOIN rv f ON f.v = s.v GROUP BY s.c, f.c
        UNION ALL SELECT 'rl', f.c, s.c, count(*), 0, 0 FROM rs s JOIN lv f ON f.v = s.v GROUP BY f.c, s.c
        UNION ALL SELECT 'ln', -1, -1, count(*), 0, 0 FROM {left_table}
        UNION ALL SELECT 'rn', -1, -1, count(*), 0, 0 FROM {right_table}"""
    ).fetchall()
    seen, shared, rows = {}, {}, {}
    for part, a, b, x, y, z in fetched:
        if part in ("l", "r"):
            if x:  # a column that is blank on every row is not a key
                seen[(part, a)] = (x, int(y), z)
        elif part in ("ln", "rn"):
            rows[part[0]] = x
        else:
            shared.setdefault((a, b), [0, 0])[part == "rl"] = x
    return seen, shared, rows


def _told(name: str, side: str, same_name: bool) -> str:
    """A column in a sentence; when both columns have one name, the side tells them apart."""
    return f"{name} on the {side}" if same_name else name


def _pair(a: dict, b: dict, seen_a: tuple, seen_b: tuple, shared: list[int]) -> dict | None:
    """One left column with one right column as a possible key, or None when nothing speaks for it."""
    (a_values, a_rows, _), (b_values, b_rows, _) = seen_a, seen_b
    alike = _name_similarity(a["name"], b["name"])
    same_name = alike == 1.0
    if a_values <= b_values:  # the side with fewer different values is looked up in the other
        small, other, sides, values, found = a["name"], b["name"], ("left", "right"), a_values, shared[0]
    else:
        small, other, sides, values, found = b["name"], a["name"], ("right", "left"), b_values, shared[1]
    here, there = (f" on the {sides[0]}", f" on the {sides[1]}") if same_name else ("", "")  # one name: say which side
    checked = min(values, OVERLAP_VALUES)
    overlap = found / checked
    if not found and not same_name:
        return None  # different names and no value in common
    if a["family"] == b["family"] == "int" and not alike:
        return None  # whole numbers overlap by accident (1, 2, 3 ...); the names must say something too
    score = 0.5 * alike + 0.5 * overlap
    if score < MIN_SCORE:
        return None
    if checked < values:
        share = _share(found, checked) if found else "None"
        said = f"{share} of {checked:,} {small} values checked{here} are in {other}{there}."
    elif found == values:
        said = f"{'The only' if values == 1 else f'All {values:,}'} {small} value{'' if values == 1 else 's'}{here}"
        said += f" {'is' if values == 1 else 'are'} in {other}{there}."
    elif found:
        said = f"{found:,} of {values:,} {small} values{here} are in {other}{there} ({_share(found, values)})."
    else:
        said = f"None of the {values:,} {small} values{here} are in {other}{there}."
    held = (("left", a_values, a_rows), ("right", b_values, b_rows))
    unique = [side for side, different, filled in held if different >= UNIQUE_SHARE * filled]
    return {
        "left": a["name"],
        "right": b["name"],
        "score": round(score, 3),
        "overlap": round(overlap, 3),
        "alike": alike,
        "same_name": same_name,
        "unique": "both" if len(unique) == 2 else unique[0] if unique else None,
        "said": ("Same name. " if same_name else "") + said,
        "date": a["family"] == "date",
    }


def suggest(
    cur: duckdb.DuckDBPyConnection,
    left_table: str,
    left_cols: list[dict],
    right_table: str,
    right_cols: list[dict],
    limit: int = 6,
) -> list[dict]:
    """Key pairs two tables could be joined on, best first.

    Each is {"left", "right", "score", "why"}, or {"pairs": [[left, right], [left, right]], "score",
    "why"} when two columns are needed to identify a row; all carry "overlap", "same_name" and
    "unique" (the side the key identifies rows on) as well.
    """
    lcols = [c for c in _columns(left_cols) if c["family"] in _KEY_FAMILIES]
    rcols = [c for c in _columns(right_cols) if c["family"] in _KEY_FAMILIES]
    if not lcols or not rcols:
        return []
    seen, shared, rows = _overlaps(cur, left_table, lcols, right_table, rcols)
    pairs = []
    for i, a in enumerate(lcols):
        for j, b in enumerate(rcols):
            if (a["family"] == "date") == (b["family"] == "date") and ("l", i) in seen and ("r", j) in seen:
                pair = _pair(a, b, seen[("l", i)], seen[("r", j)], shared.get((i, j), [0, 0]))
                if pair:
                    pairs.append(pair | {"i": i, "j": j})
    pairs.sort(key=lambda p: (not p["same_name"], -p["score"], p["i"], p["j"]))  # ties: the earlier column first
    singles = [p for p in pairs if p["unique"] and not p["date"]]
    halves = [p for p in pairs if not p["unique"]]
    try:
        doubles = _two_column_keys(cur, left_table, lcols, right_table, rcols, halves, seen, rows)
    except duckdb.InterruptException:
        raise
    except duckdb.Error:
        doubles = []  # the single pairs are still worth showing
    found = sorted(singles + doubles, key=lambda p: (not p["same_name"], -p["score"]))
    if not found:  # nothing identifies a row: fall back on columns whose names at least have something in common
        found = [p for p in halves if p["alike"] and not p["date"]]
    return [_suggestion(p) for p in found[:max(0, limit)]]


def _suggestion(pair: dict) -> dict:
    """A scored pair (or two-column key) in the shape `suggest` returns."""
    out = {name: pair[name] for name in ("score", "overlap", "same_name", "unique")}
    if "pairs" in pair:
        return {"pairs": pair["pairs"], **out, "why": pair["said"]}
    if pair["unique"] == "both":
        why = "One row per value on both sides."
    elif pair["unique"]:
        column = _told(pair[pair["unique"]], pair["unique"], pair["same_name"])
        why = f"{column}: one row per value."
    else:
        why = "Rows would multiply: add a second pair of columns."
    return {"left": pair["left"], "right": pair["right"], **out, "why": f"{pair['said']} {why}"}


def _exact(column: dict) -> str:
    return key_sql(qi(column["name"]), "exact")


def _two_column_keys(
    cur: duckdb.DuckDBPyConnection, left_table: str, lcols: list[dict], right_table: str, rcols: list[dict],
    halves: list[dict], seen: dict, rows: dict,
) -> list[dict]:
    """Pairs that repeat on both sides, combined two at a time into keys that identify a row.

    A combination is kept when its two columns together are different on at least UNIQUE_SHARE of
    the rows of the right table (or else of the left). Date columns may only be the second half.
    """
    texts = [p for p in halves if not p["date"]][:HALVES_TRIED]
    dates = [p for p in halves if p["date"]][:HALVES_TRIED]
    combos = [
        (p, q) for n, p in enumerate(texts) for q in texts[n + 1 :] + dates if p["i"] != q["i"] and p["j"] != q["j"]
    ]
    keys = []
    for side, table, cols, at in (("right", right_table, rcols, "j"), ("left", left_table, lcols, "i")):
        open_combos = [c for c in combos if not any(k["halves"] == c for k in keys)]
        possible = []
        for p, q in open_combos:  # two columns cannot tell more rows apart than their values multiply to
            (p_values, p_rows, _), (q_values, q_rows, _) = seen[(side[0], p[at])], seen[(side[0], q[at])]
            if p_values * q_values >= UNIQUE_SHARE * max(1, p_rows + q_rows - rows[side[0]]):
                possible.append((p, q))
        if not possible:
            continue
        counted = cur.execute(" UNION ALL ".join(
            f"SELECT {n} AS combo, count(*) AS pairs, coalesce(sum(n), 0) AS filled FROM (SELECT count(*) AS n FROM "
            f"(SELECT {_exact(cols[p[at]])} AS a, {_exact(cols[q[at]])} AS b "
            f"FROM {table}) WHERE a IS NOT NULL AND b IS NOT NULL GROUP BY a, b)"
            for n, (p, q) in enumerate(possible)
        )).fetchall()
        for n, different, filled in counted:
            if filled and different >= UNIQUE_SHARE * filled:
                # the halves in the left table's column order, a date last
                first, second = sorted(possible[n], key=lambda half: (half["date"], half["i"]))
                p, q = possible[n]
                names = f"{cols[first[at]]['name']} and {cols[second[at]]['name']}"
                keys.append({
                    "halves": (p, q),
                    "pairs": [[first["left"], first["right"]], [second["left"], second["right"]]],
                    "score": round((p["score"] + q["score"]) / 2, 3),
                    "overlap": min(p["overlap"], q["overlap"]),
                    "same_name": p["same_name"] and q["same_name"],
                    "unique": side,
                    "said": f"{names} together identify a row on the {side}: "
                    f"{different:,} pairs in {int(filled):,} rows.",
                })
    return keys
