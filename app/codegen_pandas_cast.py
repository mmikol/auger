"""Cast type (the step set_types) as pandas (SPEC 33): text is read the way the import reads it
(app/typeparse.py), as small plain-Python readers written into the cell with the patterns of the
column's settings; columns of close kinds convert with astype, as DuckDB's cast does.

    numbers   read_number(text): the import's pattern of a number (signs, currencies, thousands
              marks, a decimal comma, (12) and 12- for negatives, 45%, 1.5K) - the same regular
              expressions app/typeparse.py builds, run by Python's re
    yes / no  the yes and no words of app/locale_words.py, written into the cell as two sets
    dates     each format of the column in turn (a regular expression, then datetime.strptime),
              month and day names of other languages read as English ones, a time zone after the
              time (Z, +02:00, the abbreviations of typeparse.zone_offsets, the column's own zones),
              a spreadsheet day number and a count since 1970 when the settings say so
"""

from __future__ import annotations

import re

from app import scripts, steps, typeparse
from app.codegen_pandas import Cell, NoPandas, _wrap, as_text, col, dtype, py, q
from app.codegen_pandas_values import _HALF_AWAY
from app.ops_base import StepCtx
from app.sqlutil import FAMILY_SQL, find_column

_IN = " " * 4


def _w() -> str:
    return f"[{typeparse.WHITE}]*"


def _words_line(spec: dict) -> str | None:
    """A pattern of the spec's blank words (any case, white space around), or None without words."""
    words = (spec.get("blanks") if isinstance(spec, dict) else None) or []
    cleaned = dict.fromkeys(str(word).strip(typeparse.WHITE).lower() for word in words)
    pattern = "|".join(re.escape(word) for word in cleaned if word)
    return f"{_w()}(?i:{pattern}){_w()}" if pattern else None


def _number_reader(spec: dict, name: str) -> str:
    """The source of `name(text)`: the number a text holds under the spec (typeparse._number_sql)."""
    tp = typeparse
    whole = spec["to"] == "int"
    clean, percent, multipliers, comma = (bool(spec.get(key)) for key in ("clean", "percent", "multipliers", "decimal_comma"))
    w = _w()
    doc = f'    """The {"whole number" if whole else "number"} a cell holds, as the import reads it; None when it is not written as one."""'
    plain = ["    text = plain_digits(text)  # digits of any script as 0-9"] if tp.reads_scripts(spec) else []
    if not (clean or percent or multipliers):
        pattern = "[+-]?[0-9]{1,18}" if whole else tp.number_pattern(decimal_comma=comma)
        marks = f"str.maketrans({q((',' if comma else '') + tp.ARABIC_DECIMAL)}, {q('..' if comma else '.')})"
        read = "int(found[1])" if whole else f"float(found[1].translate({marks})) + 0.0"
        return "\n".join([
            f"def {name}(text):", doc, *plain,
            f"    found = re.fullmatch({q(w + '(' + pattern + ')' + w)}, text)",
            f"    return None if found is None else {read}",
        ])  # fmt: skip
    money = tp._money(spec)
    if whole and not (percent or multipliers):
        digits = tp._body(True, comma, fraction=False)
        zeros = f"(?:[{',' if comma else '.'}{tp.ARABIC_DECIMAL}]0*)?"
        fits, body = tp._dressed(digits + zeros, money), digits
    else:
        body = tp._body(clean, comma) + (f"{tp._EXPONENT}?" if clean else "")
        fits = tp.number_pattern(clean=clean, percent=percent, multipliers=multipliers, decimal_comma=comma, money=money)
    if comma:  # thousands marks go; the decimal comma (and the Arabic decimal sign) becomes a point
        translate = f"str.maketrans({q(',' + tp.ARABIC_DECIMAL)}, {q('..')}, {q('.' + tp._SEPARATORS)})"
    else:
        translate = f"str.maketrans({q(tp.ARABIC_DECIMAL)}, {q('.')}, {q(',' + tp._SEPARATORS)})"
    lines = [
        f"def {name}(text):", doc, *plain,
        f"    written = {q(w + fits + w)}  # signs, currencies, thousands marks, (12) and 12- for -12: the import's rules",
        f"    digits = {q(body)}",
        "    if not re.fullmatch(written, text):",
        "        return None",
        "    found = re.search(digits, re.sub(r\"[^\\W\\d_]\\.\", \"\", text))  # a point after a letter (Rs.1,234) is no decimal point",
        f"    number = (\"-\" if re.search({q(tp._NEGATIVE)}, text) else \"\") + (found[0] if found else \"\").translate({translate})",
    ]  # fmt: skip
    if multipliers:
        after = f"(?:{tp._SPACE}?%)?" if percent else ""
        after += f"(?:{tp._SPACE}?{money})?{tp._SPACE}?[{tp._DASHES})]?" if clean else ""
        lines.append(f"    ending = re.search({q(tp._body(clean, comma) + '(' + tp._MULTIPLIER + '?)' + after + w + '$')}, text)")
        lines.append(f'    number += {{"": "", **{py(tp._POWERS)}}}.get(ending[1] if ending else "", "e9")  # 1.5K is 1.5e3')
    if percent:
        lines.append('    number += "e-2" if "%" in text else ""  # 45% is 0.45')
    lines += ["    try:", "        value = float(number) + 0.0", "    except ValueError:", "        return None"]
    if whole and not (percent or multipliers):
        lines[-4:] = ["    try:", "        return int(number)", "    except ValueError:", "        return None"]
        return "\n".join(lines)
    if whole:
        lines.append("    return int(value) if value == int(value) and abs(value) < 9.0e15 else None")
    else:
        lines.append("    return value")
    return "\n".join(lines)


def _bool_reader(name: str) -> str:
    w = _w()
    return "\n".join([
        f"def {name}(text):",
        '    """True or False for a yes or no word of any language (app/locale_words.py); None for anything else."""',
        f"    word = text.strip({q(typeparse.WHITE)})  # one word of letters, marks (हाँ, ใช่) and digits",
        '    if not 0 < len(word) <= 16 or not all(ch.isalnum() or unicodedata.category(ch)[0] == "M" for ch in word):',
        "        return None",
        "    word = unicodedata.normalize(\"NFC\", word).lower()",
        f"    return True if word in {py(sorted(typeparse.TRUE_WORDS))} else False if word in {py(sorted(typeparse.FALSE_WORDS))} else None",
    ])  # fmt: skip


def _date_reader(spec: dict, name: str, cell: Cell) -> str:
    """The source of `name(text)`: the date or date-time a text holds under the spec (typeparse._moment_sql)."""
    tp = typeparse
    as_date = spec["to"] == "date"
    months, days = tp._names(spec, "month_names", 12), tp._names(spec, "day_names", 7)
    formats = tp._formats(spec)
    w = _w()
    layouts = []
    for fmt in formats:
        plain, pattern, _, zone = tp._format(fmt)
        for letter in "gn":
            if f"%{letter}" in plain:
                raise NoPandas(f'The date format "{fmt}" has a part (%{letter}) Python cannot read.')
        python = re.sub(r"%-([dmHIMSyj])", r"%\1", tp.strptime_format(plain))  # Python reads 9 and 09 alike
        layouts.append((w + "(" + pattern + ")" + w, python, zone, any(f"%{part}" in plain for part in "bBaA"), tp.text_edits(plain)))
    zoned = any(layout[2] for layout in layouts)
    lines = [f"def {name}(text):", f'    """The {"date" if as_date else "date and time"} a cell holds, as the import reads it; None when it holds none."""']
    if tp.reads_scripts(spec):
        lines.append("    text = plain_digits(text)  # digits of any script as 0-9")
    if months or days:
        cell.need("import re")
        cell.need("import unicodedata")
        # one helper for every column of the cell; each reader passes its own column's names (finish 2026-11-18: a helper
        # holding the names was defined once per column under one name, so the last column's names won)
        cell.helper(_IN_ENGLISH.replace("SHORT_M", py(list(tp._MONTH_EN))).replace("SHORT_D", py(list(tp._DAY_EN))).replace("FULL_M", py(list(tp._MONTH_EN_FULL))).replace("FULL_D", py(list(tp._DAY_EN_FULL))))
        lines.append(f"    months, days = {py(months)}, {py(days)}  # the column's names: their number")
    if zoned:
        known = {**tp.zone_offsets(), **{key: value for key, value in (spec.get("zones") or {}).items() if type(value) is int}}
        named_zones = [key for key in (spec.get("zones") or {}) if isinstance(key, str) and "/" in key and tp.is_zone_name(key)]
        lines.append(f"    tail = re.search({q(tp._ZONE_TAIL)}, text)")
        lines.append('    tail = tail[1] if tail else ""  # a time zone written after the time')
        lines.append("    bare = text[: len(text) - len(tail)]")
        lines.append(f"    zone = tail.strip({q(tp.WHITE)})")
        lines.append(f"    offsets = {py(dict(sorted(known.items())))}  # minutes east of UTC")
    for pattern, python, zone, has_names, edits in layouts:
        source = "bare" if zone else "text"
        if has_names and (months or days):
            source = f"in_english({source}, months, days, {'%B' in python}, {'%A' in python})"
        lines.append(f"    found = re.fullmatch({q(pattern)}, {source})")
        lines.append("    if found:")
        written = "found[1]"
        for found, put in edits:  # a day name in brackets goes; an ordinal day (1st, 1er) loses its ending
            written = f"re.sub({q(found)}, {q(put)}, {written})"
        if tp.is_week(python) and "%u" not in python:  # a week alone is its Monday
            written, python = f"{written} + {q(' 1')}", python + " %u"
        lines.append("        try:")
        lines.append(f"            moment = datetime.datetime.strptime({written}, {q(python)})")
        lines.append("        except ValueError:")
        lines.append("            moment = None  # a day that does not exist")
        if zone:
            lines.append("        if moment is not None and zone:")
            lines.append("            moment = in_utc(moment, zone, offsets)")
        lines.append("        if moment is not None:")
        lines.append(f"            return moment{'.date()' if as_date else ''}")
    if spec.get("excel_serial"):
        lines.append(f"    serial = re.fullmatch({q(w + '([0-9]{1,6}(?:[.][0-9]*)?)' + w)}, text)")
        lines.append(f"    if serial and {tp.SERIAL_FIRST} <= float(serial[1]) < {tp.SERIAL_END}:  # a spreadsheet day number")
        if as_date:
            lines.append("        return datetime.date(1899, 12, 30) + datetime.timedelta(days=math.floor(float(serial[1])))")
        else:
            cell.helper(_HALF_AWAY)
            lines.append("        return datetime.datetime(1899, 12, 30) + datetime.timedelta(seconds=int(round_half_away(float(serial[1]) * 86400)))")
        cell.need("import math")
    if spec.get("unix") is not None:
        per = tp.UNIX[spec["unix"]]
        lines.append(f"    count = re.fullmatch({q(w + '([-+]?[0-9]{1,15}(?:[.][0-9]*)?)' + w)}, text)")
        lines.append(f"    if count and {tp.UNIX_FIRST} <= float(count[1]) * {per} < {tp.UNIX_END}:  # milliseconds since 1970, UTC")
        cell.helper(_HALF_AWAY)
        moment = f"datetime.datetime(1970, 1, 1) + datetime.timedelta(milliseconds=int(round_half_away(float(count[1]) * {per})))"
        lines.append(f"        return {moment}{'.date()' if as_date else ''}")
    lines.append("    return None")
    if zoned:
        cell.helper(_IN_UTC.replace("NAMED", py(named_zones)))
        if named_zones:
            cell.need("import zoneinfo")
    return "\n".join(lines)


_IN_ENGLISH = '''def in_english(text, months, days, full_months, full_days):
    """The text with a column's month and day names ({name: number}) written in English, as %b %B %a %A read them."""
    month_names, day_names = (FULL_M if full_months else SHORT_M), (FULL_D if full_days else SHORT_D)
    english = {**{word: day_names[n - 1] for word, n in days.items()}, **{word: month_names[n - 1] for word, n in months.items()}}
    letter = lambda ch: ch.isalpha() or unicodedata.category(ch)[0] == "M"  # vowel signs (मार्च, มีนาคม) belong to the word
    phrase = lambda word: not any(ch.isdigit() for ch in word) and any(not letter(ch) for ch in word.removesuffix("."))
    text = unicodedata.normalize("NFC", text)
    for word in sorted((word for word in english if phrase(word)), key=lambda word: (-len(word), word)):
        found, out, at, used = re.compile(re.escape(word), re.IGNORECASE), "", 0, 0  # tháng ba, ม.ค.: one name of several parts
        start = 0
        while (match := found.search(text, start)) is not None:
            begin, end = match.span()
            start = begin + 1
            if (begin == 0 or begin - 1 >= used and not letter(text[begin - 1])) and (end == len(text) or not letter(text[end])):
                out, at = out + text[at:begin] + english[word], end
                used = start = min(end + 1, len(text))  # the character after a name stands before no other one
        text = out + text[at:]
    english |= {word + ".": name for word, name in english.items() if not word.endswith(".") and not phrase(word)}
    parts, word = [], ""
    for ch in text + "\\0":  # words of letters and marks, with a point after them, and what lies between
        if letter(ch):
            word += ch
            continue
        if word and ch == "." and word.lower() + "." in english:
            parts.append(english[word.lower() + "."])
            word = ""
            continue
        if word:
            parts.append(english.get(word.lower(), word))
            word = ""
        parts.append(ch)
    return "".join(parts)[:-1]'''


_IN_UTC = '''def in_utc(moment, zone, offsets):
    """The clock time `moment`, written in `zone`, as UTC clock time; as written when the zone has no one meaning."""
    if moment.tzinfo is not None:
        return moment.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    if zone.upper() == "Z":
        return moment
    number = re.fullmatch(r"([+-])([0-9]{2}):?([0-9]{2})?", zone)
    if number:
        minutes = (int(number[2]) * 60 + int(number[3] or 0)) * (-1 if number[1] == "-" else 1)
    elif zone in NAMED:
        return moment.replace(tzinfo=zoneinfo.ZoneInfo(zone)).astimezone(datetime.timezone.utc).replace(tzinfo=None)
    else:
        minutes = offsets.get(zone, 0)
    return moment - datetime.timedelta(minutes=minutes)'''


def set_types(p: dict, ctx: StepCtx, cell: Cell) -> str:
    changes = steps._type_changes(p, ctx)  # the engine's refusals
    readers: dict[str, str] = {}
    for name, spec in (p.get("columns") or {}).items():
        column = find_column(ctx.columns, name)
        if column is None or column["name"] not in changes:
            continue
        spec = typeparse._spec(spec)
        to, family = spec["to"], column["family"]
        ref = col(column["name"])
        words = _words_line(spec)
        if to != "text" and family == to:
            continue  # the column has that type already
        if any(family in group and to in group for group in steps._CAST_GROUPS):
            cell.add(f"{ref} = {_close(column, to, cell)}")
            continue
        text = ref if family == "text" else as_text(column, cell)
        if to == "text":
            value = text.removesuffix('.astype("string[pyarrow]")')
        else:
            source = _number_reader(spec, "{}") if to in ("int", "decimal") else _bool_reader("{}") if to == "bool" else None
            if source is None:
                cell.need("import datetime")
                source = _date_reader(spec, "{}", cell)
            if "re." in source:
                cell.need("import re")
            if "unicodedata." in source or "plain_digits(" in source:
                cell.need("import unicodedata")
            if "plain_digits(" in source:  # digits of any script as 0-9 (app/scripts.py)
                cell.helper(scripts.PLAIN_PY)
            kind = {"int": "number", "decimal": "number", "bool": "yes_no", "date": "date", "datetime": "date"}[to]
            reader = readers.get(source)
            if reader is None:
                reader = f"read_{kind}" if f"read_{kind}" not in readers.values() else f"read_{kind}_{len(readers) + 1}"
                readers[source] = reader
                cell.helper(source.replace("def {}(", f"def {reader}(", 1))
            value = f'{_wrap(text)}.map({reader}, na_action="ignore")'
        if words:
            cell.need("import re")
            blank = f'{_wrap(text)}.str.fullmatch({q(words)}).fillna(False)'
            value = f"{_wrap(value)}.mask({blank})  # the column's blank words"
            value, said = value.split("  #", 1)
            cell.add(f"#{said}")
        cell.add(f"{ref} = {_wrap(value)}.astype({dtype(FAMILY_SQL[to])})")
    return "df"


def _close(column: dict, to: str, cell: Cell) -> str:
    """A column converted to a close kind the way DuckDB casts it: numbers and yes / no, dates and date-times."""
    ref = col(column["name"])
    family, wanted = column["family"], dtype(FAMILY_SQL[to])
    if to == "bool":
        return f"{ref}.ne(0).astype({wanted})  # 0 is no, any other number yes"
    if to == "int" and family == "decimal" and not column["type"].startswith("DECIMAL"):
        return f"{ref}.round().astype({wanted})  # a half goes to the even number, as the cast of a DOUBLE does"
    if to == "int" and family == "decimal":
        cell.need("import numpy as np")
        cell.helper(_HALF_AWAY)
        return f"round_half_away({ref}).astype({wanted})  # a half goes away from zero"
    if to == "date" and family == "datetime":
        return f"{ref}.dt.date.astype({wanted})"
    return f"{ref}.astype({wanted})"

