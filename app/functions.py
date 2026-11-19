"""What can be typed in a formula (SPEC 19.3, 19.6): the list of functions the formula box offers,
and the formulas a user saves under a name with arguments.

    BUILTIN                              the functions, each (group, words, name, insert, example, result)
    listing(recipe=None) -> [{"name", "words", "insert", "example", "result", "group"}]
                                         `words` is what it does in plain words, `name` DuckDB's own
                                         name (or the operator), `insert` what the box pastes in - with
                                         the words text, value, other, whole, category, day, moment,
                                         items, items2, pairs, record, json where a column goes -,
                                         `example` the same on typed-in values and `result` what that
                                         gives. With a recipe, its saved formulas follow under the
                                         group "Saved", each also with "args", "expr" and "note"
    GROUPS                               the groups, in the order the box shows them

Saved formulas: recipe["functions"] = {name: {"args": [name...], "expr": SQL, "note": text}}.
Each lives in the case's database as a macro of that name (`sync`), so a formula calls it like any
function: margin(price, cost). A macro made for one cursor is not seen by the others on DuckDB
1.5, so they are kept in the database itself and brought in line with the recipe before
anything is planned. The body may use named values ({name}, app/values.py) and other saved
formulas, and nothing of a table: it works on its arguments only.

    set_function(case, name, args, expr, note="")   add or change one; the body is checked like any formula
                                                    and must work as a function (one undo step)
    delete_function(case, name)                     refused while a table uses it
    definitions(recipe) -> {name: (args, body with the values written in)}
    used(recipe, params, steps) -> {name: [args, body]}   the saved formulas that the SQL typed there calls,
                                                    and the ones those call: part of the table's hash
    sync(case, cur, recipe, strict=None)            the database's macros made to say what the recipe says;
                                                    with `strict` = a name, UserError when that one cannot be made
"""

from __future__ import annotations

import re
from typing import Any

import duckdb

from app import values
from app.case import Case
from app.config import limit_said, limits
from app.errors import NotFound, UserError
from app.sqlutil import check_expression, db_error, qi, shorten

GROUPS = ("Text", "Number", "Date and time", "Logic", "Convert", "Pattern", "List", "Record", "Id", "Across rows", "Position", "Saved")
SAVED = "Saved"
ARGS_MAX = limits.FORMULA_ARGS  # AUGER_FORMULA_ARGS
NAME_MAX = limits.NAME_VALUE_CHARS  # AUGER_NAME_VALUE_CHARS
_NAME = re.compile(r"[a-z_][a-z0-9_]*")
_CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_MEMO = "macros"  # case.memo: {name: (args, body)} as the database holds them

_TITLE = "array_to_string(list_transform(str_split(lower({0}), ' '), lambda w: upper(left(w, 1)) || substr(w, 2)), ' ')"
_IP = r"regexp_full_match({0}, '((25[0-5]|2[0-4]\d|1?\d?\d)\.){{3}}(25[0-5]|2[0-4]\d|1?\d?\d)')"
_NEXT_MONDAY = "{0} + CAST((7 + 1 - isodow({0})) % 7 + CASE WHEN isodow({0}) = 1 THEN 7 ELSE 0 END AS INTEGER)"
_QUARTER_END = "CAST(date_trunc('quarter', {0}) + INTERVAL 3 MONTH - INTERVAL 1 DAY AS DATE)"
_MAP_DROP = "map_from_entries(list_filter(map_entries({0}), lambda e: e.key <> 'a'))"
_MAP_DOUBLE = "map_from_entries(list_transform(map_entries({0}), lambda e: {{'key': e.key, 'value': e.value * 2}}))"
_AB = "map(['a', 'b'], [1, 2])"
_D, _T = "DATE '2026-03-15'", "TIMESTAMP '2026-03-15 14:30:00'"

# (group, words, name, insert, example, result). Every insert and every example is run by
# tests/verification/parity/test_beyond_functions.py, which also checks each result.
BUILTIN: tuple[tuple[str, str, str, str, str, str], ...] = (
    # ---- text
    ("Text", "Swap characters", "translate", "translate(text, 'lo', '01')", "translate('hello', 'lo', '01')", "he001"),
    ("Text", "Cut into chunks", "regexp_extract_all", "regexp_extract_all(text, '.{1,4}')", "regexp_extract_all('abcdefghij', '.{1,4}')", "[abcd, efgh, ij]"),
    ("Text", "Tidy spaces", "regexp_replace", r"nullif(regexp_replace(trim(text), '\s+', ' ', 'g'), '')", r"nullif(regexp_replace(trim('  a   b '), '\s+', ' ', 'g'), '')", "a b"),
    ("Text", "Join texts", "concat_ws", "concat_ws(' ', text, text)", "concat_ws('-', 'a', 'b')", "a-b"),
    ("Text", "Join", "||", "text || text", "'a' || 'b'", "ab"),
    ("Text", "Edits apart", "levenshtein", "levenshtein(text, 'hello')", "levenshtein('kitten', 'sitting')", "3"),
    ("Text", "Ends with", "ends_with", "ends_with(text, 'ld')", "ends_with('world', 'ld')", "true"),
    ("Text", "Number as text", "format", "format('{:,.2f}', value)", "format('{:,.2f}', 1234.5)", "1,234.50"),
    ("Text", "Fill in a text", "format", "format('{} is {}', text, value)", "format('{} is {}', 'x', 2)", "x is 2"),
    ("Text", "First characters", "left", "left(text, 3)", "left('hello', 3)", "hel"),
    ("Text", "Last characters", "right", "right(text, 3)", "right('hello', 3)", "llo"),
    ("Text", "Pad on the left", "lpad", "lpad(text, 15, '0')", "lpad('42', 5, '0')", "00042"),
    ("Text", "Pad on the right", "rpad", "rpad(text, 15, '0')", "rpad('42', 5, '0')", "42000"),
    ("Text", "Length", "length", "length(text)", "length('hello')", "5"),
    ("Text", "Lower case", "lower", "lower(text)", "lower('HeLLo')", "hello"),
    ("Text", "Upper case", "upper", "upper(text)", "upper('hello')", "HELLO"),
    ("Text", "Sentence case", "upper", "upper(left(text, 1)) || lower(substr(text, 2))", "upper(left('hELLO', 1)) || lower(substr('hELLO', 2))", "Hello"),
    ("Text", "Title case", "list_transform", _TITLE.format("text"), _TITLE.format("'hello world'"), "Hello World"),
    ("Text", "Blank if empty", "nullif", "nullif(trim(text), '')", "nullif(trim('  '), '')", "blank"),
    ("Text", "How alike", "jaro_winkler_similarity", "jaro_winkler_similarity(text, 'hello')", "jaro_winkler_similarity('hello', 'hello')", "1"),
    ("Text", "Split into a list", "str_split", "str_split(text, ' ')", "str_split('a b c', ' ')", "[a, b, c]"),
    ("Text", "Starts with", "starts_with", "starts_with(text, 'He')", "starts_with('hello', 'he')", "true"),
    ("Text", "Contains", "contains", "contains(text, 'lo')", "contains('hello', 'lo')", "true"),
    ("Text", "Text before", "split_part", "split_part(text, ' ', 1)", "split_part('a b', ' ', 1)", "a"),
    ("Text", "Text after", "substr", "nullif(substr(text, instr(text, ' ') + length(' ')), text)", "nullif(substr('a b', instr('a b', ' ') + length(' ')), 'a b')", "b"),
    ("Text", "Part of a text", "substr", "substr(text, 2, 3)", "substr('hello', 2, 3)", "ell"),
    ("Text", "Where a text is", "instr", "instr(text, 'lo')", "instr('hello', 'lo')", "4"),
    ("Text", "Replace", "replace", "replace(text, 'a', 'b')", "replace('banana', 'a', 'o')", "bonono"),
    ("Text", "Repeat a text", "repeat", "repeat(text, 2)", "repeat('ab', 2)", "abab"),
    ("Text", "Backwards", "reverse", "reverse(text)", "reverse('abc')", "cba"),
    ("Text", "Trim spaces", "trim", "trim(text)", "trim('  hi ')", "hi"),
    ("Text", "Plain letters", "strip_accents", "strip_accents(text)", "strip_accents('café')", "cafe"),
    ("Text", "One form of letters", "nfc_normalize", "nfc_normalize(text)", "nfc_normalize('abc')", "abc"),
    ("Text", "Read a web address", "url_decode", "url_decode(text)", "url_decode('a%20b')", "a b"),
    ("Text", "Write for a web address", "url_encode", "url_encode(text)", "url_encode('a b')", "a%20b"),
    ("Text", "Version parts", "regexp_extract", r"regexp_extract(text, '^(\d+)\.(\d+)\.(\d+)', ['major', 'minor', 'patch'])", r"regexp_extract('1.2.3', '^(\d+)\.(\d+)\.(\d+)', ['major', 'minor', 'patch'])", "{major: 1, minor: 2, patch: 3}"),
    ("Text", "Is an IP address", "regexp_full_match", _IP.format("text"), _IP.format("'192.168.1.1'"), "true"),
    # ---- numbers
    ("Number", "Add", "+", "value + other", "2 + 3", "5"),
    ("Number", "Subtract", "-", "value - other", "5 - 3", "2"),
    ("Number", "Multiply", "*", "value * other", "2 * 3", "6"),
    ("Number", "Divide", "/", "value / nullif(other, 0)", "7 / nullif(2, 0)", "3.5"),
    ("Number", "Divide, whole", "//", "whole // 2", "7 // 2", "3"),
    ("Number", "Remainder", "%", "whole % 3", "7 % 3", "1"),
    ("Number", "Remainder, never negative", "%", "((whole % 3) + 3) % 3", "((-7 % 3) + 3) % 3", "2"),
    ("Number", "Negative", "-", "-value", "-(3)", "-3"),
    ("Number", "Absolute value", "abs", "abs(value)", "abs(-3)", "3"),
    ("Number", "Round", "round", "round(value, 1)", "round(3.14159, 2)", "3.14"),
    ("Number", "Round up", "ceil", "ceil(value)", "ceil(2.1)", "3"),
    ("Number", "Round down", "floor", "floor(value)", "floor(2.9)", "2"),
    ("Number", "Largest of", "greatest", "greatest(value, other)", "greatest(2, 5)", "5"),
    ("Number", "Smallest of", "least", "least(value, other)", "least(2, 5)", "2"),
    ("Number", "Power", "pow", "pow(value, 2)", "pow(3, 2)", "9"),
    ("Number", "Square root", "sqrt", "sqrt(value)", "sqrt(16)", "4"),
    ("Number", "e to the power", "exp", "exp(value)", "exp(0)", "1"),
    ("Number", "Natural logarithm", "ln", "ln(value)", "ln(1)", "0"),
    ("Number", "Logarithm, base 10", "log10", "log10(value)", "log10(1000)", "3"),
    ("Number", "Logarithm, any base", "log", "log(2, value)", "log(2, 8)", "3"),
    ("Number", "Is not a number", "isnan", "isnan(value)", "isnan(sqrt(4))", "false"),
    ("Number", "Sine", "sin", "sin(value)", "sin(0)", "0"),
    ("Number", "Cosine", "cos", "cos(value)", "cos(0)", "1"),
    ("Number", "Tangent", "tan", "tan(value)", "tan(0)", "0"),
    ("Number", "Secant", "cos", "1 / cos(value)", "1 / cos(0)", "1"),
    ("Number", "Arc sine", "asin", "asin(value)", "asin(0)", "0"),
    ("Number", "Arc cosine", "acos", "acos(value)", "acos(1)", "0"),
    ("Number", "Arc tangent", "atan", "atan(value)", "atan(0)", "0"),
    ("Number", "Arc tangent of two", "atan2", "atan2(value, other)", "atan2(0, 1)", "0"),
    ("Number", "Hyperbolic sine", "sinh", "sinh(value)", "sinh(0)", "0"),
    ("Number", "Hyperbolic cosine", "cosh", "cosh(value)", "cosh(0)", "1"),
    ("Number", "Hyperbolic tangent", "tanh", "tanh(value)", "tanh(0)", "0"),
    ("Number", "Radians to degrees", "degrees", "degrees(value)", "degrees(pi())", "180"),
    ("Number", "Degrees to radians", "radians", "radians(value)", "radians(180) = pi()", "true"),
    ("Number", "Shift bits left", "<<", "whole << 2", "1 << 2", "4"),
    ("Number", "Shift bits right", ">>", "whole >> 1", "8 >> 1", "4"),
    ("Number", "Bits in both", "&", "whole & 3", "6 & 3", "2"),
    ("Number", "Bits in either", "|", "whole | 8", "1 | 8", "9"),
    ("Number", "Bits in one only", "xor", "xor(whole, 5)", "xor(6, 5)", "3"),
    ("Number", "Flip bits", "~", "~whole", "~5", "-6"),
    ("Number", "Random number", "random", "random()", "random() < 1", "true"),
    ("Number", "Random whole number", "random", "CAST(floor(random() * 100) AS BIGINT)", "CAST(floor(random() * 100) AS BIGINT) < 100", "true"),
    ("Number", "Random, bell shaped", "random", "sqrt(-2 * ln(random())) * cos(2 * pi() * random())", "sqrt(-2 * ln(random())) * cos(2 * pi() * random()) < 100", "true"),
    ("Number", "Miles to km", "*", "value * 1.609344", "10 * 1.609344", "16.09344"),
    ("Number", "Pounds to kg", "*", "value * 0.45359237", "100 * 0.45359237", "45.359237"),
    ("Number", "Minutes to hours", "/", "value / 60.0", "90 / 60.0", "1.5"),
    # ---- dates
    ("Date and time", "Add days", "+", "CAST(day + INTERVAL 3 DAY AS DATE)", f"CAST({_D} + INTERVAL 3 DAY AS DATE)", "2026-03-18"),
    ("Date and time", "Subtract months", "-", "CAST(day - INTERVAL 1 MONTH AS DATE)", f"CAST({_D} - INTERVAL 1 MONTH AS DATE)", "2026-02-15"),
    ("Date and time", "Add minutes", "+", "moment + INTERVAL 90 MINUTE", f"{_T} + INTERVAL 90 MINUTE", "2026-03-15 16:00:00"),
    ("Date and time", "Subtract hours", "-", "moment - INTERVAL 2 HOUR", f"{_T} - INTERVAL 2 HOUR", "2026-03-15 12:30:00"),
    ("Date and time", "Time between", "date_diff", "date_diff('hour', moment, moment + INTERVAL 5 HOUR)", "date_diff('day', DATE '2026-03-01', DATE '2026-03-15')", "14"),
    ("Date and time", "Change time zone", "timezone", "CAST(timezone('America/New_York', timezone('Europe/Paris', moment)) AS TIMESTAMP)", f"CAST(timezone('America/New_York', timezone('Europe/Paris', {_T})) AS TIMESTAMP)", "2026-03-15 09:30:00"),
    ("Date and time", "From UTC", "timezone", "CAST(timezone('America/New_York', timezone('UTC', moment)) AS TIMESTAMP)", f"CAST(timezone('America/New_York', timezone('UTC', {_T})) AS TIMESTAMP)", "2026-03-15 10:30:00"),
    ("Date and time", "To UTC", "timezone", "CAST(timezone('UTC', timezone('America/New_York', moment)) AS TIMESTAMP)", f"CAST(timezone('UTC', timezone('America/New_York', {_T})) AS TIMESTAMP)", "2026-03-15 18:30:00"),
    ("Date and time", "Text to date", "try_strptime", "CAST(try_strptime(text, '%d/%m/%Y') AS DATE)", "CAST(try_strptime('15/03/2026', '%d/%m/%Y') AS DATE)", "2026-03-15"),
    ("Date and time", "Text to date and time", "try_strptime", "try_strptime(text, '%d/%m/%Y %H:%M')", "try_strptime('15/03/2026 14:30', '%d/%m/%Y %H:%M')", "2026-03-15 14:30:00"),
    ("Date and time", "Today", "current_date", "current_date", "current_date IS NOT NULL", "true"),
    ("Date and time", "Now", "current_localtimestamp", "current_localtimestamp()", "current_localtimestamp() IS NOT NULL", "true"),
    ("Date and time", "List of days", "generate_series", "generate_series(day, day + INTERVAL 5 DAY, INTERVAL 1 DAY)", "len(generate_series(DATE '2026-03-01', DATE '2026-03-05', INTERVAL 1 DAY))", "5"),
    ("Date and time", "Milliseconds to date", "epoch_ms", "CAST(epoch_ms(whole) AS DATE)", "CAST(epoch_ms(1700000000000) AS DATE)", "2023-11-14"),
    ("Date and time", "Milliseconds to date and time", "epoch_ms", "epoch_ms(whole)", "epoch_ms(1700000000000)", "2023-11-14 22:13:20"),
    ("Date and time", "Seconds to date and time", "epoch_ms", "epoch_ms(CAST(whole AS BIGINT) * 1000)", "epoch_ms(CAST(1700000000 AS BIGINT) * 1000)", "2023-11-14 22:13:20"),
    ("Date and time", "Date and time to milliseconds", "epoch_ms", "epoch_ms(moment)", "epoch_ms(TIMESTAMP '2023-11-14 22:13:20')", "1700000000000"),
    ("Date and time", "Date and time to seconds", "epoch", "epoch(moment)", "epoch(TIMESTAMP '2023-11-14 22:13:20')", "1700000000"),
    ("Date and time", "Part of a date", "date_part", "date_part('dayofyear', day)", "date_part('month', DATE '2026-03-15')", "3"),
    ("Date and time", "Hour of the day", "date_part", "date_part('hour', moment)", f"date_part('hour', {_T})", "14"),
    ("Date and time", "Name of the day", "dayname", "dayname(day)", f"dayname({_D})", "Sunday"),
    ("Date and time", "Date as text", "strftime", "strftime(day, '%d %b %Y')", f"strftime({_D}, '%d %b %Y')", "15 Mar 2026"),
    ("Date and time", "Date and time as text", "strftime", "strftime(moment, '%Y-%m-%d %H:%M')", f"strftime({_T}, '%Y-%m-%d %H:%M')", "2026-03-15 14:30"),
    ("Date and time", "Start of month", "date_trunc", "CAST(date_trunc('month', day) AS DATE)", f"CAST(date_trunc('month', {_D}) AS DATE)", "2026-03-01"),
    ("Date and time", "Start of hour", "date_trunc", "date_trunc('hour', moment)", f"date_trunc('hour', {_T})", "2026-03-15 14:00:00"),
    ("Date and time", "Every 15 minutes", "time_bucket", "time_bucket(INTERVAL 15 MINUTE, moment)", "time_bucket(INTERVAL 15 MINUTE, TIMESTAMP '2026-03-15 14:40:00')", "2026-03-15 14:30:00"),
    ("Date and time", "End of month", "last_day", "last_day(day)", "last_day(DATE '2026-02-10')", "2026-02-28"),
    ("Date and time", "End of quarter", "date_trunc", _QUARTER_END.format("day"), _QUARTER_END.format("DATE '2026-02-10'"), "2026-03-31"),
    ("Date and time", "Next Monday", "isodow", _NEXT_MONDAY.format("day"), _NEXT_MONDAY.format(_D), "2026-03-16"),
    # ---- logic
    ("Logic", "If", "if", "if(value > 1, 'yes', 'no')", "if(2 > 1, 'yes', 'no')", "yes"),
    ("Logic", "If, several", "CASE", "CASE WHEN value > 5 THEN 'high' WHEN value > 2 THEN 'mid' ELSE 'low' END", "CASE WHEN 3 > 5 THEN 'high' WHEN 3 > 2 THEN 'mid' ELSE 'low' END", "mid"),
    ("Logic", "And", "AND", "value > 1 AND other > 1", "2 > 1 AND 3 > 1", "true"),
    ("Logic", "Or", "OR", "value > 1 OR other > 1", "2 > 3 OR 3 > 1", "true"),
    ("Logic", "Not", "NOT", "NOT (value > 1)", "NOT (2 > 1)", "false"),
    ("Logic", "Same, blanks too", "IS NOT DISTINCT FROM", "value IS NOT DISTINCT FROM other", "NULL IS NOT DISTINCT FROM NULL", "true"),
    ("Logic", "Greater than", ">", "value > other", "3 > 2", "true"),
    ("Logic", "At least", ">=", "value >= other", "2 >= 2", "true"),
    ("Logic", "Less than", "<", "value < other", "3 < 2", "false"),
    ("Logic", "At most", "<=", "value <= other", "2 <= 2", "true"),
    ("Logic", "Is one of", "IN", "text IN ('a', 'b')", "'a' IN ('a', 'b')", "true"),
    ("Logic", "Is between", "BETWEEN", "value BETWEEN 1 AND 10", "5 BETWEEN 1 AND 10", "true"),
    ("Logic", "Is blank", "IS NULL", "text IS NULL", "NULL IS NULL", "true"),
    ("Logic", "Is filled", "IS NOT NULL", "text IS NOT NULL", "'a' IS NOT NULL", "true"),
    ("Logic", "First filled", "coalesce", "coalesce(value, other, 0)", "coalesce(NULL, 4, 0)", "4"),
    ("Logic", "Blank", "NULL", "NULL", "NULL", "blank"),
    # ---- conversions
    ("Convert", "Change type", "TRY_CAST", "TRY_CAST(text AS INTEGER)", "TRY_CAST('42' AS INTEGER)", "42"),
    ("Convert", "Number to text", "CAST", "CAST(value AS VARCHAR)", "CAST(12 AS VARCHAR)", "12"),
    ("Convert", "To base 64", "to_base64", "to_base64(encode(text))", "to_base64(encode('hi'))", "aGk="),
    ("Convert", "From base 64", "from_base64", "decode(from_base64(text))", "decode(from_base64('aGk='))", "hi"),
    ("Convert", "To hexadecimal", "hex", "hex(whole)", "hex(255)", "FF"),
    ("Convert", "From hexadecimal", "CAST", "CAST('0x' || text AS BIGINT)", "CAST('0x' || 'ff' AS BIGINT)", "255"),
    ("Convert", "Hexadecimal to text", "unhex", "decode(unhex(text))", "decode(unhex('6869'))", "hi"),
    ("Convert", "To octal", "to_base", "to_base(abs(whole), 8)", "to_base(8, 8)", "10"),
    ("Convert", "To binary", "to_base", "to_base(abs(whole), 2)", "to_base(5, 2)", "101"),
    ("Convert", "To JSON", "to_json", "to_json({'a': value, 'b': text})", "to_json({'a': 1, 'b': 'x'})", '{"a":1,"b":"x"}'),
    # ---- patterns
    ("Pattern", "Find by pattern", "regexp_extract", r"regexp_extract(text, '([A-Z])(\w+)', 2)", r"regexp_extract('Hello', '([A-Z])(\w+)', 2)", "ello"),
    ("Pattern", "Every match", "regexp_extract_all", "regexp_extract_all(text, '[aeiou]')", "regexp_extract_all('banana', 'an')", "[an, an]"),
    ("Pattern", "Has pattern", "regexp_matches", "regexp_matches(text, 'W.r')", "regexp_matches('World', 'W.r')", "true"),
    ("Pattern", "Is pattern", "regexp_full_match", "regexp_full_match(text, '[A-Za-z ]+')", "regexp_full_match('abc', '[a-z]+')", "true"),
    ("Pattern", "Where the pattern is", "regexp_extract", "nullif(instr(text, regexp_extract(text, 'W.r')), 0)", "nullif(instr('Hello World', regexp_extract('Hello World', 'W.r')), 0)", "7"),
    ("Pattern", "Replace by pattern", "regexp_replace", r"regexp_replace(text, '\s+', '_', 'g')", r"regexp_replace('a  b c', '\s+', '_', 'g')", "a_b_c"),
    # ---- lists
    ("List", "Make a list", "[ ]", "[value, other]", "[1, 2]", "[1, 2]"),
    ("List", "Empty list", "[ ]", "CAST([] AS DOUBLE[])", "len(CAST([] AS DOUBLE[]))", "0"),
    ("List", "Item of a list", "[ ]", "items[1]", "[7, 8, 9][1]", "7"),
    ("List", "Length of a list", "len", "len(items)", "len([3, 1, 2])", "3"),
    ("List", "Add an item", "list_append", "list_append(items, 9)", "list_append([1, 2], 9)", "[1, 2, 9]"),
    ("List", "Join lists", "list_concat", "list_concat(items, items2)", "list_concat([1], [2, 3])", "[1, 2, 3]"),
    ("List", "List has", "list_contains", "list_contains(items, 2)", "list_contains([1, 2], 2)", "true"),
    ("List", "List has a blank", "list_count", "list_count(items) < len(items)", "list_count([1, NULL]) < len([1, NULL])", "true"),
    ("List", "Items not in another", "list_filter", "list_filter(items, lambda v: NOT list_contains(items2, v))", "list_filter([1, 2, 3], lambda v: NOT list_contains([2], v))", "[1, 3]"),
    ("List", "Different items", "list_distinct", "list_distinct(items)", "len(list_distinct([1, 1, 2]))", "2"),
    ("List", "No repeats in a list", "list_distinct", "len(list_distinct(items)) = list_count(items)", "len(list_distinct([1, 2])) = list_count([1, 2])", "true"),
    ("List", "Flatten lists", "flatten", "flatten([items, items2])", "flatten([[1], [2, 3]])", "[1, 2, 3]"),
    ("List", "Items in both", "list_intersect", "list_intersect(items, items2)", "list_intersect([1, 2, 3], [2])", "[2]"),
    ("List", "Items in either", "list_distinct", "list_distinct(list_concat(items, items2))", "len(list_distinct(list_concat([1, 2], [2, 3])))", "3"),
    ("List", "Lists share an item", "list_has_any", "list_has_any(items, items2)", "list_has_any([1, 2], [2, 9])", "true"),
    ("List", "Largest item", "list_max", "list_max(items)", "list_max([3, 1, 2])", "3"),
    ("List", "Smallest item", "list_min", "list_min(items)", "list_min([3, 1, 2])", "1"),
    ("List", "Total of a list", "list_sum", "list_sum(items)", "list_sum([3, 1, 2])", "6"),
    ("List", "Place in a list", "list_position", "list_position(items, 2)", "list_position([3, 1, 2], 2)", "3"),
    ("List", "Remove an item", "list_filter", "list_filter(items, lambda v: v <> 2)", "list_filter([3, 1, 2], lambda v: v <> 2)", "[3, 1]"),
    ("List", "Repeat", "list_transform", "list_transform(range(3), lambda n: text)", "list_transform(range(3), lambda n: 'a')", "[a, a, a]"),
    ("List", "Reverse a list", "list_reverse", "list_reverse(items)", "list_reverse([3, 1, 2])", "[2, 1, 3]"),
    ("List", "Sort a list", "list_sort", "list_sort(items)", "list_sort([3, 1, 2])", "[1, 2, 3]"),
    ("List", "Pair up lists", "list_zip", "list_zip(items, items2)", "len(list_zip([1, 2], [3, 4]))", "2"),
    ("List", "Part of a list", "list_slice", "list_slice(items, 1, 2)", "list_slice([3, 1, 2], 1, 2)", "[3, 1]"),
    ("List", "Numbers in a row", "range", "range(1, 6)", "range(1, 6)", "[1, 2, 3, 4, 5]"),
    ("List", "List to text", "array_to_string", "array_to_string(items, ', ')", "array_to_string([1, 2], ', ')", "1, 2"),
    ("List", "Keep items", "list_filter", "list_filter(items, lambda v: v > 1)", "list_filter([3, 1, 2], lambda v: v > 1)", "[3, 2]"),
    ("List", "Change each item", "list_transform", "list_transform(items, lambda v: v * 2)", "list_transform([3, 1], lambda v: v * 2)", "[6, 2]"),
    ("List", "Combine items", "list_reduce", "list_reduce(items, lambda a, b: a + b)", "list_reduce([3, 1, 2], lambda a, b: a + b)", "6"),
    ("List", "Every item", "list_filter", "len(list_filter(items, lambda v: NOT (v > 0))) = 0", "len(list_filter([1, 2], lambda v: NOT (v > 0))) = 0", "true"),
    ("List", "Any item", "list_filter", "len(list_filter(items, lambda v: v > 2)) > 0", "len(list_filter([3, 1], lambda v: v > 2)) > 0", "true"),
    # ---- records, JSON, lookups
    ("Record", "Make a record", "{ }", "{'a': value, 'b': text}", "{'a': 1, 'b': 'x'}", "{a: 1, b: x}"),
    ("Record", "Field of a record", ".", "record.a", "{'a': 1, 'b': 'x'}.a", "1"),
    ("Record", "Add a field", "struct_insert", "struct_insert(record, c := 3)", "struct_insert({'a': 1}, c := 3)", "{a: 1, c: 3}"),
    ("Record", "Read JSON", "json_extract_string", "json_extract_string(json, '$.a.b')", """json_extract_string('{"a": {"b": "c"}}', '$.a.b')""", "c"),
    ("Record", "Make a lookup", "map", _AB, f"map_keys({_AB})", "[a, b]"),
    ("Record", "Look up", "[ ]", "pairs['a']", f"{_AB}['b']", "2"),
    ("Record", "Lookup has", "map_contains", "map_contains(pairs, 'a')", f"map_contains({_AB}, 'a')", "true"),
    ("Record", "Names in a lookup", "map_keys", "map_keys(pairs)", f"map_keys({_AB})", "[a, b]"),
    ("Record", "Values in a lookup", "map_values", "map_values(pairs)", f"map_values({_AB})", "[1, 2]"),
    ("Record", "Add to a lookup", "map_concat", "map_concat(pairs, map(['z'], [9]))", "map_keys(map_concat(map(['a'], [1]), map(['z'], [9])))", "[a, z]"),
    ("Record", "Remove from a lookup", "map_from_entries", _MAP_DROP.format("pairs"), f"map_keys({_MAP_DROP.format(_AB)})", "[b]"),
    ("Record", "Change lookup values", "map_from_entries", _MAP_DOUBLE.format("pairs"), f"map_values({_MAP_DOUBLE.format(_AB)})", "[2, 4]"),
    # ---- ids
    ("Id", "Fingerprint", "sha256", "sha256(text)", "sha256('abc')", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"),
    ("Id", "Short fingerprint", "md5", "md5(text)", "md5('abc')", "900150983cd24fb0d6963f7d28e17f72"),
    ("Id", "Random id", "uuid", "uuid()", "length(CAST(uuid() AS VARCHAR))", "36"),
    ("Id", "Is an id", "TRY_CAST", "TRY_CAST(text AS UUID) IS NOT NULL", "TRY_CAST('not-an-id' AS UUID) IS NOT NULL", "false"),
    # ---- over the rows of a group (each row keeps its place)
    ("Across rows", "Total", "sum", "sum(value) OVER (PARTITION BY category)", "sum(5) OVER ()", "5"),
    ("Across rows", "Average", "avg", "avg(value) OVER (PARTITION BY category)", "avg(4) OVER ()", "4"),
    ("Across rows", "Lowest", "min", "min(value) OVER (PARTITION BY category)", "min(4) OVER ()", "4"),
    ("Across rows", "Highest", "max", "max(value) OVER (PARTITION BY category)", "max(4) OVER ()", "4"),
    ("Across rows", "Rows", "count", "count(*) OVER (PARTITION BY category)", "count(*) OVER ()", "1"),
    ("Across rows", "Different values", "count", "count(DISTINCT text) OVER (PARTITION BY category)", "count(DISTINCT 'a') OVER ()", "1"),
    ("Across rows", "Median", "median", "median(value) OVER (PARTITION BY category)", "median(4) OVER ()", "4"),
    ("Across rows", "Median, rough", "approx_quantile", "approx_quantile(value, 0.5) OVER (PARTITION BY category)", "approx_quantile(4, 0.5) OVER ()", "4"),
    ("Across rows", "3 in 4 below", "quantile_cont", "quantile_cont(value, 0.75) OVER (PARTITION BY category)", "quantile_cont(4, 0.75) OVER ()", "4"),
    ("Across rows", "Spread", "stddev_samp", "stddev_samp(value) OVER (PARTITION BY category)", "stddev_pop(4) OVER ()", "0"),
    ("Across rows", "Variance", "var_pop", "var_pop(value) OVER (PARTITION BY category)", "var_pop(4) OVER ()", "0"),
    ("Across rows", "Variance of a sample", "var_samp", "var_samp(value) OVER (PARTITION BY category)", "var_samp(4) OVER ()", "blank"),
    ("Across rows", "Move together", "covar_pop", "covar_pop(value, other) OVER (PARTITION BY category)", "covar_pop(1, 2) OVER ()", "0"),
    ("Across rows", "Move together, sample", "covar_samp", "covar_samp(value, other) OVER (PARTITION BY category)", "covar_samp(1, 2) OVER ()", "blank"),
    ("Across rows", "Slope", "regr_slope", "regr_slope(other, value) OVER (PARTITION BY category)", "isnan(regr_slope(1, 2) OVER ())", "true"),
    ("Across rows", "Product", "product", "product(value) OVER (PARTITION BY category)", "product(4) OVER ()", "4"),
    ("Across rows", "Most common", "mode", "mode(text) OVER (PARTITION BY category)", "mode('a') OVER ()", "a"),
    ("Across rows", "First", "first_value", "first_value(text) OVER (PARTITION BY category ORDER BY value)", "first_value('a') OVER ()", "a"),
    ("Across rows", "Last", "last_value", "last_value(text) OVER (PARTITION BY category ORDER BY value ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING)", "last_value('a') OVER ()", "a"),
    ("Across rows", "Value at the highest", "arg_max", "arg_max(text, value) OVER (PARTITION BY category)", "arg_max('a', 1) OVER ()", "a"),
    ("Across rows", "Value at the lowest", "arg_min", "arg_min(text, value) OVER (PARTITION BY category)", "arg_min('a', 1) OVER ()", "a"),
    ("Across rows", "Collect into a list", "list", "list(text) OVER (PARTITION BY category)", "list('a') OVER ()", "[a]"),
    ("Across rows", "Collect different values", "list", "list(DISTINCT text) OVER (PARTITION BY category)", "list(DISTINCT 'a') OVER ()", "[a]"),
    ("Across rows", "Join into one text", "string_agg", "string_agg(text, ', ') OVER (PARTITION BY category)", "string_agg('a', ', ') OVER ()", "a"),
    # ---- where a row stands
    ("Position", "Row number", "row_number", "row_number() OVER (PARTITION BY category ORDER BY value)", "row_number() OVER ()", "1"),
    ("Position", "Rank", "rank", "rank() OVER (PARTITION BY category ORDER BY value DESC)", "rank() OVER (ORDER BY 1)", "1"),
    ("Position", "Rank, no gaps", "dense_rank", "dense_rank() OVER (PARTITION BY category ORDER BY value DESC)", "dense_rank() OVER (ORDER BY 1)", "1"),
    ("Position", "Rank as a share", "percent_rank", "percent_rank() OVER (PARTITION BY category ORDER BY value)", "percent_rank() OVER (ORDER BY 1)", "0"),
    ("Position", "Share at or below", "cume_dist", "cume_dist() OVER (PARTITION BY category ORDER BY value)", "cume_dist() OVER (ORDER BY 1)", "1"),
    ("Position", "Equal parts", "ntile", "ntile(4) OVER (ORDER BY value)", "ntile(4) OVER (ORDER BY 1)", "1"),
    ("Position", "Row before", "lag", "lag(value, 1) OVER (PARTITION BY category ORDER BY day)", "lag(5, 1) OVER ()", "blank"),
    ("Position", "Row after", "lead", "lead(value, 1) OVER (PARTITION BY category ORDER BY day)", "lead(5, 1) OVER ()", "blank"),
)


def _saved(name: str, entry: dict) -> dict:
    call = f"{name}({', '.join(entry.get('args') or [])})"
    row = {"name": name, "words": entry.get("note") or name, "insert": call, "example": call, "result": None, "group": SAVED}
    return {**row, "args": list(entry.get("args") or []), "expr": entry.get("expr"), "note": entry.get("note") or ""}


def listing(recipe: dict | None = None) -> list[dict]:
    """What the formula box offers (see the module docstring)."""
    keys = ("group", "words", "name", "insert", "example", "result")
    rows = [dict(zip(keys, row)) for row in BUILTIN]
    return rows + [_saved(name, entry) for name, entry in ((recipe or {}).get("functions") or {}).items()]


# ---------------------------------------------------------------- saved formulas


def check_name(name: Any) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name.strip()) or len(name.strip()) > NAME_MAX:
        raise UserError(
            "Name: small letters, digits and _, not starting with a digit.",
            f"At most {limit_said('NAME_VALUE_CHARS', NAME_MAX)}.",
        )
    return name.strip()


def check_args(args: Any) -> list[str]:
    if args is None:
        return []
    if not isinstance(args, list) or not all(isinstance(arg, str) and _NAME.fullmatch(arg.strip().lower()) for arg in args):
        raise UserError("The arguments are names of letters, digits and _.", "For example price, cost.")
    names = [arg.strip().lower() for arg in args]
    if len(set(names)) != len(names):
        raise UserError("Two arguments have the same name.")
    if len(names) > ARGS_MAX:
        raise UserError(f"A saved formula takes at most {limit_said('FORMULA_ARGS', ARGS_MAX)}.")
    return names


def definitions(recipe: dict) -> dict[str, tuple[tuple[str, ...], str]]:
    """{name: (arguments, body with the named values written in)} for the saved formulas of a recipe."""
    saved = recipe.get("functions")
    if not saved:
        return {}
    known = recipe.get("values")
    return {
        name: (tuple(entry.get("args") or ()), values.fill({"expr": entry.get("expr")}, known)["expr"]) for name, entry in saved.items()
    }


def _calls(text: Any) -> set[str]:
    """The names that are called like a function in a piece of SQL, in small letters."""
    if not isinstance(text, str):
        return set()
    return {match[1].lower() for bare, piece in values._outside_quotes(text) if bare for match in _CALL.finditer(piece)}


def _typed_sql(params: Any) -> list[str]:
    """Every piece of SQL typed into some params."""
    found: list[str] = []
    values._walk(params, lambda text, sql: found.append(text) or text if sql else text, lambda name: {"named": name})
    return found


def used(recipe: dict, params: Any, listed: list[dict]) -> dict[str, list]:
    """The saved formulas that the SQL of a table's settings and of these steps calls, with the
    ones those call in turn: {name: [arguments, body]}. {} for a case without saved formulas."""
    known = definitions(recipe)
    if not known:
        return {}
    texts = _typed_sql(params)
    for step in listed:
        if step.get("op") not in values._BY_HAND and step.get("enabled", True):
            texts += _typed_sql(step.get("params"))
    waiting = {name for text in texts for name in _calls(text) if name in known}
    found: dict[str, list] = {}
    while waiting:
        name = waiting.pop()
        found[name] = [list(known[name][0]), known[name][1]]
        waiting |= {other for other in _calls(known[name][1]) if other in known and other not in found}
    return dict(sorted(found.items()))


def users(recipe: dict, name: str) -> list[str]:
    """The names of the tables (and saved formulas) that call a saved formula."""
    found = []
    for node in recipe.get("nodes", {}).values():
        if name in used(recipe, values.filled(recipe, node).get("params"), values.filled(recipe, node).get("steps", [])):
            found.append(node["name"])
    for other, entry in (recipe.get("functions") or {}).items():
        if other != name and name in _calls(entry.get("expr")):
            found.append(f"the formula {other}")
    return found


def _stored(cur: duckdb.DuckDBPyConnection) -> list[str]:
    """The names of the macros the case's database holds."""
    sql = (
        "SELECT DISTINCT function_name FROM duckdb_functions() WHERE function_type = 'macro' AND NOT internal "
        "AND schema_name = 'main' AND database_name = current_database()"
    )
    return [name for (name,) in cur.execute(sql).fetchall()]


def _create(cur: duckdb.DuckDBPyConnection, name: str, args: tuple[str, ...], body: str) -> None:
    cur.execute(f"CREATE OR REPLACE MACRO main.{qi(name)}({', '.join(qi(arg) for arg in args)}) AS ({body})")


def sync(case: Case, cur: duckdb.DuckDBPyConnection, recipe: dict, strict: str | None = None) -> None:
    """Make the macros in the case's database say what the saved formulas of `recipe` say: the
    ones that are gone are dropped, new and changed ones are made (again). Costs nothing when
    they agree already, which is remembered in `case.memo`. A formula that cannot be made (its
    body does not work as a function) is left out, so a table that calls it says the function
    does not exist; with `strict` = its name, that is a UserError instead."""
    want = definitions(recipe)
    have = case.memo.get(_MEMO)
    if have is None:  # first look in this process: whatever an earlier run left is made again or dropped
        have = {name: None for name in _stored(cur)}
    if have == want:
        case.memo[_MEMO] = want
        return
    for name in have:
        if name not in want:
            cur.execute(f"DROP MACRO IF EXISTS main.{qi(name)}")
    waiting = [name for name in want if have.get(name) != want[name]]
    problems: dict[str, duckdb.Error] = {}
    while waiting:  # one that calls another can only be made after it
        left = []
        for name in waiting:
            try:
                _create(cur, name, *want[name])
            except duckdb.Error as exc:
                problems[name] = exc
                left.append(name)
        if len(left) == len(waiting):
            break
        waiting = left
    for name in waiting:
        cur.execute(f"DROP MACRO IF EXISTS main.{qi(name)}")
    case.memo[_MEMO] = want
    if strict is not None and strict in waiting:
        case.memo.pop(_MEMO, None)
        raise db_error(problems[strict], f'The formula "{shorten(want[strict][1])}"')


def _builtin(cur: duckdb.DuckDBPyConnection, name: str) -> bool:
    return cur.execute("SELECT count(*) FROM duckdb_functions() WHERE function_name = ? AND internal", [name]).fetchone()[0] > 0


def set_function(case: Case, name: Any, args: Any, expr: Any, note: Any = "") -> str:
    """Save a formula under a name, or change it; returns the name. The body is one expression
    over its arguments, checked like any formula, and has to work as a function: a column or a
    function it names that does not exist is refused here. One undo step; every table that calls
    it is built again."""
    name, args = check_name(name), check_args(args)
    if not isinstance(expr, str) or not expr.strip():
        raise UserError("The formula is empty.")
    if note is not None and not isinstance(note, str):
        raise UserError("The note is a text.")
    entry = {"args": args, "expr": expr.strip(), "note": (note or "").strip()[:200]}

    def mutate(recipe: dict) -> None:
        recipe.setdefault("functions", {})[name] = entry
        body = definitions(recipe)[name][1]  # with the named values written in
        values.refuse_missing({"expr": body})
        check_expression(body, "formula")
        with case.db() as cur:
            if _builtin(cur, name):
                raise UserError(f'"{name}" is already the name of a function.', "Pick another name.")
            sync(case, cur, recipe, strict=name)

    with case.lock:
        there = name in (case.recipe.get("functions") or {})
        try:
            case.commit(f"{'Changed' if there else 'Saved'} the formula {name}", mutate)
        except BaseException:
            case.memo.pop(_MEMO, None)  # the database may hold what was tried: look again next time
            raise
    return name


def delete_function(case: Case, name: Any) -> None:
    """Remove a saved formula. Refused while a table or another saved formula calls it."""
    with case.lock:
        if not isinstance(name, str) or name not in (case.recipe.get("functions") or {}):
            raise NotFound(f'There is no saved formula called "{name}".')
        callers = users(case.recipe, name)
        if callers:
            more = f" and {len(callers) - 3} more" if len(callers) > 3 else ""
            raise UserError(f'"{name}" is used in {", ".join(callers[:3])}{more}.', "Take it out there first.")

        def mutate(recipe: dict) -> None:
            del recipe["functions"][name]
            if not recipe["functions"]:
                del recipe["functions"]

        case.commit(f"Removed the formula {name}", mutate)
