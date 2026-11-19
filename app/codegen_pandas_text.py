"""pandas for the steps of app/ops_text.py (SPEC 33): Clean column names, Encode / decode, Text
similarity, Format number, Generate ID. Where Python has the function (urllib, base64, hashlib) a
cell goes through it with .map; the small helpers are written into the cell."""

from __future__ import annotations

from app import ops_text
from app.codegen_pandas import Cell, _wrap, as_text, col, emits, present, py, q
from app.codegen_pandas_values import added, outputs
from app.ops_base import StepCtx, _choice, _strings, number_column, targets, whole


def _text(column: dict, cell: Cell) -> str:
    """ops_text._text: a column as text, blank text read as no value."""
    return present(column) if column["family"] == "text" else as_text(column, cell)


@emits("tidy_names")
def _tidy_names(p: dict, ctx: StepCtx, cell: Cell) -> str:
    return f"df.rename(columns={py(ops_text.tidy_map(p, ctx))})"


_URL_DECODED = '''def url_decoded(text):
    """The text a web address part stands for; None when it is not one (a % without two hex digits, bytes that are no UTF-8)."""
    if re.search(r"%($|.$|[^0-9A-Fa-f]|.[^0-9A-Fa-f])", text):
        return None
    try:
        return urllib.parse.unquote(text, errors="strict")
    except UnicodeDecodeError:
        return None'''

_BASE64_DECODED = '''def base64_decoded(text):
    """The text that Base64 stands for; None when it is not Base64 of UTF-8 text."""
    try:
        return base64.b64decode(text, validate=True).decode()
    except (ValueError, UnicodeDecodeError):
        return None'''

_HEX_DECODED = '''def hex_decoded(text):
    """The text that hex digits stand for; None when they are not hex of UTF-8 text."""
    try:
        digits = "0" * (len(text) % 2) + text  # an odd count of digits reads as if a 0 stood first
        return bytes.fromhex(digits).decode() if " " not in text else None
    except (ValueError, UnicodeDecodeError):
        return None'''

_ENCODERS = {  # fn: (imports, helper, the function applied to each cell)
    "url": (("import urllib.parse",), None, 'lambda text: urllib.parse.quote(text, safe="")'),
    "unurl": (("import re", "import urllib.parse"), _URL_DECODED, "url_decoded"),
    "base64": (("import base64",), None, "lambda text: base64.b64encode(text.encode()).decode()"),
    "unbase64": (("import base64",), _BASE64_DECODED, "base64_decoded"),
    "hex": ((), None, "lambda text: text.encode().hex().upper()"),
    "unhex": ((), _HEX_DECODED, "hex_decoded"),
}


@emits("encode")
def _encode(p: dict, ctx: StepCtx, cell: Cell) -> str:
    columns = targets(p, ctx)
    imports, helper, call = _ENCODERS[_choice(p, "fn", tuple(ops_text._ENCODE), "url")]
    for line in imports:
        cell.need(line)
    if helper:
        cell.helper(helper)
    pairs = [(column, f'{_wrap(_text(column, cell))}.map({call}, na_action="ignore")', None) for column in columns]
    return outputs(p, ctx, cell, pairs, None)


_EDITS = '''def edits(a, b):
    """The fewest characters to add, drop or swap to get from text a to text b (Levenshtein)."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, start=1):
        before, row[0] = row[0], i
        for j, y in enumerate(b, start=1):
            before, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, before + (x != y))
    return row[-1]'''


@emits("similar")
def _similar(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ctx.col(p.get("col"))
    ops_text._similar(p, ctx)  # the engine's refusals
    cell.helper(_EDITS)
    cell.add(f"left = {_wrap(_text(column, cell))}.str.lower()  # capitals are ignored")
    if _choice(p, "against", ("column", "text"), "column") == "column":
        cell.add(f"right = {_wrap(_text(ctx.col(p.get('to')), cell))}.str.lower()")
    else:
        cell.add(f"right = pd.Series({q(p['text'].lower())}, index=df.index)")
    cell.add("pairs = zip(left, right)")
    how = _choice(p, "how", tuple(ops_text._SIMILAR), "edits")
    if how == "edits":
        value = "pd.Series([edits(a, b) if pd.notna(a) and pd.notna(b) else None for a, b in pairs], index=df.index)"
    else:  # 1 = the same, 0 = nothing in its place
        value = "pd.Series([1 - edits(a, b) / max(len(a), len(b)) if pd.notna(a) and pd.notna(b) else None for a, b in pairs], index=df.index)"
    return added(p, ctx, cell, value, f"{column['name']}_{ops_text._SIMILAR[how][0]}", column["name"], None)


_NUMBER_TEXT = '''def written(x, places, comma, before, after):
    """A number as text: rounded (a half away from zero), thousands marked, between before and after; -$5.00."""
    if pd.isna(x):
        return None
    if isinstance(x, int) and places == 0:
        text = f"{x:{comma}}"
    else:
        x = float(x)
        text = f"{math.copysign(math.floor(abs(x) * 10**places + 0.5) / 10**places, x):{comma}.{places}f}"
    if text.startswith("-"):
        return ("-" if any(digit in text for digit in "123456789") else "") + before + text[1:] + after
    return before + text + after'''


@emits("number_text")
def _number_text(p: dict, ctx: StepCtx, cell: Cell) -> str:
    columns = targets(p, ctx, number_column)
    places = whole(p, "places", "the number of places", 2, low=0)
    ops_text._number_text(p, ctx)  # the engine's refusals
    before, after = ops_text._around(p, "before"), ops_text._around(p, "after")
    comma = "," if p.get("thousands", True) else ""
    cell.need("import math")
    cell.helper(_NUMBER_TEXT)
    pairs = []
    for column in columns:
        x = col(column["name"])
        read = f"int(x)" if column["family"] == "int" and places == 0 else "x"
        call = f"written({read}, {places}, {q(comma)}, {q(before)}, {q(after)})"
        pairs.append((column, f'{x}.map(lambda x: {call}, na_action="ignore")', None))
    return outputs(p, ctx, cell, pairs, "text")


@emits("make_id")
def _make_id(p: dict, ctx: StepCtx, cell: Cell) -> str:
    cell.need("import hashlib")
    if _choice(p, "how", ("columns", "random"), "columns") == "columns":
        columns = ctx.columns if p.get("cols") is None else [ctx.col(name) for name in _strings(p["cols"], "column")]
        cell.add(f'cells = pd.concat([{", ".join(_wrap(_text(column, cell)) + ".fillna(" + q("") + ")" for column in columns)}], axis=1)')
        cell.add("# rows with the same values get the same id, in this table and in any other")
        value = 'pd.Series([hashlib.sha256("\\x1f".join(row).encode()).hexdigest() for row in cells.itertuples(index=False)], index=df.index)'
    else:
        cell.need("import uuid")
        cell.add("# made from the row's identity, so a row keeps its id every time the table is built")
        value = 'pd.Series([str(uuid.UUID(hashlib.md5(f"{rid}:id".encode()).hexdigest())) for rid in df.index], index=df.index)'
    return added(p, ctx, cell, value, "id", None, None)
