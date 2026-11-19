"""Plain SQL from the engine's own (SPEC 35.8, agent sqlclean): what the Map's SQL cells and script.sql
show never names the hidden columns __rid / __ord of SPEC 1.3, nor any other internal name.

The engine's SELECT for a step or a table reads relations that hold their columns plus __rid and
__ord, and hands both on. `plain` writes the same query over relations that hold only their columns,
giving the same rows in the same order:

- a query that only filters and computes columns over one relation keeps that relation's order by
  itself (DuckDB keeps the order of a scan through filters and projections), so it is written as it
  is, without the hidden columns: `SELECT * FROM input WHERE ...`;
- a query that needs the order of the rows (a window ordered by place, a sort that keeps ties in
  place, a join, a group) numbers the rows of what it reads first, in plain SQL, and orders by that
  number at the end: `FROM (SELECT *, row_number() OVER () AS row_no FROM input)` ... `ORDER BY ...,
  row_no`; the number is left out of what the query gives (`SELECT * EXCLUDE (row_no)`);
- the engine's own working names (`__lo`, `__k0`, `__s` ...) lose their underscores (`lo`, `k0`, `s`),
  made unique against every name the query holds.

A row's identity has no plain form: where the engine's SQL reads it (a seeded draw, an edit of one
row), the row's place in what the query reads stands in for it (`CAST(row_no AS VARCHAR)`), and the
cell says so (app/codegen_sql.py). Everything that hands the identity on is left out: the engine
keeps identities around SQL a user saves by itself (app/sqlcarry.py).

    plain(select, reads, names=()) -> str     one statement (on one line; codegen_sql.pretty sets it out)
    source(select, names=()) -> str           the reading of a file, its rows' number in the file as `file_row`
    written(make) -> str                      make(), and a UserError (the cell says "No code") when it cannot be written
    internal(sql) -> list[str]                the internal names a statement holds (for tests and checks)
    tokens(sql) / text(tokens)                the lexer (quotes and comments kept whole)
"""

from __future__ import annotations

import re
from typing import Any, Iterable

from app.sqlutil import ORD, RID

POSITION = "row_no"  # what the number of a row in what a query reads is called (made unique per query)
IDENTITY = "row_id"  # only where a query must hand on a text identity of its own (set operations)
_HIDDEN = {RID: "rid", ORD: "ord"}
_TOKEN = re.compile(
    r"""(?P<s>[Ee]?'(?:[^']|'')*')"""
    r'''|(?P<q>"(?:[^"]|"")*")'''
    r"""|(?P<c>--[^\n]*|/\*.*?\*/)"""
    r"""|(?P<w>[^\W\d]\w*)"""
    r"""|(?P<n>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+)"""
    r"""|(?P<sp>\s+)"""
    r"""|(?P<p>.)""",
    re.S,
)
_INTERNAL = re.compile(r"^__\w+$")
_KEYWORDS = frozenset(
    """all and any array as asc asof between by case cast check collate column columns constraint create cross current
    default desc distinct do else end except exclude false fetch filter for foreign from full grant group having in
    initially inner intersect into is join lateral leading left like limit natural not null offset on only or order
    outer over pivot placing primary qualify range references rename replace returning right row rows select semi
    anti some struct table then to trailing true union unique unnest unpivot using values variadic when where
    window with within""".split()
)
# words that mean a query may not keep the order of what it reads (windows, joins, groups, sets ...)
_REORDERS = frozenset("over join group distinct union except intersect unnest qualify limit order sample pivot unpivot window using lateral offset".split())


Token = list  # [kind, text]: kind "s" text, "q" quoted name, "c" comment, "w" word, "n" number, "sp" space, "p" other


def tokens(sql: str) -> list[Token] | None:
    """The statement as tokens; None when it holds what this lexer does not read whole (an open
    quote, dollar quoting)."""
    out: list[Token] = []
    for match in _TOKEN.finditer(sql):
        kind = match.lastgroup or "p"
        out.append([kind, match.group()])
    if any(kind == "p" and value in "'\"$" for kind, value in out):
        return None
    return out


def text(listed: Iterable[Token]) -> str:
    return "".join(value for _, value in listed)


def _name(token: Token) -> str | None:
    """The name a word or quoted name stands for, as DuckDB compares names (lower case); None for others."""
    kind, value = token
    if kind == "w":
        return value.lower()
    if kind == "q":
        return value[1:-1].replace('""', '"').lower()
    return None


def _hidden(token: Token) -> str | None:
    """RID or ORD when the token names that hidden column."""
    name = _name(token)
    return name if name in _HIDDEN else None


def internal(sql: str) -> list[str]:
    """Every internal name (two underscores in front) the statement holds outside its texts, once."""
    listed = tokens(sql) or []
    found = [value if kind == "w" else value[1:-1] for kind, value in listed if kind in ("w", "q") and _INTERNAL.match(value if kind == "w" else value[1:-1])]
    return list(dict.fromkeys(found))


def _fresh(base: str, taken: set[str]) -> str:
    candidate, number = base, 2
    while candidate.lower() in taken or candidate.lower() in _KEYWORDS:
        candidate, number = f"{base}_{number}", number + 1
    taken.add(candidate.lower())
    return candidate


def _depths(listed: list[Token]) -> list[int]:
    """The bracket depth each token stands at (a bracket itself at the depth outside it)."""
    depth, out = 0, []
    for kind, value in listed:
        if kind == "p" and value == ")":
            depth -= 1
        out.append(depth)
        if kind == "p" and value == "(":
            depth += 1
    return out


def _words(listed: list[Token]) -> list[str]:
    return [value.lower() for kind, value in listed if kind == "w"]


def _rename_internal(listed: list[Token], user: set[str]) -> tuple[list[Token], set[str]]:
    """(the statement with the engine's working names (not __rid / __ord) without their underscores,
    unique in the statement; the names made, lower case)."""
    taken = {name for token in listed if (name := _name(token)) is not None} | user
    renamed: dict[str, str] = {}
    out = []
    for token in listed:
        kind, value = token
        bare = value if kind == "w" else value[1:-1].replace('""', '"') if kind == "q" else ""
        if kind in ("w", "q") and _INTERNAL.match(bare) and bare.lower() not in _HIDDEN and bare.lower() not in user:
            key = bare.lower()
            if key not in renamed:
                base = bare.lstrip("_") or "x"
                renamed[key] = _fresh(base if re.match(r"^[^\W\d]\w*$", base) else f"x_{base}", taken)
            out.append(["w", renamed[key]])
        else:
            out.append(token)
    return out, {name.lower() for name in renamed.values()}


_ENDS = frozenset("from where group having qualify window order limit offset union except intersect".split())


def _item_span(listed: list[Token], depths: list[int], at: int) -> tuple[int, int] | None:
    """(start, end) of the select item that holds the token at `at` (an alias or a bare name), and
    the comma that goes with it; None when the token does not end an item of a select list."""
    depth = depths[at]
    start = at
    while start > 0:
        kind, value = listed[start - 1]
        if depths[start - 1] < depth or (depths[start - 1] == depth and (value == "," or (kind == "w" and value.lower() in ("select", "distinct")))):
            break
        start -= 1
    end = at + 1
    while end < len(listed) and listed[end][0] in ("sp", "c"):
        end += 1
    following = listed[end] if end < len(listed) else None
    closes = following is None or following == ["p", ","] or following == ["p", ")"] or (following[0] == "w" and following[1].lower() in _ENDS)
    if not closes:
        return None
    before = start - 1
    while before >= 0 and listed[before][0] in ("sp", "c"):
        before -= 1
    if following == ["p", ","]:
        return start, end + 1
    if before >= 0 and listed[before] == ["p", ","]:
        return before, at + 1
    if before >= 0 and listed[before][0] == "w" and listed[before][1].lower() in ("select", "distinct"):
        return None  # the only item of its list
    return start, at + 1


def _drop_dead(listed: list[Token], names: set[str]) -> list[Token]:
    """The select items that make one of `names` (the engine's working names, and __rid) left out where
    nothing reads that name - `expr AS name`, and for __rid also `__rid` / `x.__rid` handed on as they
    are - with the name taken out of EXCLUDE lists too. Again until nothing more goes."""
    for _ in range(50):
        depths = _depths(listed)
        excluded: set[int] = set()
        for place, token in enumerate(listed):
            if token[0] == "w" and token[1].lower() == "exclude":
                opened = next((at for at in range(place + 1, len(listed)) if listed[at][0] not in ("sp", "c")), None)
                if opened is not None and listed[opened] == ["p", "("]:
                    close = next(at for at in range(opened + 1, len(listed)) if depths[at] == depths[opened] and listed[at] == ["p", ")"])
                    excluded.update(range(opened + 1, close))
        made: dict[str, list[tuple[int, int]]] = {}
        read: dict[str, int] = {}
        previous: Token | None = None
        for place, token in enumerate(listed):
            name = _name(token) if token[0] in ("w", "q") else None
            if name in names and place not in excluded:
                span = _item_span(listed, depths, place) if previous is not None and previous[0] == "w" and previous[1].lower() == "as" else None
                if span is None and name == RID:
                    whole = _item_span(listed, depths, place)
                    if whole is not None and _passed(listed[whole[0] : whole[1]] if listed[whole[0]] != ["p", ","] else listed[whole[0] + 1 : whole[1]]):
                        span = whole
                if span is not None:
                    made.setdefault(name, []).append(span)
                else:
                    read[name] = read.get(name, 0) + 1
            if token[0] not in ("sp", "c"):
                previous = token
        def outside(name: str) -> int:  # reads of a name that are not inside one of its own definitions
            spans = made.get(name, [])
            return sum(
                1
                for place, token in enumerate(listed)
                if token[0] in ("w", "q") and _name(token) == name and place not in excluded
                and not any(start <= place < end for start, end in spans)
            )

        dead = [name for name in made if not outside(name)]
        if not dead:
            return listed
        cuts = sorted({span for name in dead for span in made[name]}, reverse=True)
        out = list(listed)
        for start, end in cuts:
            del out[start:end]
        listed = _unexclude(out, set(dead))
    return listed


def _unexclude(listed: list[Token], names: set[str]) -> list[Token]:
    """`names` taken out of every EXCLUDE (...) list; an empty list goes with its word."""
    depths = _depths(listed)
    place = 0
    while place < len(listed):
        token = listed[place]
        if token[0] == "w" and token[1].lower() == "exclude":
            opened = next((at for at in range(place + 1, len(listed)) if listed[at][0] not in ("sp", "c")), None)
            if opened is not None and listed[opened] == ["p", "("]:
                close = next(at for at in range(opened + 1, len(listed)) if depths[at] == depths[opened] and listed[at] == ["p", ")"])
                inside = listed[opened + 1 : close]
                parts = [_solid(inside[a:b]) for a, b in _split(inside, _depths(inside), 0, len(inside), 0)]
                kept = [part for part in parts if not (len(part) == 1 and _name(part[0]) in names)]
                if len(kept) != len(parts):
                    replaced = ", ".join(text(part) for part in kept)
                    if kept:
                        listed = listed[: opened + 1] + [["p", replaced]] + listed[close:]
                    else:
                        start = place
                        while start > 0 and listed[start - 1][0] == "sp":
                            start -= 1
                        listed = listed[:start] + listed[close + 1 :]
                    depths = _depths(listed)
        place += 1
    return listed


def _split(listed: list[Token], depths: list[int], start: int, end: int, depth: int) -> list[tuple[int, int]]:
    """The (start, end) of each comma-separated item between start and end at that depth."""
    items, at = [], start
    for place in range(start, end):
        if listed[place] == ["p", ","] and depths[place] == depth:
            items.append((at, place))
            at = place + 1
    items.append((at, end))
    return items


def _solid(listed: list[Token]) -> list[Token]:
    """The tokens without spaces and comments."""
    return [token for token in listed if token[0] not in ("sp", "c")]


class _Shape:
    """The top level of a SELECT: where its select list and clauses are."""

    def __init__(self, listed: list[Token]):
        self.listed = listed
        self.depths = _depths(listed)
        top = [(place, value.lower()) for place, (kind, value) in enumerate(listed) if kind == "w" and self.depths[place] == 0]
        words = [word for _, word in top]
        self.ok = bool(words) and words[0] == "select"
        self.sets = any(word in ("union", "except", "intersect") for word in words)
        self.distinct = len(words) > 1 and words[1] == "distinct"
        self.ordered = any(word in ("order", "limit", "offset") for word in words) or any(
            word == "using" and following == "sample" for word, following in zip(words, words[1:])
        )
        self.select_at = top[0][0] if self.ok else 0
        ends = [place for place, word in top if word in _ENDS]
        self.from_at = ends[0] if ends else len(listed)  # where the select list ends

    def items(self) -> list[tuple[int, int]]:
        return _split(self.listed, self.depths, self.select_at + 1, self.from_at, 0)


def _star(item: list[Token]) -> bool:
    solid = _solid(item)
    return bool(solid) and solid[0] == ["p", "*"]


def _alias_of(item: list[Token]) -> tuple[list[Token], str | None]:
    """(the expression, the name it is given) of `expr AS name`; (item, None) without AS at its top."""
    depths = _depths(item)
    for place in range(len(item) - 1, -1, -1):
        kind, value = item[place]
        if kind == "w" and value.lower() == "as" and depths[place] == 0:
            rest = _solid(item[place + 1 :])
            if len(rest) == 1 and rest[0][0] in ("w", "q"):
                return item[:place], _name(rest[0])
            return item, None
    return item, None


def _passed(item: list[Token]) -> tuple[str, str] | None:
    """(qualifier or "", hidden name) for an item that hands a hidden column on as it is (`__ord`, `s.__rid`)."""
    solid = _solid(item)
    if len(solid) == 1 and _hidden(solid[0]):
        return "", _hidden(solid[0])
    if len(solid) == 3 and solid[1] == ["p", "."] and _hidden(solid[2]) and solid[0][0] in ("w", "q"):
        return solid[0][1], _hidden(solid[2])
    expr, name = _alias_of(item)
    expression = _solid(expr)
    if name in _HIDDEN and len(expression) == 3 and expression[1] == ["p", "."] and _name(expression[2]) == name:
        return expression[0][1], name
    return None


def _row_number_order(expr: list[Token]) -> list[Token] | None:
    """X for `row_number() OVER (ORDER BY X)` (no partition), else None."""
    solid = _solid(expr)
    words = [value.lower() if kind == "w" else value for kind, value in solid[:7]]
    if words[:7] != ["row_number", "(", ")", "over", "(", "order", "by"] or solid[-1] != ["p", ")"]:
        return None
    start = next(place for place, token in enumerate(expr) if token[0] == "w" and token[1].lower() == "by") + 1
    end = max(place for place, token in enumerate(expr) if token == ["p", ")"])
    inner = expr[start:end]
    depths = _depths(inner)
    if any(token == ["p", ")"] and depth < 0 for token, depth in zip(inner, depths)):
        return None
    return [token for token in inner]


def _modifiers(item: list[Token]) -> tuple[dict[str, tuple[int, int]], int] | None:
    """For a star item: {"exclude" | "replace" | "rename": (start, end) of the bracket's inside}, and
    the place after the star. None when it holds what this does not read."""
    depths = _depths(item)
    found: dict[str, tuple[int, int]] = {}
    place = next(at for at, token in enumerate(item) if token == ["p", "*"]) + 1
    while place < len(item):
        kind, value = item[place]
        if kind in ("sp", "c"):
            place += 1
            continue
        word = value.lower() if kind == "w" else ""
        if word not in ("exclude", "replace", "rename"):
            return None
        open_at = next((at for at in range(place + 1, len(item)) if item[at][0] not in ("sp", "c")), None)
        if open_at is None or item[open_at] != ["p", "("]:
            return None
        close_at = next(at for at in range(open_at + 1, len(item)) if item[at] == ["p", ")"] and depths[at] == depths[open_at])
        found[word] = (open_at + 1, close_at)
        place = close_at + 1
    return found, next(at for at, token in enumerate(item) if token == ["p", "*"]) + 1


class _Reads:
    """Where a statement reads the relations named `names` (a word or quoted name after FROM / JOIN)."""

    def __init__(self, listed: list[Token], names: list[str]):
        wanted = {_read_name(name) for name in names}
        self.places: list[int] = []
        last = None
        for place, token in enumerate(listed):
            if token[0] in ("sp", "c"):
                continue
            if last is not None and last[0] == "w" and last[1].lower() in ("from", "join") and _name(token) in wanted and token[0] in ("w", "q"):
                self.places.append(place)
            last = token


def _read_name(name: str) -> str:
    """A relation's name as written in SQL (`input`, `"t: step 1"`) as DuckDB compares it."""
    found = tokens(name.strip()) or []
    solid = _solid(found)
    return (_name(solid[0]) or name.lower()) if len(solid) == 1 else name.lower()


def _qualified(listed: list[Token], name: str) -> bool:
    """Whether a name is used to qualify a column (`input.x`)."""
    solid = _solid(listed)
    return any(_name(token) == name.lower() and following == ["p", "."] for token, following in zip(solid, solid[1:]))


def _number_reads(listed: list[Token], names: list[str], position: str, identity: str | None) -> list[Token]:
    """Every read of one of `names` numbered: (SELECT *, row_number() OVER () AS row_no FROM name)."""
    reads = _Reads(listed, names)
    out = list(listed)
    for place in reversed(reads.places):
        name = out[place][1]
        made = f"(SELECT *, CAST(row_number() OVER () AS VARCHAR) AS {identity}, row_number() OVER () AS {position}" if identity else f"(SELECT *, row_number() OVER () AS {position}"
        made += f" FROM {name})"  # identity first, as the engine hands on __rid, __ord
        following = _solid(out[place + 1 : place + 3])
        aliased = bool(following) and (following[0][0] in ("w", "q") and following[0][1].lower() not in _KEYWORDS or following[0][1].lower() == "as")
        if not aliased and _qualified(listed, _name(out[place]) or ""):
            made += f" {name}"
        out[place : place + 1] = [["p", made]]
    return out


def _replace_hidden(listed: list[Token], position: str, identity: str | None) -> list[Token]:
    """__ord as the row number; __rid as that number written as text (or as the column `identity`).
    A select item that hands __rid on as it is gives `identity` (made unique by the caller)."""
    depths = _depths(listed)
    out: list[Token] = []
    for place, token in enumerate(listed):
        hidden = _hidden(token) if token[0] in ("w", "q") else None
        if hidden == ORD:
            out.append(["w", position])
        elif hidden == RID:
            qualifier: list[Token] = []
            if len(out) >= 2 and out[-1] == ["p", "."] and out[-2][0] in ("w", "q"):
                qualifier = out[-2:]
                del out[-2:]
            before = _solid(out)[-1:] if out else []
            if before and before[0][0] == "w" and before[0][1].lower() == "as":  # `expr AS __rid`
                out.append(["w", identity or IDENTITY])
            elif identity:
                out.append(["w", f"{text(qualifier)}{identity}"])
            else:
                span = _item_span(listed, depths, place)
                whole = span is not None and _passed([tok for tok in listed[span[0] : span[1]] if tok != ["p", ","]]) is not None
                value = f"CAST({text(qualifier)}{position} AS VARCHAR)"
                out.append(["p", f"{value} AS {IDENTITY}" if whole else value])
        else:
            out.append(token)
    return out


def _keeps_order(listed: list[Token], shape: _Shape, reads: list[str]) -> bool:
    """Whether DuckDB keeps the order of what the statement reads: one relation, read once, filtered
    and given columns, nothing that groups, joins, sorts, numbers or multiplies rows."""
    words = _words(listed)
    if any(word in _REORDERS for word in words) or words.count("select") != 1 or words.count("from") != 1:
        return False
    after = _solid(listed[shape.from_at + 1 :])
    return bool(after) and _name(after[0]) in {_read_name(name) for name in reads}


def _hidden_count(listed: list[Token]) -> int:
    return sum(1 for token in listed if token[0] in ("w", "q") and _hidden(token))


def _generic(listed: list[Token], reads: list[str], taken: set[str]) -> str:
    """Any statement: its reads numbered, its own hidden columns written as `row_no` / `row_id`, then
    left out, the rows in its `row_no` order."""
    position, identity = _fresh(POSITION, taken), _fresh(IDENTITY, taken)
    numbered = _number_reads(listed, reads, position, identity) if _hidden_count(_strip_outputs(listed)) else listed
    renamed = _replace_hidden(numbered, position, identity)
    left_out = [position] + ([identity] if any(_hidden(token) == RID for token in listed if token[0] in ("w", "q")) else [])
    return f"SELECT * EXCLUDE ({', '.join(left_out)}) FROM ({text(renamed)}) ORDER BY {position}"


def _strip_outputs(listed: list[Token]) -> list[Token]:
    """The statement without the `AS __rid` / `AS __ord` of what it gives (to tell whether it reads them)."""
    out, solid_before = [], None
    for token in listed:
        if token[0] in ("w", "q") and _hidden(token) and solid_before is not None and solid_before[0] == "w" and solid_before[1].lower() == "as":
            continue
        out.append(token)
        if token[0] not in ("sp", "c"):
            solid_before = token
    return out


def plain(select: str, reads: list[str], names: Iterable[str] = ()) -> str:
    """The engine's SELECT (it reads the relations named in `reads` - `input`, `"orders"` - which
    hold __rid and __ord, and gives both) as plain SQL over relations that hold only their columns:
    the same rows, columns and order, no internal name. `names`: the columns of what it reads and
    gives (so a name made here is never one of them)."""
    listed = tokens(select.strip())
    if listed is None:
        raise ValueError("unreadable SQL")
    user = {str(name).lower() for name in names}
    listed, made = _rename_internal(listed, user)
    listed = _drop_dead(listed, made | {RID})
    taken = {name for token in listed if (name := _name(token)) is not None} | user | {_read_name(name) for name in reads}
    shape = _Shape(listed)
    if not shape.ok or shape.sets or shape.distinct or shape.ordered:
        return _generic(listed, reads, taken)
    items = shape.items()
    kept: list[list[Token]] = []
    order: list[Token] | None = None  # what the rows are ordered by at the end
    order_passed: tuple[str, str] | None = None  # (qualifier, "") when __ord is handed on as it is
    star_place: int | None = None
    for start, end in items:
        item = listed[start:end]
        passed = _passed(item)
        if passed is not None:
            if passed[1] == ORD:
                order_passed = (passed[0], "")
            continue
        expr, name = _alias_of(item)
        if name == RID:
            continue
        if name == ORD:
            inner = _row_number_order(expr)
            words = _words(expr)
            if inner is not None:
                order = inner
            elif "over" in words or "unnest" in words or any(word in ("select",) for word in words):
                return _generic(listed, reads, taken)
            else:
                order = expr
            continue
        if _star(item):
            parsed = _modifiers(item)
            if parsed is None:
                return _generic(listed, reads, taken)
            found, _ = parsed
            if "rename" in found:
                return _generic(listed, reads, taken)
            item = list(item)
            if "replace" in found:  # REPLACE (row_number() OVER (ORDER BY X) AS "__ord"): the order is X
                start_r, end_r = found["replace"]
                inside = item[start_r:end_r]
                parts = _split(inside, _depths(inside), 0, len(inside), 0)
                left = []
                for part_start, part_end in parts:
                    part = inside[part_start:part_end]
                    part_expr, part_name = _alias_of(part)
                    if part_name == ORD:
                        inner = _row_number_order(part_expr)
                        if inner is None:
                            return _generic(listed, reads, taken)
                        order = inner
                    elif part_name == RID:
                        continue
                    else:
                        left.append(part)
                if order is None and order_passed is None:
                    order_passed = ("", "")
                rebuilt = [token for number, part in enumerate(left) for token in ([["p", ","]] if number else []) + part]
                item[start_r:end_r] = rebuilt
                if not left:  # REPLACE () goes
                    word_at = max(at for at in range(start_r) if item[at][0] == "w" and item[at][1].lower() == "replace")
                    del item[word_at : start_r + len(rebuilt) + 1]
            elif order is None:
                order_passed = ("", "")
            star_place = len(kept)
        kept.append(item)
    if order is None and order_passed is None:
        return _generic(listed, reads, taken)
    head = listed[: shape.select_at + 1]
    tail = listed[shape.from_at :]
    if order is not None:
        order_tokens = order
    else:
        qualifier = order_passed[0]
        order_tokens = [["w", qualifier], ["p", "."], ["w", ORD]] if qualifier else [["w", ORD]]
    body_hidden = _hidden_count(tail) + sum(_hidden_count(item) for item in kept) + (_hidden_count(order_tokens) if order is not None else 0)
    if not body_hidden and order is None and _keeps_order(listed, shape, reads):  # it keeps the order of what it reads by itself
        return _assemble(head, kept, tail)
    if not body_hidden and order is not None:  # its order is its own: nothing to number
        if _constant(order):
            return _assemble(head, kept, tail)
        return f"{_assemble(head, kept, tail).rstrip()} ORDER BY {text(order).strip()}"
    position = _fresh(POSITION, taken)
    if star_place is not None and _passes(tail, reads):
        kept[star_place] = _exclude(kept[star_place], position)
    statement = _assemble(head, kept, tail)
    numbered = _number_reads(tokens(statement) or [], reads, position, None)
    body = _replace_hidden(numbered, position, None)
    ordered = _replace_hidden(order_tokens, position, None)
    return f"{text(body).rstrip()} ORDER BY {text(ordered).strip()}"


def _assemble(head: list[Token], kept: list[list[Token]], tail: list[Token]) -> str:
    items = ", ".join(text(item).strip() for item in kept)
    return f"{text(head).rstrip()} {items} {text(tail).lstrip()}".strip()


def _exclude(item: list[Token], name: str) -> list[Token]:
    """A star item that leaves out `name` too."""
    parsed = _modifiers(item)
    found, after_star = parsed if parsed else ({}, None)
    if "exclude" in found:
        start, end = found["exclude"]
        return item[:end] + [["p", f", {name}"]] + item[end:]
    return item[:after_star] + [["p", f" EXCLUDE ({name})"]] + item[after_star:]


_CONSTANT_WORDS = frozenset("cast null as bigint integer varchar double boolean true false".split())


def _constant(order: list[Token]) -> bool:
    """Whether an order is one value for every row (CAST(NULL AS BIGINT))."""
    solid = _solid(order)
    return all(kind in ("n", "p", "s") or (kind == "w" and value.lower() in _CONSTANT_WORDS) for kind, value in solid)


def _passes(tail: list[Token], reads: list[str]) -> bool:
    """Whether a star over this FROM clause hands on the number a numbered read adds: the FROM is one
    of the reads itself, a join that has one at its top, or a subquery whose own star does."""
    depths = _depths(tail)
    wanted = {_read_name(name) for name in reads}
    clause = []
    for place, token in enumerate(tail[1:], start=1):
        if depths[place] == 0 and token[0] == "w" and token[1].lower() in _ENDS - {"from"}:
            break
        clause.append((place, token))
    previous = None
    for place, token in clause:
        if token[0] in ("sp", "c"):
            continue
        if depths[place] == 0 and token[0] in ("w", "q") and _name(token) in wanted and (previous is None or (previous[0] == "w" and previous[1].lower() in ("from", "join"))):
            return True
        if depths[place] == 0 and token == ["p", "("] and (previous is None or (previous[0] == "w" and previous[1].lower() in ("from", "join"))):
            close = next(at for at in range(place + 1, len(tail)) if depths[at] == 0 and tail[at] == ["p", ")"])
            inner = tail[place + 1 : close]
            shape = _Shape(inner)
            if shape.ok and any(_star(inner[a:b]) for a, b in shape.items()) and _passes(inner[shape.from_at :], reads):
                return True
        previous = token
    return False


# ---------------------------------------------------------------- steps the engine writes by row identity

PLACED = ("delete_rows", "edit_cells")  # name rows by their identity: the SQL names them by their place
DRAWN = ("random", "sample")  # draw from the row's identity (make_id too, with how "random")


def drawn(step: dict) -> bool:
    """Whether the engine draws this step's values from each row's identity (a seeded draw)."""
    op, params = step.get("op"), step.get("params") or {}
    return op in DRAWN or (op == "make_id" and params.get("how") == "random")


def by_place(step: dict, columns: list[dict], source: str, places: Any) -> str | None:
    """Plain SQL for Insert rows, Delete rows and Edit cells, or None for any other step. `places`:
    {row identity: its place (1, 2 ...) among the rows the step reads}, for the rows the step names
    (identities that are not there are left out, as the engine leaves them)."""
    from app import ops_combine, steps
    from app.sqlutil import find_column, lit, qi

    op, params = step.get("op"), step.get("params") or {}
    if op == "add_rows":
        rows = ops_combine._typed_rows(params)
        if not rows:
            return f"SELECT * FROM {source}"
        width = len(columns)
        if any(len(row) > width for row in rows):
            return None  # the engine refuses it; compile_step said so already
        names = [f"c{number}" for number in range(width)]
        values = ", ".join(
            "(" + ", ".join(lit(steps._cell_text(value)) for value in [*row, *[None] * (width - len(row))]) + ")" for row in rows
        )
        cells = ", ".join(f"CAST(TRY_CAST({name} AS {column['type']}) AS {column['type']}) AS {qi(column['name'])}" for name, column in zip(names, columns))
        return f"SELECT * FROM {source} UNION ALL SELECT {cells} FROM (VALUES {values}) v({', '.join(names)})"
    if op not in PLACED or places is None:
        return None
    position = _fresh(POSITION, {column["name"].lower() for column in columns})
    numbered = f"(SELECT *, row_number() OVER () AS {position} FROM {source})"
    if op == "delete_rows":
        wanted = steps._rids(params)
        found = places(wanted)
        listed = sorted({found[rid] for rid in wanted if rid in found})
        if not listed:
            return f"SELECT * FROM {source}"
        return f"SELECT * EXCLUDE ({position}) FROM {numbered} WHERE {position} NOT IN ({', '.join(map(str, listed))}) ORDER BY {position}"
    edits = steps._edits(params)
    found = places([str(edit["rid"]) for edit in edits])
    by_column: dict[str, dict[int, Any]] = {}
    for edit in edits:
        column = find_column(columns, edit["col"])
        if column is not None and str(edit["rid"]) in found:
            by_column.setdefault(column["name"], {})[found[str(edit["rid"])]] = edit["value"]
    if not by_column:
        return f"SELECT * FROM {source}"
    replaced = []
    for column in columns:  # in the order of the table
        if column["name"] not in by_column:
            continue
        ref = qi(column["name"])
        whens = []
        for place, value in sorted(by_column[column["name"]].items()):
            text_value = steps._cell_text(value)
            if text_value is None:
                then = "NULL"
            elif column["family"] == "text":
                then = lit(text_value)
            else:
                then = f"coalesce(TRY_CAST({lit(text_value)} AS {column['type']}), {ref})"  # a value that does not fit leaves the cell as it was
            whens.append(f"WHEN {place} THEN {then}")
        replaced.append(f"CASE {position} {' '.join(whens)} ELSE {ref} END AS {ref}")
    return f"SELECT * EXCLUDE ({position}) REPLACE ({', '.join(replaced)}) FROM {numbered} ORDER BY {position}"


# ---------------------------------------------------------------- the reading of a file


FILE_ROW = "file_row"  # a row's number in the file (blank rows counted), what a reading picks its rows by


def source(select: str, names: Iterable[str] = ()) -> str:
    """The engine's reading of a file (app/codegen_sql_script.py `reading`) as plain SQL: its rows
    carry their number in the file (the engine's __rid), which picks the header and the rows in range;
    that number is called `file_row` here, and what the reading gives leaves it out, in its order."""
    listed = tokens(select.strip())
    if listed is None:
        raise ValueError("unreadable SQL")
    depths = _depths(listed)
    user = {str(name).lower() for name in names}
    row = _fresh(FILE_ROW, {name for token in listed if (name := _name(token)) is not None} | user)
    out: list[Token] = []
    previous: Token | None = None
    for place, token in enumerate(listed):
        output = depths[place] == 0 and previous is not None and previous[0] == "w" and previous[1].lower() == "as"
        if token[0] in ("w", "q") and _hidden(token) == RID and not output:
            out.append(["w", row])
        else:
            out.append(token)
        if token[0] not in ("sp", "c"):
            previous = token
    return plain(text(out), [], names)


def written(make: Any) -> str:
    """`make()` (plain / source); a statement it cannot write plainly - or a fault of this module - is a
    UserError, so the cell says it has no SQL instead of the page failing. What it writes is checked
    for internal names once more."""
    import logging

    from app.errors import UserError

    try:
        made = make()
    except Exception:  # noqa: BLE001 - logged; the cell says why it has no code
        logging.getLogger("auger").exception("plain SQL could not be written")
        raise UserError("Auger cannot write this as plain SQL.") from None
    if any(kind == "w" and _INTERNAL.match(value) for kind, value in tokens(made) or []):  # a quoted "__x" is a column of the user's
        raise UserError("Auger cannot write this as plain SQL.")
    return made
