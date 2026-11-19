"""Steps on text and names that the other modules do not hold (registered in `app/ops_base.py`).

    tidy_names    every column name in one style (snake_case, lower, UPPER, Title), symbols dropped.
                  `steps.add_step` saves it as a rename step with the names worked out (`tidy_map`),
                  so it reads, edits and follows through like any rename
    encode        a text as it goes into a web address, as Base64 or as hex - and back
    similar       how close two texts are: the edits between them (counted in characters, whatever
                  the alphabet), or a score from 0 to 1
    number_text   a number written out as text: places, thousands separators, text before and after
    make_id       an id per row: from the values of columns (same values, same id), or one per row

Capitals are ignored when texts are compared. A cell that cannot be decoded gives a blank. An id
per row is made from the row's identity, so a row keeps its id every time the table is built.
"""

from __future__ import annotations

import re

from app.config import limit_said, limits
from app.errors import UserError
from app.ops_base import (
    StepCtx,
    _choice,
    _no_clash,
    _op,
    _select,
    _strings,
    _with_new,
    _words,
    columns_said,
    new_name,
    number_column,
    outputs,
    present,
    targets,
    whole,
)
from app.sqlutil import RID, listing, lit, qi, unique_name


def _text(column: dict) -> str:
    """SQL of a column's value as text, blank text read as no value."""
    return present(column) if column["family"] == "text" else f"CAST({qi(column['name'])} AS VARCHAR)"


def _as(p: dict) -> str:
    return f" as {p['name']}" if p.get("name") else ""


# ---------------------------------------------------------------- column names

STYLES = {"snake": "snake_case", "lower": "lower case", "upper": "upper case", "title": "title case", "as_is": "case unchanged"}
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")  # between the words of unitPrice


def tidy(name: str, style: str, symbols: bool) -> str:
    """One name in a style. `symbols`: everything but letters, digits and _ is dropped (it ends a
    word). A name of which nothing is left stays as it is."""
    text = _CAMEL.sub(" ", name) if style in ("snake", "title") else name
    if symbols:
        text = "".join(ch if ch.isalnum() or ch == "_" else " " for ch in text)
    if style == "snake":
        text = re.sub(r"[\s\-./_]+", "_", text.strip()).strip("_").lower()
    elif style == "title":
        text = " ".join(word[:1].upper() + word[1:].lower() for word in re.split(r"[\s_]+", text) if word)
    else:
        text = " ".join(text.split())
        text = text.lower() if style == "lower" else text.upper() if style == "upper" else text
    while text.startswith("__"):
        text = text[1:]
    return text or name


def tidy_map(p: dict, ctx: StepCtx) -> dict[str, str]:
    """{name as it is: tidy name} for the picked columns (all of them when none is picked) whose
    name changes. Two columns that would get one name are numbered (name, name_2); a column that
    has the name already keeps it."""
    style = _choice(p, "style", tuple(STYLES), "snake")
    symbols = p.get("symbols", True)
    if not isinstance(symbols, bool):
        raise UserError("Dropping symbols is either on or off.")
    picked = ctx.columns if p.get("cols") is None else [ctx.col(name) for name in _strings(p["cols"], "column")]
    wanted = {column["name"]: tidy(column["name"], style, symbols) for column in picked}
    taken = [column["name"] for column in ctx.columns if wanted.get(column["name"], column["name"]) == column["name"]]  # these keep their name
    mapping = {}
    for column in ctx.columns:
        if column["name"] not in taken:
            mapping[column["name"]] = unique_name(wanted[column["name"]], taken)
            taken.append(mapping[column["name"]])
    return mapping


@_op("tidy_names")
def _tidy_names(p: dict, ctx: StepCtx) -> str:
    new = tidy_map(p, ctx)
    items = [(qi(c["name"]), new.get(c["name"], c["name"])) for c in ctx.columns]
    _no_clash([name for _, name in items])
    return _select(ctx, items)


@_words("tidy_names")
def _say_tidy_names(p: dict) -> str:
    which = f" {listing(p['cols'])}" if p.get("cols") else ""
    return f"Clean column names{which}: {STYLES[p.get('style', 'snake')]}"


# ---------------------------------------------------------------- encode / decode

_ENCODE = {
    "url": ("url_encode({})", "URL encode {}"),
    # a "%" without two hex digits after it, or bytes that are no UTF-8 text, cannot be decoded: blank (SPEC 15.7)
    "unurl": ("CASE WHEN regexp_matches({0}, '%($|.$|[^0-9A-Fa-f]|.[^0-9A-Fa-f])') THEN NULL ELSE try(url_decode({0})) END", "URL decode {}"),
    "base64": ("to_base64(encode({}))", "Base64 encode {}"),
    "unbase64": ("try(decode(from_base64({})))", "Base64 decode {}"),
    "hex": ("hex({})", "Hex encode {}"),
    "unhex": ("try(decode(unhex({})))", "Hex decode {}"),
}


@_op("encode")
def _encode(p: dict, ctx: StepCtx) -> str:
    """The column itself is changed when no new name is given. A cell that is not URL-encoded, Base64
    or hex (or holds something that is not text) decodes to a blank."""
    columns = targets(p, ctx)
    call = _ENCODE[_choice(p, "fn", tuple(_ENCODE), "url")][0]
    return outputs(p, ctx, [(column, call.format(_text(column))) for column in columns], None)


@_words("encode")
def _say_encode(p: dict) -> str:
    return f"{_ENCODE[p.get('fn', 'url')][1].format(columns_said(p))}{_as(p)}"


# ---------------------------------------------------------------- how close two texts are

_SIMILAR = {"edits": ("edits", "Levenshtein distance of"), "score": ("score", "Similarity of")}
_ODD = "[^\\x00-\\x7F]"  # a character outside plain ASCII: the database counts those as two to four each
_STAND_INS = [*range(1, 9), *range(14, 32)]  # characters no text holds, to stand in for the odd ones of a pair of texts
_STAND_IN_SQL = " || ".join(f"chr({code})" for code in _STAND_INS)


def _edits(a: str, b: str) -> str:
    """SQL of the edits between two texts, counted in characters. The database's own count is in
    bytes, right for plain ASCII only. Other texts are counted with stand-ins: each of their odd
    characters (up to 26 different ones in the pair) is swapped for a plain one first. A pair with
    more of them is worked out cell by cell, the long way."""
    both = f"({a} || {b})"
    odd = f"array_to_string(list_distinct(regexp_extract_all({both}, '{_ODD}')), '')"
    swapped = f"levenshtein(translate({a}, {odd}, {_STAND_IN_SQL}), translate({b}, {odd}, {_STAND_IN_SQL}))"
    left = f"list_transform(regexp_extract_all({a}, '(?s).'), lambda ch: [CAST(unicode(ch) AS BIGINT)])"
    right = f"list_transform(regexp_extract_all({b}, '(?s).'), lambda ch: CAST(unicode(ch) AS BIGINT))"
    places = f"list_transform(range(1, len({right}) + 1), lambda j: [j])"
    cell = f"least(r[e[1] + 1] + 1, n[e[1]] + 1, r[e[1]] + CASE WHEN x[1] = {right}[e[1]] THEN 0 ELSE 1 END)"
    long_way = (
        f"list_reduce({left}, lambda r, x: list_reduce({places}, lambda n, e: list_append(n, {cell}), [r[1] + 1]), "
        f"range(0, len({right}) + 1))[-1]"
    )
    fits = f"length({odd}) <= {len(_STAND_INS)} AND NOT regexp_matches({both}, '[\\x01-\\x08\\x0E-\\x1F]')"
    return (
        f"CASE WHEN {a} IS NULL OR {b} IS NULL THEN NULL WHEN NOT regexp_matches({both}, '{_ODD}') THEN levenshtein({a}, {b}) "
        f"WHEN {fits} THEN {swapped} ELSE {long_way} END"
    )


@_op("similar")
def _similar(p: dict, ctx: StepCtx) -> str:
    """Against another column or a typed text, capitals ignored. `edits`: the fewest single
    characters to add, drop or swap to get from one to the other (0 = the same). `score`: 1 minus
    the edits over the length of the longer text, so 1 = the same and 0 = nothing in its place.
    A blank cell on either side gives a blank."""
    column = ctx.col(p.get("col"))
    if _choice(p, "against", ("column", "text"), "column") == "column":
        other = _text(ctx.col(p.get("to")))
    else:
        typed = p.get("text")
        if not isinstance(typed, str) or not typed.strip():
            raise UserError("Type the text to compare with.")
        other = lit(typed)
    how = _choice(p, "how", tuple(_SIMILAR), "edits")
    a, b = f"lower({_text(column)})", f"lower({other})"
    value = _edits(a, b)
    if how == "score":
        value = f"1 - ({value}) / greatest(length({a}), length({b}))"
    return _with_new(ctx, [(value, new_name(p, ctx, f"{column['name']}_{_SIMILAR[how][0]}"))], after=column["name"])


@_words("similar")
def _say_similar(p: dict) -> str:
    other = f'"{p["text"]}"' if p.get("against") == "text" else p["to"]
    return f"{_SIMILAR[p.get('how', 'edits')][1]} {p['col']} and {other}{_as(p)}"


# ---------------------------------------------------------------- a number as text

PLACES_MAX = limits.PLACES_MAX  # AUGER_PLACES_MAX


def _around(p: dict, key: str) -> str:
    value = p.get(key)
    if value is not None and not isinstance(value, str):
        raise UserError("What goes before and after the number must be text.")
    return value or ""


@_op("number_text")
def _number_text(p: dict, ctx: StepCtx) -> str:
    """1234567.891 as "1,234,567.89": rounded to `places`, with or without thousands separators,
    between the texts `before` and `after`. A minus sign goes in front of `before` (-$5.00)."""
    columns = targets(p, ctx, number_column)
    places = whole(p, "places", "the number of places", 2, low=0)
    thousands = p.get("thousands", True)
    before, after = lit(_around(p, "before")), lit(_around(p, "after"))
    if places > PLACES_MAX:
        raise UserError(f"The number of places can be at most {limit_said('PLACES_MAX', PLACES_MAX)}.")
    if not isinstance(thousands, bool):
        raise UserError("Thousands separators are either on or off.")
    comma, pairs = "," if thousands else "", []
    for column in columns:
        ref = qi(column["name"])
        if column["family"] == "int" and places == 0:  # written from the whole number itself, however long it is
            written = f"format('{{:{comma}}}', {ref})"
        else:
            # rounded first, half away from zero like the Round step (format alone writes 2.5 as "2")
            written = f"format('{{:{comma}.{places}f}}', round(CAST({ref} AS DOUBLE), {places}))"
        signed = f"CASE WHEN regexp_matches({written}, '[1-9]') THEN '-' ELSE '' END || {before} || substr({written}, 2)"
        value = f"CASE WHEN left({written}, 1) = '-' THEN {signed} ELSE {before} || {written} END || {after}"
        pairs.append((column, f"CASE WHEN {ref} IS NULL THEN NULL ELSE {value} END"))
    return outputs(p, ctx, pairs, "text")


@_words("number_text")
def _say_number_text(p: dict) -> str:
    places = p.get("places", 2)
    return f"Format number {columns_said(p)}, {places} decimal{'' if places == 1 else 's'}{_as(p)}"


# ---------------------------------------------------------------- ids


@_op("make_id")
def _make_id(p: dict, ctx: StepCtx) -> str:
    """`columns`: 64 characters worked out from the values of the columns (all of them when none
    is picked) - rows with the same values get the same id, in this table and in any other.
    `random`: an id per row that looks random; a row keeps it every time the table is built."""
    if _choice(p, "how", ("columns", "random"), "columns") == "columns":
        columns = ctx.columns if p.get("cols") is None else [ctx.col(name) for name in _strings(p["cols"], "column")]
        cells = ", ".join(f"coalesce({_text(column)}, '')" for column in columns)
        value = f"sha256(concat_ws(chr(31), {cells}))"
    else:
        value = f"CAST(CAST(md5(CAST({RID} AS VARCHAR) || ':id') AS UUID) AS VARCHAR)"
    return _with_new(ctx, [(value, new_name(p, ctx, "id"))])


@_words("make_id")
def _say_make_id(p: dict) -> str:
    if p.get("how", "columns") == "random":
        return f"Generate ID: UUID{_as(p)}"
    return f"Generate ID: hash of {listing(p['cols']) if p.get('cols') else 'all columns'}{_as(p)}"
