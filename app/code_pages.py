"""Code pages: which encoding a text file that is not UTF-8 was written in, found from its bytes (agent readers,
2026-11-18; generality-blind G01).

app/readers.py reads a text file as UTF-8, UTF-16 or UTF-32 when it starts with the byte order mark of one, as UTF-16
when it has no mark but NUL bytes in every other place, and as UTF-8 when every byte of it reads as UTF-8. Any other
file was written in a code page, and `guess` finds which: each candidate decodes the lines that hold bytes beyond
ASCII (`sample`), and the text it gives is judged by how well it reads.

- Odd characters count against a code page: bytes it cannot decode, control and private-use characters; a sign of
  another kind inside a word ("Wroc³aw"); two scripts in one word; a mark that sits on a letter of another script; a
  letter of another script between two Latin letters ("fنllig"); a small letter followed by a capital inside a word
  ("нПЯКЧА"); a word of three Latin letters or more of which none is a-z ("Ïðèâåò"); and East Asian characters outside
  the first level of the code page's own standard (GB 2312, Big5 level 1, JIS X 0208 level 1, the syllables of
  KS X 1001), where the characters of everyday use are.
- Letters count against it by how rarely its best language uses them: the letters beyond a-z of the decoded text are
  weighed against the alphabet of every language in LETTERS and of the user's ("letters" in the AUGER_WORDS file,
  app/locale_words.py) - most frequent letter first, weight 1; the last one 1 / 1.5 - and the language that reads them
  best counts. A letter of no such language counts in full.
- The order of the candidates counts a little (AUGER_CODE_PAGE_ORDER_WEIGHT): of two that read alike, the earlier wins.
  Two that give the same text are the same reading; the earlier one's name is given.

Settings (app/config.py): AUGER_CODE_PAGES, the candidates in order (names Python knows: windows-1250, cp1250,
iso-8859-2, koi8-r, shift_jis, gbk ...); AUGER_CODE_PAGE_SAMPLE_KB, how much of a file is read for the guess;
AUGER_CODE_PAGE_ODD_WEIGHT, how much more an odd character counts than a letter no language of the text uses;
AUGER_CODE_PAGE_ORDER_WEIGHT, how much the order counts.

Public API
    candidates() -> list[str]   the labels of the code pages tried, in order
    options() -> list[str]      every encoding the import settings offer: UTF-8, UTF-16 LE, UTF-16 BE, UTF-32, then the
                                candidates
    codec(label) -> str | None  the Python codec of a label ("Windows-1250" -> "cp1250", "UTF-16 LE" -> "utf-16-le");
                                None for a label this app does not know
    label(name) -> str          the label of an encoding named any way Python knows ("cp1250", "windows-1250" ->
                                "Windows-1250"); ValueError for a name Python does not know or that is no code page
    combining(label) -> bool    True when the code page writes accents as marks of their own (Windows-1258): its text
                                is put in composed form (NFC), as it would be typed
    sample(path) -> bytes       the lines of a file that hold bytes beyond ASCII, up to AUGER_CODE_PAGE_SAMPLE_KB
    guess(data, utf8=False)     the label of the candidate that reads `data` best; with `utf8` UTF-8 is a candidate too
    ranking(data, utf8=False)   [(score, label)] best first (tests, and the log)
"""

from __future__ import annotations

import codecs
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

# ---------------------------------------------------------------- names

# The name the user sees for each encoding Python knows under that canonical name (codecs.lookup(name).name).
_NAMED = {
    **{f"cp125{n}": f"Windows-125{n}" for n in range(9)},
    "cp874": "Windows-874",
    **{f"iso8859-{n}": f"ISO-8859-{n}" for n in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 15, 16)},
    "koi8-r": "KOI8-R", "koi8-u": "KOI8-U", "koi8-t": "KOI8-T",
    "gb18030": "GB18030 (GBK)", "gbk": "GBK", "gb2312": "GB2312", "big5": "Big5", "cp950": "Big5 (Windows-950)",
    "big5hkscs": "Big5-HKSCS", "cp932": "Shift_JIS (Windows-932)", "shift_jis": "Shift_JIS", "euc_jp": "EUC-JP",
    "cp949": "EUC-KR (Windows-949)", "euc_kr": "EUC-KR", "johab": "Johab", "mac-roman": "Mac Roman",
    "mac-cyrillic": "Mac Cyrillic", "mac-greek": "Mac Greek", "mac-turkish": "Mac Turkish", "mac-latin2": "Mac Central European",
    "mac-iceland": "Mac Icelandic", "tis-620": "TIS-620", "cp866": "DOS-866", "cp437": "DOS-437", "cp850": "DOS-850",
    "cp852": "DOS-852", "cp855": "DOS-855", "cp857": "DOS-857", "cp862": "DOS-862", "cp864": "DOS-864", "cp869": "DOS-869",
}  # fmt: skip
UNICODE = {  # the encodings app/readers.py tells by their marks or by reading them whole, and their Python codecs
    "UTF-8": "utf-8-sig", "UTF-16 LE": "utf-16-le", "UTF-16 BE": "utf-16-be", "UTF-32": "utf-32",
}  # fmt: skip
_OLD_LABELS = {"Windows-1252": "cp1252"}  # the label readers.py wrote before this module (still in saved receipts)
_COMBINING = ("cp1258",)  # code pages that write accents as marks of their own after the letter


def _canonical(name: str) -> str:
    return codecs.lookup(name.strip()).name


def label(name: str) -> str:
    """The label of an encoding named any way Python knows. ValueError for an unknown name, and for an encoding that
    is no code page of an ASCII text (UTF-16, UTF-7, base64 ...)."""
    name = name.strip() if isinstance(name, str) else name
    try:
        info = codecs.lookup(name)
    except (LookupError, TypeError):
        raise ValueError(f'"{name}" is not an encoding Python knows') from None
    if not getattr(info, "_is_text_encoding", True):
        raise ValueError(f'"{name}" is not a text encoding')
    probe = b"Ab1,;\t|\"\n"
    try:
        if probe.decode(info.name) != probe.decode("ascii"):
            raise ValueError(f'"{name}" does not write ASCII as ASCII')
    except UnicodeDecodeError:
        raise ValueError(f'"{name}" does not write ASCII as ASCII') from None
    if info.name.startswith(("utf", "utf_")):
        raise ValueError(f'"{name}" is a Unicode encoding, not a code page')
    return _NAMED.get(info.name, info.name.upper())


@lru_cache(maxsize=8)
def _parsed(setting: str) -> tuple[tuple[str, str], ...]:
    """(label, Python codec) of every name of the setting, in order, without repeats."""
    found: dict[str, str] = {}
    for name in setting.split(","):
        if name.strip():
            found.setdefault(label(name), _canonical(name))
    return tuple(found.items())


def _pages() -> tuple[tuple[str, str], ...]:
    from app import config  # here: app/config.py checks the setting with label() while it loads

    return _parsed(config.CODE_PAGES)


def candidates() -> list[str]:
    return [shown for shown, _ in _pages()]


def options() -> list[str]:
    return [*UNICODE, *candidates()]


def codec(shown: str | None) -> str | None:
    """The Python codec of a label ("Windows-1250" -> "cp1250"); None for a label this app does not know."""
    if not isinstance(shown, str):
        return None
    if shown in UNICODE:
        return UNICODE[shown]
    found = dict(_pages()).get(shown) or _OLD_LABELS.get(shown)
    if found:
        return found
    named = {value: key for key, value in _NAMED.items()}.get(shown)
    return named


def combining(shown: str | None) -> bool:
    return codec(shown) in _COMBINING


# ---------------------------------------------------------------- the sample


def sample(path: Path | str) -> bytes:
    """The lines of a file that hold a byte beyond ASCII, joined by line breaks, up to AUGER_CODE_PAGE_SAMPLE_KB.
    A line is never cut inside: no code page of an ASCII text uses the byte of a line break inside a character."""
    from app.config import limits

    budget = int(limits.CODE_PAGE_SAMPLE_KB) * 1024
    kept: list[bytes] = []
    size, carry = 0, b""
    with open(path, "rb") as handle:
        while size < budget and (block := handle.read(1 << 20)):
            lines = (carry + block).split(b"\n")
            carry = lines.pop()
            for line in lines:
                if not line.isascii():
                    kept.append(line)
                    size += len(line) + 1
                    if size >= budget:
                        break
    if size < budget and carry and not carry.isascii():
        kept.append(carry)
    return b"\n".join(kept)[:budget]


# ---------------------------------------------------------------- what reads well

# Letters beyond a-z of each language's alphabet, the most frequent first (small letters; a capital is read as its
# small letter). Data, not rules: a language missing here costs its files only the help of their letters.
LETTERS: dict[str, str] = {
    "cs": "íáéěřýčšžůúňťďó", "sk": "áíéýčšžľúôňťďóäŕĺ", "pl": "ęąółżśćńź", "hu": "éáöőüíóúű", "sl": "čšž",
    "hr": "čšžćđ", "ro": "ăîșțâşţ", "sq": "ëç", "de": "üäöß", "fr": "éèàçêâôîûùëïüœÿæ", "es": "áéíóñúü",
    "ca": "èàéòíóçúïü", "pt": "ãçéáíóêõâúàô", "it": "àèéìòùóíîú", "nl": "éëïèöüáíóú", "sv": "äåöé", "da": "æøåé",
    "no": "øåæéóòô", "fi": "äöåšž", "is": "áðíóéúþæýö", "fo": "áðíóøúæý", "et": "äõüöšž", "lv": "āēīšūžčņļķģ",
    "lt": "ėųšžįąūčę", "tr": "ışçğüöâîû", "az": "əışçğüö", "mt": "żħġċàèìòù", "ga": "áíéóú",
    "cy": "âŵŷôêîûëïöüáéíóúàèìòù", "eo": "ĝĉŝĵĥŭ", "af": "êëéèôîïûáóúý",
    "vi": "ạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹàáâãèéêìíòóôõùúýăđĩũơư",
    "ru": "оеаинтсрвлкмдпуяыьгзбчйхжшюцщэфъё", "uk": "оанівиртескулдмпзяьбгйчхцїшжєющфґ",
    "be": "аонеыірстлквдмпуцзяьбгйчхшжўэюфё", "bg": "аоеитнрсвлкдпмзугябъчцжфщшйхью",
    "sr": "аиоенрсутквјдмплгзбцчшћжњљхђфџ", "mk": "аоеинтрсвлкдпмзугјбчцшжфќѓхѕњљџ",
    "kk": "аеынтрлідсмқкобиуғжңзшйпгөұүәцячхфющъьэёһ", "el": "αοιετσνηυρπκμλόάίέωγδςήθχύζφβξώψϊΐϋΰ",
    "he": "יוהלרתאבמשנעםדקחפסכגטצןזךףץ", "ar": "اليمونرتبةعدسفهكقأحجشطصىخإثزضذغظءآؤئ",
    "fa": "اینرهدومتبسلکشزفگعخقجآپحطصغضذثظچژئأ", "ur": "ایکےہنرمتوںسلدبپجگھشعٹحقزفچخڑصذآثطظضغژئۓ",
    "th": "านรอกเงมยลวดทสตะปบคหแจพชขใไโศษฉฝฟถธฐฑฒณญฬฮฆฎฏซผภฤฦ",
}  # fmt: skip
_STEEP = 0.5  # the last letter of an alphabet weighs 1 / (1 + _STEEP)


@lru_cache(maxsize=4)
def _weighed(user: tuple[str, ...]) -> tuple[dict[str, float], ...]:
    """The weight of every letter of every alphabet: LETTERS and the user's ("letters" of the AUGER_WORDS file)."""
    alphabets = [*LETTERS.values(), *user]
    return tuple({ch: 1.0 / (1.0 + _STEEP * i / max(len(abc) - 1, 1)) for i, ch in enumerate(abc)} for abc in alphabets)


def _weights() -> tuple[dict[str, float], ...]:
    from app import locale_words  # the user's alphabets come with the user's words

    return _weighed(locale_words.table().letters)
_CASED = frozenset({"LATIN", "CYRILLIC", "GREEK", "ARMENIAN", "GEORGIAN", "COPTIC", "GLAGOLITIC"})
_EAST = frozenset({"CJK", "HANGUL", "KANA", "HALFKANA"})
_INSIDE = frozenset("'’‘ʼ·-‐‑")  # may stand between two letters of one word
_EAST_STOPS = frozenset("、。「」『』【】・〜，．：；！？（）")  # punctuation of East Asian text: ends a word
_TOKEN = re.compile(r"[0-9A-Za-z]*[^\x00-\x7f][^\x00-\x2f\x3a-\x40\x5b-\x60\x7b-\x7f]*")  # a run holding a byte beyond ASCII
_SECOND_LEVEL = 0.98  # how usual a Han character of the second level of its standard is (names and places use them)
_SMALL_SET = 1.05  # how usual a kana or a Hangul syllable of the first level is, against 1 for a Han character
_ODD = {"undecoded": 3.0, "sign_inside": 1.0, "sign_beside": 0.3, "scripts": 1.0, "ascii_beside": 0.5, "between": 3.0,
        "no_ascii": 1.0, "case": 3.0, "mark": 1.0, "lone": 3.0}  # fmt: skip
_EAST_WEIGHT = 2.0  # an East Asian character outside the everyday set counts like two letters no language uses


@lru_cache(maxsize=65536)
def _script(ch: str) -> str:
    """The script of a character, from its Unicode name: "LATIN", "CYRILLIC", "CJK" (Han), "KANA", "HANGUL" ..."""
    name = unicodedata.name(ch, "")
    first = name.split(" ", 1)[0]
    if first == "HALFWIDTH" and "KATAKANA" in name:
        return "HALFKANA"
    if first in ("HALFWIDTH", "FULLWIDTH"):
        return name.split(" ")[1]
    if first.startswith(("HIRAGANA", "KATAKANA")):
        return "KANA"
    if first in ("CJK", "IDEOGRAPHIC", "BOPOMOFO"):
        return "CJK"
    return first


def _family(python: str) -> str:
    """The East Asian standard a code page belongs to ("GB", "BIG5", "JIS", "KS"), or ""."""
    for family, members in (
        ("GB", ("gb18030", "gbk", "gb2312", "hz", "cp936")),
        ("BIG5", ("big5", "cp950", "big5hkscs")),
        ("JIS", ("cp932", "shift_jis", "euc_jp", "shift_jis_2004", "shift_jisx0213", "euc_jis_2004", "euc_jisx0213", "iso2022_jp")),
        ("KS", ("cp949", "euc_kr", "johab")),
    ):
        if python in members:
            return family
    return ""


def _lead(ch: str, encoding: str) -> int | None:
    try:
        data = ch.encode(encoding)
    except UnicodeEncodeError:
        return None
    return data[0] if len(data) == 2 else None


@lru_cache(maxsize=65536)
def _usual(ch: str, family: str) -> float:
    """How usual an East Asian character is in text written in a code page of `family`, 0 to 1: the characters in
    everyday use are those of the first level of the family's own standard."""
    script = _script(ch)
    if script == "CJK":
        if family == "GB":
            lead = _lead(ch, "gb2312")
            return 0.0 if lead is None else 1.0 if 0xB0 <= lead <= 0xD7 else _SECOND_LEVEL
        if family == "BIG5":
            lead = _lead(ch, "big5")
            return 0.0 if lead is None else 1.0 if 0xA4 <= lead <= 0xC6 else _SECOND_LEVEL if 0xC9 <= lead <= 0xF9 else 0.0
        if family == "JIS":
            lead = _lead(ch, "cp932")
            return 0.0 if lead is None else 1.0 if 0x88 <= lead <= 0x9F else _SECOND_LEVEL if 0xE0 <= lead <= 0xEA else 0.0
        return 0.2 if family == "KS" else 0.0  # Korean is written in Hangul: Han characters are the exception
    if script == "KANA":  # a kana or a syllable of Hangul is one of a few hundred or thousand, a Han character of more
        return _SMALL_SET if family == "JIS" else 0.0
    if script == "HALFKANA":
        return 0.5 if family == "JIS" else 0.0
    if script == "HANGUL":
        if family != "KS":
            return 0.0
        return _SMALL_SET if _lead(ch, "euc_kr") is not None else 0.5
    return 1.0


def _judge(text: str, family: str) -> tuple[float, float]:
    """(what is odd, what is rare) about a decoded text, each per character beyond ASCII."""
    odd = text.count("�") * _ODD["undecoded"]
    seen = 0
    letters: Counter[str] = Counter()
    east = usual = 0.0
    for line in text.split("\n"):
        lone: list[str] = []  # the scripts of the words of one letter of this line
        scripts: Counter[str] = Counter()  # in how many words of this line each script is
        for found in _TOKEN.finditer(line):
            odd_word, east_word, usual_word, seen_word = _judge_token(found.group(), family, letters, lone, scripts)
            odd += odd_word
            east += east_word
            usual += usual_word
            seen += seen_word
        if any(ch.isascii() and ch.isalpha() for ch in line):  # one letter of a script no other word of an a-z line has
            odd += _ODD["lone"] * sum(scripts[script] == 1 for script in lone)
    total = sum(letters.values())
    best = max((sum(n * weights.get(ch, 0.0) for ch, n in letters.items()) for weights in _weights()), default=0.0)
    seen = max(seen, 1)
    return odd / seen, (total - best + _EAST_WEIGHT * (east - usual)) / seen


def _judge_token(token: str, family: str, letters: Counter, lone: list[str], scripts: Counter) -> tuple[float, float, float, int]:
    """(what is odd, East Asian characters, how usual they are, characters beyond ASCII) of one run of a text holding
    characters beyond ASCII; its letters beyond a-z are counted into `letters`, its words into `lone` and `scripts`."""
    odd = east = usual = 0.0
    seen = sum(1 for ch in token if ord(ch) > 127)
    word: list[tuple[str, str, str]] = []  # (script, character, kind: L letter, M mark, S sign, P allowed inside, D digit)
    for ch in [*token, " "]:
        if ord(ch) < 128:
            if ch.isalpha():
                word.append(("ASCII", ch, "L"))
                continue
            if ch.isdigit():
                word.append(("", ch, "D"))
                continue
        category = unicodedata.category(ch) if ord(ch) > 127 else "Zs"
        if ch == "�":
            category = "Zs"  # counted above
        elif category in ("Cc", "Co", "Cn", "Cs"):
            odd += _ODD["undecoded"]
            category = "Zs"
        elif category == "Cf":  # direction marks, joiners: written inside words of right-to-left scripts
            word.append(("", ch, "P"))
            continue
        if category[0] == "L":
            script = _script(ch)
            word.append((script, ch, "L"))
            if script in _EAST:
                east += 1
                usual += _usual(ch, family)
            else:
                small = ch.lower()[:1]
                if not small.isascii():
                    letters[small] += 1
            continue
        if category[0] == "M":
            base = next((s for s, _, k in reversed(word) if k == "L"), None) if word and word[-1][2] in "LM" else None
            own = _script(ch)
            if base is not None and (own == base or own == "COMBINING" and base in ("ASCII", "LATIN", "GREEK", "CYRILLIC")):
                word.append(("", ch, "M"))
            else:
                odd += _ODD["mark"]
                word.append(("", ch, "S"))
            continue
        if category[0] != "Z" and not (family and ch in _EAST_STOPS):
            word.append(("", ch, "P" if ch in _INSIDE else "D" if category == "Nd" else "S"))
            continue
        if word:  # the end of a word: judge it
            odd += _odd_word(word)
            own = {script for script, _, kind in word if kind == "L" and script != "ASCII"}
            scripts.update(own)
            if sum(kind == "L" for _, _, kind in word) == 1 and own and not own & (_EAST | {"LATIN"}):
                lone.extend(own)
            word = []
    return odd, east, usual, seen


def _odd_word(word: list[tuple[str, str, str]]) -> float:
    """What is odd about one word: signs inside it, scripts mixed, case that goes the wrong way."""
    odd = 0.0
    for i, (_, _, kind) in enumerate(word):
        if kind == "S":
            before = i > 0 and word[i - 1][2] in "LM"
            after = i + 1 < len(word) and word[i + 1][2] in "LM"
            odd += _ODD["sign_inside"] if before and after else _ODD["sign_beside"] if before or after else 0.0
    for i, (_, ch, kind) in enumerate(word):  # a digit of another script against a letter: "Dzie๑", "lod๓wka"
        if kind == "D" and not ch.isascii():
            near = [word[j][0] for j in (i - 1, i + 1) if 0 <= j < len(word) and word[j][2] == "L"]
            odd += _ODD["sign_inside"] * sum(script != _script(ch) for script in near) / 2
    letters = [(script, ch) for script, ch, kind in word if kind == "L"]
    scripts = {script for script, _ in letters if script != "ASCII"}
    for (one, a), (two, b) in zip(letters, letters[1:]):  # a small a-z letter against an East Asian one: "diff屍仔"
        if one == "ASCII" and two in _EAST and a.islower() or two == "ASCII" and one in _EAST and b.islower():
            odd += _ODD["ascii_beside"]
    groups = {"EAST" if script in ("CJK", "KANA") else script for script in scripts}
    odd += _ODD["scripts"] * max(len(groups) - 1, 0)
    if scripts - {"LATIN", "CJK", "KANA", "HANGUL", "HALFKANA"} and any(script == "ASCII" for script, _ in letters):
        odd += _ODD["ascii_beside"]
    for (one, _), (two, _), (three, _) in zip(letters, letters[1:], letters[2:]):
        if one == "ASCII" and three == "ASCII" and two not in ("ASCII", "LATIN"):
            odd += _ODD["between"]
    if len(letters) >= 3 and all(script == "LATIN" for script, _ in letters):
        odd += _ODD["no_ascii"]
    for (one, a, kind_a), (two, b, kind_b) in zip(word, word[1:]):  # a small letter, then a capital: "нПЯКЧА", "cafÈ"
        cased = (one in _CASED or one == "ASCII") and (two in _CASED or two == "ASCII")
        if kind_a == kind_b == "L" and cased and a.islower() and b.isupper() and not (a.isascii() and b.isascii()):
            odd += _ODD["case"]
    return odd


def ranking(data: bytes, utf8: bool = False) -> list[tuple[float, str]]:
    """[(score, label)] of every candidate for `data`, best (lowest) first; equal scores keep the setting's order.
    A candidate that gives the same text as an earlier one is that reading again and is left out. With `utf8`, UTF-8
    is the first candidate (its bytes that are not UTF-8 count like any undecodable byte): a UTF-8 file with a stray
    byte reads better so than in any code page."""
    from app.config import limits

    pages = ((("UTF-8", "utf-8"),) if utf8 else ()) + _pages()
    weight = float(limits.CODE_PAGE_ODD_WEIGHT)
    order = float(limits.CODE_PAGE_ORDER_WEIGHT)
    decoded: list[tuple[int, str, str, int]] = []  # (place, label, text, bytes it could not decode)
    texts: set[str] = set()
    for place, (shown, python) in enumerate(pages):
        text = data.decode(python, "replace")
        if python in _COMBINING and not unicodedata.is_normalized("NFC", text):
            text = unicodedata.normalize("NFC", text)
        if text not in texts:
            texts.add(text)
            decoded.append((place, shown, text, text.count("\ufffd")))
    fewest = min((lost for *_, lost in decoded), default=0)
    found: list[tuple[float, int, str]] = []
    for place, shown, text, lost in decoded:
        beyond = len(text) - len(text.encode("ascii", "ignore"))
        if weight * _ODD["undecoded"] * (lost - fewest) > max(beyond, 1):  # far behind on that alone: not judged further
            continue
        odd, rare = _judge(text, _family(dict(pages)[shown]))
        found.append((weight * odd + rare + order * place / max(len(pages), 1), place, shown))
    found.sort()
    return [(round(score, 6), shown) for score, _, shown in found]


def guess(data: bytes, utf8: bool = False) -> str:
    """The label of the code page that reads `data` best (or "UTF-8", with `utf8`); the first candidate when
    nothing is known about it."""
    ranked = ranking(data, utf8) if data else []
    return ranked[0][1] if ranked else candidates()[0]
