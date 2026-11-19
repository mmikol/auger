"""Words of many languages that files are read with: the ONE place that holds them (SPEC 6.1).

Data, not rules: every list here is used by a rule elsewhere (app/typeparse.py, app/infer.py,
app/readers.py) that decides from the values first. A word never decides alone what a column is;
it is the second signal or the tie-break.

Languages: English, German, French, Spanish, Italian, Portuguese, Dutch, Swedish, Danish,
Norwegian, Polish, Turkish, Czech, Finnish; Japanese, Chinese, Korean, Hindi, Russian, Ukrainian,
Arabic, Hebrew, Greek, Romanian, Hungarian, Indonesian, Vietnamese, Thai (wave 16, SPEC 48).
Spellings without accents are added by `fold`, so "nao", "hayir", "kylla" and "οχι" are read like
"não", "hayır", "kyllä" and "όχι"; marks of other scripts (Devanagari, Thai, Arabic, kana) are
letters there and are never dropped.

Dates also need words that are not names: the markers of numeric dates (2026年3月25日, 2026년 3월
25일, ngày 25 tháng 3 năm 2026) in DATE_MARKED, the endings of an ordinal day (1st, 1er, 1º) in
ORDINALS, the words between day, month and year (15 de marzo, 1st of March) in DATE_LINKS, and
the one-letter day names written in brackets after a date ((水), (수), (三)) in WEEKDAY_LETTERS.

The user adds words of their own with a JSON file named by the setting AUGER_WORDS
(app/config.py: WORDS_FILE). Its keys, each optional:

    {"yes": [...], "no": [...],                 yes / no words (any case)
     "blanks": [...],                            cells that say "nothing here" ("keine Angabe")
     "totals": [...],                            labels of a totals row ("Gesamtbetrag")
     "units": [...],                             words of a row of units under the header ("Stk")
     "months": {"1": [...], ..., "12": [...]},   month names and abbreviations, by month number
     "weekdays": {"1": [...], ..., "7": [...]},  day names, 1 = Monday
     "currency_signs": [...],                    letters written for a currency next to a number ("Kz")
     "currency_codes": [...],                    three capital letters, like ISO 4217 codes
     "id_words": [...],                          a column name ending in one of these names an identifier
     "id_endings": [...],                        ... or a name that is one word ending so ("kundennummer")
     "measure_words": [...],                     a column name with one of these names a quantity
     "date_words": [...],                        a column name with one of these names a date
     "ordinals": [...],                          endings of an ordinal day before a month name ("st", "er")
     "date_marked": [...],                       numeric dates written with words, as a format with
                                                 %Y %m %d ("%Y年%m月%d日", "%d tháng %m năm %Y")
     "letters": [...]}                           alphabets of more languages, one string each: the letters
                                                 beyond a-z, most frequent first ("ëçħ"), which help tell the
                                                 code page of a text file (app/code_pages.py)

A column is Yes/No by its values only when it holds a yes word and a no word of one language (or
of the user's file): "da" alone (Romanian yes, a language code), "Salah" (Indonesian false, a
name) or "có" (Vietnamese yes, "Co.") never turn a column of labels or names into Yes/No.

The file is read once when the app starts; a file that cannot be read or holds anything else is
refused then with a sentence that names the setting (config.BadSetting), never half used.

Public API
----------
table() -> Words            the merged lists (built in + the user's file), built once
reload(path=None) -> Words  build them again (tests; `path` overrides the setting)
fold(text) -> str           lower case, NFC, accents dropped (ä -> a, ł -> l, ı -> i, ß -> ss)
norm(text) -> str           lower case and NFC only
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LANGUAGES = (
    "en", "de", "fr", "es", "it", "pt", "nl", "sv", "da", "no", "pl", "tr", "cs", "fi",
    "ja", "zh", "ko", "hi", "ru", "uk", "ar", "he", "el", "ro", "hu", "id", "vi", "th",
)  # fmt: skip

# ---------------------------------------------------------------- yes / no

# Long forms (with "true" / "false" words) per language. One-letter forms are listed apart: they
# are read when a column is set to Yes/No, but only y / n (and t / f together) make a column
# Yes/No by themselves, because "S" / "N" is as likely a compass point as "sí" / "no".
YES_NO: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "en": (("yes", "true"), ("no", "false")),
    "de": (("ja", "wahr"), ("nein", "falsch")),
    "fr": (("oui", "vrai"), ("non", "faux")),
    "es": (("sí", "si", "verdadero"), ("no", "falso")),
    "it": (("sì", "si", "vero"), ("no", "falso")),
    "pt": (("sim", "verdadeiro"), ("não", "falso")),
    "nl": (("ja", "waar"), ("nee", "neen", "onwaar")),
    "sv": (("ja", "sant"), ("nej", "falskt", "falsk")),
    "da": (("ja", "sand"), ("nej", "falsk")),
    "no": (("ja", "sann"), ("nei", "usann")),
    "pl": (("tak", "prawda"), ("nie", "fałsz")),
    "tr": (("evet", "doğru"), ("hayır", "yanlış")),
    "cs": (("ano", "pravda"), ("ne", "nepravda")),
    "fi": (("kyllä", "tosi"), ("ei", "epätosi")),
    "ja": (("はい", "真", "有", "有り", "あり"), ("いいえ", "偽", "無", "無し", "なし")),
    "zh": (("是", "对", "對", "真", "有"), ("否", "错", "錯", "假", "无", "無")),
    "ko": (("예", "네", "참", "있음"), ("아니요", "아니오", "아니", "거짓", "없음")),
    "hi": (("हाँ", "हां", "सही", "सत्य"), ("नहीं", "ना", "गलत", "ग़लत", "असत्य")),
    "ru": (("да", "истина", "верно"), ("нет", "ложь", "неверно")),
    "uk": (("так", "істина", "правда"), ("ні", "хибність", "неправда")),
    "ar": (("نعم", "صح", "صحيح"), ("لا", "خطأ", "خاطئ")),
    "he": (("כן", "אמת", "נכון"), ("לא", "שקר")),
    "el": (("ναι", "αληθές", "σωστό"), ("όχι", "ψευδές", "λάθος")),
    "ro": (("da", "adevărat"), ("nu", "fals")),
    "hu": (("igen", "igaz"), ("nem", "hamis")),
    "id": (("ya", "benar"), ("tidak", "salah")),
    "vi": (("có", "đúng"), ("không", "sai")),
    "th": (("ใช่", "จริง"), ("ไม่ใช่", "ไม่", "เท็จ")),
}
SHORT_YES_NO: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "en": (("y", "t", "1"), ("n", "f", "0")),
    "de": (("j",), ("n",)),
    "nl": (("j",), ("n",)),
    "sv": (("j",), ("n",)),
    "es": (("s",), ("n",)),
    "pt": (("s",), ("n",)),
    "it": (("s",), ("n",)),
    "fr": (("o",), ("n",)),
    "cs": (("a",), ("n",)),
}  # Turkish e / h and Finnish k / e are left out: "e" is yes in one and no in the other

# ---------------------------------------------------------------- blanks

BLANKS: dict[str, tuple[str, ...]] = {
    "any": (
        "-", "--", "---", "\N{EM DASH}", "\N{EN DASH}", "?", "nan", "null", "nil", "none", "na", "n/a", "n.a.", "#n/a",
        "#div/0!", "#value!", "#ref!", "#name?", "#num!", "#null!", "#n/v", "#wert!", "#bezug!", "#valeur!",
        "#valor!", "#nome?", "#nombre?", "#null?", "\N{FULLWIDTH HYPHEN-MINUS}", "\N{HORIZONTAL BAR}",
    ),
    "en": ("not available", "missing"),
    "de": ("k.a.", "k. a.", "keine angabe", "n.v.", "n. v.", "o.a.", "o. a.", "ohne", "entfällt"),
    "fr": ("n.d.", "n/d", "nd", "n.c.", "nc", "non disponible", "néant", "s.o.", "sans objet"),
    "es": ("s/d", "s.d.", "sd", "n/d", "n.d.", "sin dato", "sin datos", "no disponible"),
    "it": ("n.d.", "n/d", "nd", "non disponibile"),
    "pt": ("s/d", "s.d.", "n/d", "n.d.", "sem dados", "não disponível"),
    "nl": ("n.v.t.", "nvt", "n.b.", "onbekend"),
    "sv": ("saknas", "uppgift saknas"),
    "da": ("ikke oplyst", "mangler"),
    "no": ("ikke oppgitt", "mangler"),
    "pl": ("b.d.", "bd", "brak", "brak danych"),
    "tr": ("yok", "veri yok"),
    "cs": ("neuvedeno", "není k dispozici"),
    "fi": ("puuttuu", "ei tiedossa"),
    "ja": ("該当なし", "データなし", "未入力", "\N{KATAKANA-HIRAGANA PROLONGED SOUND MARK}"),
    "zh": ("无数据", "無數據", "暂无", "暫無", "不适用", "不適用"),
    "ko": ("해당없음", "해당 없음", "자료없음", "미입력"),
    "hi": ("उपलब्ध नहीं", "लागू नहीं"),
    "ru": ("н/д", "н.д.", "нет данных"),
    "uk": ("н/д", "немає даних"),
    "ar": ("غير متوفر", "غير متاح", "لا يوجد"),
    "he": ("אין נתונים", "לא זמין", "ללא"),
    "el": ("δ/υ", "μ/δ", "δεν υπάρχει"),
    "ro": ("lipsă", "indisponibil", "nu există"),
    "hu": ("nincs adat", "nincs"),
    "id": ("tidak ada", "tidak tersedia", "t/a"),
    "vi": ("không có", "không có dữ liệu"),
    "th": ("ไม่มีข้อมูล", "ไม่ระบุ"),
}  # fmt: skip

# ---------------------------------------------------------------- totals rows

TOTALS: dict[str, tuple[str, ...]] = {
    "en": ("total", "totals", "grand total", "subtotal", "sub-total", "sub total", "sum"),
    "de": ("summe", "gesamt", "gesamtsumme", "insgesamt", "zwischensumme", "endsumme", "total"),
    "fr": ("total", "totaux", "total général", "sous-total", "somme"),
    "es": ("total", "totales", "total general", "subtotal", "suma"),
    "it": ("totale", "totali", "totale generale", "subtotale", "somma"),
    "pt": ("total", "totais", "total geral", "subtotal", "soma"),
    "nl": ("totaal", "subtotaal", "eindtotaal", "som"),
    "sv": ("totalt", "summa", "delsumma", "total"),
    "da": ("total", "i alt", "sum", "subtotal", "totalt"),
    "no": ("totalt", "sum", "i alt", "delsum"),
    "pl": ("razem", "suma", "ogółem", "łącznie", "suma końcowa"),
    "tr": ("toplam", "genel toplam", "ara toplam"),
    "cs": ("celkem", "součet", "mezisoučet", "úhrnem"),
    "fi": ("yhteensä", "summa", "kaikki yhteensä", "välisumma"),
    "ja": ("合計", "総計", "総合計", "小計", "計"),
    "zh": ("合计", "合計", "总计", "總計", "小计", "小計", "总和", "總和"),
    "ko": ("합계", "총계", "총합", "소계"),
    "hi": ("कुल", "योग", "कुल योग", "उप-योग"),
    "ru": ("итого", "всего", "сумма", "общий итог", "промежуточный итог"),
    "uk": ("разом", "всього", "усього", "підсумок", "сума"),
    "ar": ("المجموع", "مجموع", "الإجمالي", "إجمالي", "المجموع الكلي"),
    "he": ('סה"כ', "סה״כ", "סך הכל", "סך הכול", "סיכום", "סכום"),
    "el": ("σύνολο", "σύνολα", "γενικό σύνολο", "άθροισμα", "μερικό σύνολο"),
    "ro": ("total", "totaluri", "total general", "subtotal", "sumă"),
    "hu": ("összesen", "összeg", "végösszeg", "részösszeg", "mindösszesen"),
    "id": ("jumlah", "total", "jumlah total", "subtotal"),
    "vi": ("tổng", "tổng cộng", "tổng số", "cộng"),
    "th": ("รวม", "ยอดรวม", "รวมทั้งสิ้น", "รวมทั้งหมด"),
}

# ---------------------------------------------------------------- units (a row of units under the header)

UNITS: dict[str, tuple[str, ...]] = {
    "any": (
        "kg", "g", "mg", "t", "km", "m", "cm", "mm", "l", "ml", "cl", "dl", "m2", "m3", "m²", "m³", "°c", "°f", "%",
        "h", "min", "s", "kwh", "mwh", "w", "kw", "#",
    ),
    "en": (
        "lb", "lbs", "oz", "ton", "tons", "tonne", "tonnes", "mi", "mile", "miles", "in", "inch", "inches", "ft", "yd",
        "gal", "litre", "litres", "liter", "liters", "unit", "units", "each", "ea", "pc", "pcs", "piece", "pieces",
        "carton", "cartons", "case", "cases", "pallet", "pallets", "box", "boxes", "day", "days", "hr", "hrs",
        "hour", "hours", "mins", "minute", "minutes", "sec", "secs", "week", "weeks", "month", "months", "year",
        "years", "qty", "count", "sqft", "cbm", "teu", "pct", "percent",
    ),
    "de": ("stk", "stk.", "stück", "std", "std.", "stunden", "tag", "tage", "woche", "wochen", "monat", "monate",
           "jahr", "jahre", "prozent", "karton", "palette", "paletten", "kiste", "kisten"),
    "fr": ("pièce", "pièces", "pce", "heure", "heures", "jour", "jours", "semaine", "semaines", "mois", "année",
           "années", "litre", "litres", "palette", "palettes", "unité", "unités"),
    "es": ("unidad", "unidades", "ud", "uds", "pieza", "piezas", "hora", "horas", "día", "días", "semana", "semanas",
           "mes", "meses", "año", "años", "litro", "litros", "caja", "cajas"),
    "it": ("pezzo", "pezzi", "pz", "giorno", "giorni", "settimana", "settimane", "mese", "mesi", "anno", "anni",
           "litri", "unità"),
    "pt": ("unidade", "unidades", "peça", "peças", "dia", "dias", "mês", "ano", "anos", "caixa", "caixas"),
    "nl": ("stuk", "stuks", "uur", "uren", "dag", "dagen", "weken", "maand", "maanden", "jaar", "doos", "dozen"),
    "sv": ("styck", "timme", "timmar", "dagar", "vecka", "veckor", "månad", "månader", "år"),
    "da": ("stykke", "stykker", "timer", "dage", "uge", "uger", "måned", "måneder"),
    "no": ("stykk", "dager", "uke", "uker", "måneder"),
    "pl": ("szt", "szt.", "sztuk", "sztuki", "godz", "godz.", "godzina", "godziny", "dni", "tydzień", "tygodnie",
           "miesiąc", "miesiące", "rok", "lata", "litr", "litry"),
    "tr": ("adet", "saat", "gün", "hafta", "yıl", "litre", "koli"),
    "cs": ("ks", "kus", "kusy", "hod", "hod.", "hodina", "hodiny", "dny", "dní", "týden", "týdny", "měsíc", "roky",
           "litry"),
    "fi": ("kpl", "kappale", "tunti", "tuntia", "päivä", "päivää", "viikko", "viikkoa", "kuukausi", "vuosi", "litra",
           "litraa"),
}  # fmt: skip

# ---------------------------------------------------------------- months and weekdays

# Per language, one entry per month: its name, the forms dates write it in (genitive, partitive)
# and its abbreviations. A word that two languages give different months is left out.
MONTHS: dict[str, tuple[tuple[str, ...], ...]] = {
    "en": (("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
           ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"), ("october", "oct"), ("november", "nov"),
           ("december", "dec")),
    "de": (("januar", "jan", "jänner", "jän"), ("februar", "feb", "feber"), ("märz", "mär", "mrz", "maerz"),
           ("april", "apr"), ("mai",), ("juni", "jun"), ("juli", "jul"), ("august", "aug"), ("september", "sep", "sept"),
           ("oktober", "okt"), ("november", "nov"), ("dezember", "dez")),
    "fr": (("janvier", "janv"), ("février", "févr", "fév"), ("mars",), ("avril", "avr"), ("mai",), ("juin",),
           ("juillet", "juil"), ("août",), ("septembre", "sept"), ("octobre", "oct"), ("novembre", "nov"),
           ("décembre", "déc")),
    "es": (("enero", "ene"), ("febrero", "feb"), ("marzo", "mar"), ("abril", "abr"), ("mayo", "may"), ("junio", "jun"),
           ("julio", "jul"), ("agosto", "ago"), ("septiembre", "setiembre", "sep", "sept", "set"), ("octubre", "oct"),
           ("noviembre", "nov"), ("diciembre", "dic")),
    "it": (("gennaio", "gen"), ("febbraio", "feb"), ("marzo", "mar"), ("aprile", "apr"), ("maggio", "mag"),
           ("giugno", "giu"), ("luglio", "lug"), ("agosto", "ago"), ("settembre", "set"), ("ottobre", "ott"),
           ("novembre", "nov"), ("dicembre", "dic")),
    "pt": (("janeiro", "jan"), ("fevereiro", "fev"), ("março", "mar"), ("abril", "abr"), ("maio", "mai"),
           ("junho", "jun"), ("julho", "jul"), ("agosto", "ago"), ("setembro", "set"), ("outubro", "out"),
           ("novembro", "nov"), ("dezembro", "dez")),
    "nl": (("januari", "jan"), ("februari", "feb"), ("maart", "mrt", "mar"), ("april", "apr"), ("mei",),
           ("juni", "jun"), ("juli", "jul"), ("augustus", "aug"), ("september", "sep", "sept"), ("oktober", "okt"),
           ("november", "nov"), ("december", "dec")),
    "sv": (("januari", "jan"), ("februari", "feb"), ("mars", "mar"), ("april", "apr"), ("maj",), ("juni", "jun"),
           ("juli", "jul"), ("augusti", "aug"), ("september", "sep"), ("oktober", "okt"), ("november", "nov"),
           ("december", "dec")),
    "da": (("januar", "jan"), ("februar", "feb"), ("marts", "mar"), ("april", "apr"), ("maj",), ("juni", "jun"),
           ("juli", "jul"), ("august", "aug"), ("september", "sep"), ("oktober", "okt"), ("november", "nov"),
           ("december", "dec")),
    "no": (("januar", "jan"), ("februar", "feb"), ("mars", "mar"), ("april", "apr"), ("mai",), ("juni", "jun"),
           ("juli", "jul"), ("august", "aug"), ("september", "sep"), ("oktober", "okt"), ("november", "nov"),
           ("desember", "des")),
    "pl": (("styczeń", "stycznia", "sty"), ("luty", "lutego", "lut"), ("marzec", "marca", "mar"),
           ("kwiecień", "kwietnia", "kwi"), ("maj", "maja"), ("czerwiec", "czerwca", "cze"), ("lipiec", "lipca", "lip"),
           ("sierpień", "sierpnia", "sie"), ("wrzesień", "września", "wrz"), ("październik", "października", "paź"),
           ("listopad", "listopada", "lis"), ("grudzień", "grudnia", "gru")),
    "tr": (("ocak", "oca"), ("şubat", "şub"), ("mart", "mar"), ("nisan", "nis"), ("mayıs", "may"), ("haziran", "haz"),
           ("temmuz", "tem"), ("ağustos", "ağu"), ("eylül", "eyl"), ("ekim", "eki"), ("kasım", "kas"),
           ("aralık", "ara")),
    "cs": (("leden", "ledna", "led"), ("únor", "února", "úno"), ("březen", "března", "bře"), ("duben", "dubna", "dub"),
           ("květen", "května", "kvě"), ("červen", "června", "čvn"), ("červenec", "července", "čvc"),
           ("srpen", "srpna", "srp"), ("září", "zář"), ("říjen", "října", "říj"), ("listopad", "listopadu", "lis"),
           ("prosinec", "prosince", "pro")),
    "fi": (("tammikuu", "tammikuuta", "tammi"), ("helmikuu", "helmikuuta", "helmi"),
           ("maaliskuu", "maaliskuuta", "maalis"), ("huhtikuu", "huhtikuuta", "huhti"),
           ("toukokuu", "toukokuuta", "touko"), ("kesäkuu", "kesäkuuta", "kesä"), ("heinäkuu", "heinäkuuta", "heinä"),
           ("elokuu", "elokuuta", "elo"), ("syyskuu", "syyskuuta", "syys"), ("lokakuu", "lokakuuta", "loka"),
           ("marraskuu", "marraskuuta", "marras"), ("joulukuu", "joulukuuta", "joulu")),
    # Japanese, Chinese and Korean write months with digits and a marker (3月, 3월: DATE_MARKED); the names
    # in letters (三月, 삼월) are read too. A name of several words or with points inside (tháng ba,
    # كانون الثاني, มี.ค.) is read as one phrase.
    "ja": (("一月", "1月"), ("二月", "2月"), ("三月", "3月"), ("四月", "4月"), ("五月", "5月"), ("六月", "6月"),
           ("七月", "7月"), ("八月", "8月"), ("九月", "9月"), ("十月", "10月"), ("十一月", "11月"), ("十二月", "12月")),
    "zh": (("一月", "1月"), ("二月", "2月"), ("三月", "3月"), ("四月", "4月"), ("五月", "5月"), ("六月", "6月"),
           ("七月", "7月"), ("八月", "8月"), ("九月", "9月"), ("十月", "10月"), ("十一月", "11月"), ("十二月", "12月")),
    "ko": (("1월", "일월"), ("2월", "이월"), ("3월", "삼월"), ("4월", "사월"), ("5월", "오월"), ("6월", "유월"),
           ("7월", "칠월"), ("8월", "팔월"), ("9월", "구월"), ("10월", "시월"), ("11월", "십일월"), ("12월", "십이월")),
    "hi": (("जनवरी",), ("फ़रवरी", "फरवरी"), ("मार्च",), ("अप्रैल", "अप्रेल"), ("मई",), ("जून",), ("जुलाई",), ("अगस्त",),
           ("सितंबर", "सितम्बर"), ("अक्टूबर", "अक्तूबर"), ("नवंबर", "नवम्बर"), ("दिसंबर", "दिसम्बर")),
    "ru": (("январь", "января", "янв"), ("февраль", "февраля", "фев", "февр"), ("март", "марта", "мар"),
           ("апрель", "апреля", "апр"), ("май", "мая"), ("июнь", "июня", "июн"), ("июль", "июля", "июл"),
           ("август", "августа", "авг"), ("сентябрь", "сентября", "сен", "сент"), ("октябрь", "октября", "окт"),
           ("ноябрь", "ноября", "ноя", "нояб"), ("декабрь", "декабря", "дек")),
    "uk": (("січень", "січня", "січ"), ("лютий", "лютого", "лют"), ("березень", "березня", "бер"),
           ("квітень", "квітня", "квіт"), ("травень", "травня", "трав"), ("червень", "червня", "черв"),
           ("липень", "липня", "лип"), ("серпень", "серпня", "серп"), ("вересень", "вересня", "вер"),
           ("жовтень", "жовтня", "жовт"), ("листопад", "листопада", "лист"), ("грудень", "грудня", "груд")),
    "ar": (("يناير", "كانون الثاني"), ("فبراير", "شباط"), ("مارس", "آذار"), ("أبريل", "إبريل", "ابريل", "نيسان"),
           ("مايو", "أيار"), ("يونيو", "يونيه", "حزيران"), ("يوليو", "يوليه", "تموز"), ("أغسطس", "اغسطس", "آب"),
           ("سبتمبر", "أيلول"), ("أكتوبر", "اكتوبر", "تشرين الأول"), ("نوفمبر", "تشرين الثاني"),
           ("ديسمبر", "كانون الأول")),
    "he": (("ינואר",), ("פברואר",), ("מרץ", "מרס"), ("אפריל",), ("מאי",), ("יוני",), ("יולי",), ("אוגוסט",),
           ("ספטמבר",), ("אוקטובר",), ("נובמבר",), ("דצמבר",)),
    "el": (("ιανουάριος", "ιανουαρίου", "ιαν"), ("φεβρουάριος", "φεβρουαρίου", "φεβ"), ("μάρτιος", "μαρτίου", "μαρ"),
           ("απρίλιος", "απριλίου", "απρ"), ("μάιος", "μαΐου", "μαΐ", "μαι"), ("ιούνιος", "ιουνίου", "ιουν"),
           ("ιούλιος", "ιουλίου", "ιουλ"), ("αύγουστος", "αυγούστου", "αυγ"), ("σεπτέμβριος", "σεπτεμβρίου", "σεπ"),
           ("οκτώβριος", "οκτωβρίου", "οκτ"), ("νοέμβριος", "νοεμβρίου", "νοε"), ("δεκέμβριος", "δεκεμβρίου", "δεκ")),
    "ro": (("ianuarie", "ian"), ("februarie", "feb"), ("martie", "mar"), ("aprilie", "apr"), ("mai",),
           ("iunie", "iun"), ("iulie", "iul"), ("august", "aug"), ("septembrie", "sep", "sept"), ("octombrie", "oct"),
           ("noiembrie", "nov"), ("decembrie", "dec")),
    "hu": (("január", "jan"), ("február", "febr", "feb"), ("március", "márc", "mar"), ("április", "ápr", "apr"),
           ("május", "máj"), ("június", "jún"), ("július", "júl"), ("augusztus", "aug"),
           ("szeptember", "szept", "szep"), ("október", "okt"), ("november", "nov"), ("december", "dec")),
    "id": (("januari", "jan"), ("februari", "feb"), ("maret", "mar"), ("april", "apr"), ("mei",), ("juni", "jun"),
           ("juli", "jul"), ("agustus", "agu", "agt"), ("september", "sep", "sept"), ("oktober", "okt"),
           ("november", "nov", "nopember", "nop"), ("desember", "des")),
    "vi": (("tháng một", "tháng giêng"), ("tháng hai",), ("tháng ba",), ("tháng tư",), ("tháng năm",), ("tháng sáu",),
           ("tháng bảy",), ("tháng tám",), ("tháng chín",), ("tháng mười",), ("tháng mười một",),
           ("tháng mười hai", "tháng chạp")),
    "th": (("มกราคม", "ม.ค."), ("กุมภาพันธ์", "ก.พ."), ("มีนาคม", "มี.ค."), ("เมษายน", "เม.ย."), ("พฤษภาคม", "พ.ค."),
           ("มิถุนายน", "มิ.ย."), ("กรกฎาคม", "ก.ค."), ("สิงหาคม", "ส.ค."), ("กันยายน", "ก.ย."), ("ตุลาคม", "ต.ค."),
           ("พฤศจิกายน", "พ.ย."), ("ธันวาคม", "ธ.ค.")),
}  # fmt: skip

# Monday first. A word that is also a month word ("mar" is Tuesday in Spanish) or two different
# days is left out.
WEEKDAYS: dict[str, tuple[tuple[str, ...], ...]] = {
    "en": (("monday", "mon"), ("tuesday", "tue", "tues"), ("wednesday", "wed"), ("thursday", "thu", "thur", "thurs"),
           ("friday", "fri"), ("saturday", "sat"), ("sunday", "sun")),
    "de": (("montag", "mo"), ("dienstag", "di"), ("mittwoch", "mi"), ("donnerstag", "do"), ("freitag", "fr"),
           ("samstag", "sonnabend", "sa"), ("sonntag", "so")),
    "fr": (("lundi", "lun"), ("mardi",), ("mercredi", "mer"), ("jeudi", "jeu"), ("vendredi", "ven"), ("samedi", "sam"),
           ("dimanche", "dim")),
    "es": (("lunes", "lun"), ("martes",), ("miércoles", "mié"), ("jueves", "jue"), ("viernes", "vie"),
           ("sábado", "sáb"), ("domingo", "dom")),
    "it": (("lunedì", "lun"), ("martedì",), ("mercoledì", "mer"), ("giovedì", "gio"), ("venerdì", "ven"),
           ("sabato", "sab"), ("domenica", "dom")),
    "pt": (("segunda", "seg"), ("terça", "ter"), ("quarta", "qua"), ("quinta", "qui"), ("sexta", "sex"),
           ("sábado", "sáb"), ("domingo", "dom")),
    "nl": (("maandag", "ma"), ("dinsdag", "di"), ("woensdag", "wo"), ("donderdag", "do"), ("vrijdag", "vr"),
           ("zaterdag", "za"), ("zondag", "zo")),
    "sv": (("måndag", "mån"), ("tisdag", "tis"), ("onsdag", "ons"), ("torsdag", "tors"), ("fredag", "fre"),
           ("lördag", "lör"), ("söndag", "sön")),
    "da": (("mandag", "man"), ("tirsdag", "tir"), ("onsdag", "ons"), ("torsdag", "tor"), ("fredag", "fre"),
           ("lørdag", "lør"), ("søndag", "søn")),
    "no": (("mandag", "man"), ("tirsdag", "tir"), ("onsdag", "ons"), ("torsdag", "tor"), ("fredag", "fre"),
           ("lørdag", "lør"), ("søndag", "søn")),
    "pl": (("poniedziałek", "pon"), ("wtorek", "wt"), ("środa", "śr"), ("czwartek", "czw"), ("piątek", "pt"),
           ("sobota", "sob"), ("niedziela", "niedz")),
    "tr": (("pazartesi", "pzt"), ("salı", "sal"), ("çarşamba", "çar"), ("perşembe", "per"), ("cuma", "cum"),
           ("cumartesi", "cmt"), ("pazar", "paz")),
    "cs": (("pondělí", "po"), ("úterý", "út"), ("středa", "st"), ("čtvrtek", "čt"), ("pátek", "pá"), ("sobota",),
           ("neděle", "ne")),
    "fi": (("maanantai", "ma"), ("tiistai", "ti"), ("keskiviikko", "ke"), ("torstai", "to"), ("perjantai", "pe"),
           ("lauantai", "la"), ("sunnuntai", "su")),
    "ja": (("月曜日", "月曜"), ("火曜日", "火曜"), ("水曜日", "水曜"), ("木曜日", "木曜"), ("金曜日", "金曜"),
           ("土曜日", "土曜"), ("日曜日", "日曜")),
    "zh": (("星期一", "周一", "週一", "礼拜一", "禮拜一"), ("星期二", "周二", "週二", "礼拜二", "禮拜二"),
           ("星期三", "周三", "週三", "礼拜三", "禮拜三"), ("星期四", "周四", "週四", "礼拜四", "禮拜四"),
           ("星期五", "周五", "週五", "礼拜五", "禮拜五"), ("星期六", "周六", "週六", "礼拜六", "禮拜六"),
           ("星期日", "星期天", "周日", "週日", "礼拜日", "礼拜天", "禮拜日", "禮拜天")),
    "ko": (("월요일",), ("화요일",), ("수요일",), ("목요일",), ("금요일",), ("토요일",), ("일요일",)),
    "hi": (("सोमवार", "सोम"), ("मंगलवार", "मंगल"), ("बुधवार", "बुध"), ("गुरुवार", "बृहस्पतिवार", "गुरु"),
           ("शुक्रवार", "शुक्र"), ("शनिवार", "शनि"), ("रविवार", "रवि")),
    "ru": (("понедельник", "пн"), ("вторник", "вт"), ("среда", "ср"), ("четверг", "чт"), ("пятница", "пт"),
           ("суббота", "сб"), ("воскресенье", "вс")),
    "uk": (("понеділок", "пн"), ("вівторок", "вт"), ("середа", "ср"), ("четвер", "чт"),
           ("п\N{MODIFIER LETTER APOSTROPHE}ятниця", "п'ятниця", "пт"), ("субота", "сб"), ("неділя", "нд")),
    "ar": (("الاثنين", "الإثنين", "اثنين"), ("الثلاثاء", "ثلاثاء"), ("الأربعاء", "الاربعاء", "أربعاء"),
           ("الخميس", "خميس"), ("الجمعة", "جمعة"), ("السبت", "سبت"), ("الأحد", "الاحد", "أحد")),
    "he": (("שני", "יום שני"), ("שלישי", "יום שלישי"), ("רביעי", "יום רביעי"), ("חמישי", "יום חמישי"),
           ("שישי", "יום שישי"), ("שבת", "יום שבת"), ("ראשון", "יום ראשון")),
    "el": (("δευτέρα", "δευ"), ("τρίτη", "τρι"), ("τετάρτη", "τετ"), ("πέμπτη", "πεμ"), ("παρασκευή", "παρ"),
           ("σάββατο", "σαβ"), ("κυριακή", "κυρ")),
    "ro": (("luni",), ("marți", "marţi"), ("miercuri", "mie"), ("joi",), ("vineri", "vin"), ("sâmbătă", "sâm"),
           ("duminică", "dum")),
    "hu": (("hétfő",), ("kedd",), ("szerda", "sze"), ("csütörtök", "csüt"), ("péntek", "pént"), ("szombat", "szo"),
           ("vasárnap", "vas")),
    "id": (("senin", "sen"), ("selasa", "sel"), ("rabu", "rab"), ("kamis", "kam"), ("jumat", "jum"), ("sabtu", "sab"),
           ("minggu", "ahad")),
    "vi": (("thứ hai",), ("thứ ba",), ("thứ tư",), ("thứ năm",), ("thứ sáu",), ("thứ bảy",), ("chủ nhật", "cn")),
    "th": (("จันทร์", "วันจันทร์"), ("อังคาร", "วันอังคาร"), ("พุธ", "วันพุธ"), ("พฤหัสบดี", "วันพฤหัสบดี", "พฤหัส"),
           ("ศุกร์", "วันศุกร์"), ("เสาร์", "วันเสาร์"), ("อาทิตย์", "วันอาทิตย์")),
}  # fmt: skip

# Day names of one letter that are also the markers of a date (月 is Monday and the month, 日 Sunday and the
# day; 월 / 일 in Korean): read only in brackets after a date, "2026年3月25日(水)", never as a name elsewhere.
WEEKDAY_LETTERS: dict[str, tuple[tuple[str, ...], ...]] = {
    "ja": (("月",), ("火",), ("水",), ("木",), ("金",), ("土",), ("日",)),
    "zh": (("一",), ("二",), ("三",), ("四",), ("五",), ("六",), ("日", "天")),
    "ko": (("월",), ("화",), ("수",), ("목",), ("금",), ("토",), ("일",)),
}

# Numeric dates written with words: a strptime format with %Y %m %d per language. A marker of one letter may
# be written with spaces around it or none (2026年3月25日, 2026 年 3 月 25 日, 2026년 3월 25일).
DATE_MARKED: dict[str, tuple[str, ...]] = {
    "ja": ("%Y年%m月%d日",),
    "zh": ("%Y年%m月%d日",),
    "ko": ("%Y년 %m월 %d일",),
    "vi": ("ngày %d tháng %m năm %Y", "%d tháng %m năm %Y"),
}
# The ending of an ordinal day written before or after a month name: 1st March, March 2nd, 1er mars, 1º de marzo.
ORDINALS: dict[str, tuple[str, ...]] = {
    "en": ("st", "nd", "rd", "th"),
    "fr": ("er", "re", "ᵉʳ"),
    "es": ("º", "ª", ".º", ".ª", "°", "o"),
    "pt": ("º", "ª", ".º", ".ª", "°", "o"),
    "it": ("º", "°"),
    "nl": ("ste", "de", "e"),
    "sv": (":a", ":e"),
    "ru": ("-го",),
    "uk": ("-го",),
}
# Words between the day, the month and the year: 15 de marzo de 2026, 1st of March 2026.
DATE_LINKS: dict[str, tuple[str, ...]] = {
    "en": ("of",),
    "es": ("de",),
    "pt": ("de",),
}

# ---------------------------------------------------------------- currencies

# Letters written for a currency next to a number (a sign of the Unicode category Sc, such as
# € ₩ ₺ ₹, is a currency by its category and need not be listed). Two letters at least: one
# letter ("R", "K") is as often part of a code or a unit.
CURRENCY_SIGNS: tuple[str, ...] = (
    "kr", "kr.", "Kr", "Kr.", "zł", "Kč", "Ft", "lei", "лв", "лв.", "руб", "руб.", "Rp", "RM", "Rs", "Rs.", "Fr.",
    "SFr.", "S/", "Bs", "Bs.", "TL", "Lek", "Ls", "Lt", "дин", "ден",
)  # fmt: skip
# The currency a sign stands for, where one sign means one currency (else the sign is its own name).
CURRENCY_OF_SIGN: dict[str, str] = {
    "$": "USD", "US$": "USD", "CA$": "CAD", "C$": "CAD", "A$": "AUD", "AU$": "AUD", "NZ$": "NZD", "HK$": "HKD",
    "S$": "SGD", "R$": "BRL", "MX$": "MXN", "\N{EURO SIGN}": "EUR", "\N{POUND SIGN}": "GBP", "\N{YEN SIGN}": "JPY",
    "\N{INDIAN RUPEE SIGN}": "INR", "\N{WON SIGN}": "KRW", "\N{TURKISH LIRA SIGN}": "TRY", "\N{RUBLE SIGN}": "RUB",
    "\N{NEW SHEQEL SIGN}": "ILS", "\N{THAI CURRENCY SYMBOL BAHT}": "THB", "\N{DONG SIGN}": "VND",
    "\N{HRYVNIA SIGN}": "UAH", "\N{NAIRA SIGN}": "NGN", "\N{PESO SIGN}": "PHP", "\N{COLON SIGN}": "CRC",
    "\N{GUARANI SIGN}": "PYG", "\N{CEDI SIGN}": "GHS", "\N{TENGE SIGN}": "KZT", "\N{MANAT SIGN}": "AZN",
    "\N{LARI SIGN}": "GEL", "\N{KIP SIGN}": "LAK", "\N{TUGRIK SIGN}": "MNT", "ZŁ": "PLN", "KČ": "CZK", "FT": "HUF",
    "LEI": "RON", "TL": "TRY", "RP": "IDR", "RM": "MYR", "FR.": "CHF", "SFR.": "CHF",
}  # fmt: skip
# ISO 4217 codes in use; written in capitals next to a number they name its currency.
CURRENCY_CODES: tuple[str, ...] = tuple(
    """AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD CAD CDF
    CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ GYD HKD HNL
    HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL
    MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON
    RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS
    UAH UGX USD UYU UZS VES VND VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWG ZWL""".split()
)
SUBUNIT_SIGNS = "\N{CENT SIGN}\N{MILL SIGN}"  # Sc signs of a hundredth or a thousandth: "50¢" is not 50 of a currency

# ---------------------------------------------------------------- column names (the second signal)

# A name whose last word is one of these names an identifier (zip 02134, sku 000123) ...
ID_WORDS: dict[str, tuple[str, ...]] = {
    "en": ("id", "ids", "zip", "zipcode", "postcode", "postal", "sku", "upc", "ean", "isbn", "barcode", "uuid", "guid",
           "phone", "tel", "fax", "ssn", "ein", "vin", "account", "acct", "iban", "bic", "swift"),
    "de": ("plz", "postleitzahl", "kennung", "telefon", "handy", "konto", "steuernummer"),
    "fr": ("téléphone", "siret", "siren", "compte"),
    "es": ("teléfono", "dni", "nif", "cif", "cuenta"),
    "it": ("telefono", "conto"),
    "pt": ("telefone", "cep", "cpf", "cnpj", "conta"),
    "nl": ("telefoon", "bsn", "kvk", "rekening"),
    "sv": ("telefon", "konto"),
    "pl": ("pesel", "nip", "regon", "telefon", "konto"),
    "tr": ("telefon", "hesap"),
    "cs": ("ičo", "dič", "psč", "telefon", "účet"),
    "fi": ("puhelin", "tili", "hetu"),
}  # fmt: skip
# ... or, after another word, one of these ("order no", "Kunde Nr.", "numéro client" reversed)
ID_WORDS_AFTER: dict[str, tuple[str, ...]] = {
    "en": ("no", "nr", "num", "nbr", "number", "code", "key", "ref"),
    "de": ("nr", "nummer", "schlüssel", "code", "kennzeichen"),
    "fr": ("numéro", "num", "no", "code", "réf", "ref"),
    "es": ("número", "num", "núm", "nro", "código", "clave", "ref"),
    "it": ("numero", "num", "codice", "cod", "rif"),
    "pt": ("número", "num", "código", "cód", "ref"),
    "nl": ("nummer", "nr", "code", "sleutel"),
    "sv": ("nummer", "nr", "kod", "nyckel"),
    "da": ("nummer", "nr", "kode", "nøgle"),
    "no": ("nummer", "nr", "kode", "nøkkel"),
    "pl": ("numer", "nr", "kod", "klucz"),
    "tr": ("no", "numara", "numarası", "kod", "kodu"),
    "cs": ("číslo", "kód", "klíč"),
    "fi": ("numero", "nro", "tunnus", "koodi"),
}
# ... or, written first and followed by another word, one of these ("n° client", "Nr. Kunde")
ID_WORDS_FIRST: tuple[str, ...] = ("n°", "nº", "№", "#", "nr", "nro", "núm", "número", "numéro", "numero", "numer",
                                   "nummer", "číslo", "id", "code", "código", "codice", "kod", "kód")  # fmt: skip
ID_FIRST_NOT_BEFORE = ("of", "de", "des", "del", "di", "do", "da", "der", "van", "av", "af")  # "No. of units" counts
# ... or is one word that ends in one of these (languages that write compounds: "Kundennummer")
ID_ENDINGS: tuple[str, ...] = ("nummer", "numero", "nr", "schlüssel", "sleutel", "nyckel", "nøgle", "nøkkel",
                               "tunnus", "kennung")  # fmt: skip
# A name with one of these words (or one word ending in a long one: "Gesamtbetrag") names a quantity.
MEASURE_WORDS: dict[str, tuple[str, ...]] = {
    "en": ("amount", "amt", "revenue", "sales", "cost", "price", "qty", "quantity", "units", "total", "sum", "value",
           "volume", "weight", "count", "balance", "salary", "income", "spend", "budget", "population", "profit",
           "margin", "fee", "charge", "tax", "capacity", "demand", "inventory", "stock", "distance", "duration",
           "length", "height", "width", "size", "area", "score", "rate", "pct", "percent", "age", "hours", "minutes",
           "seconds", "days", "avg", "mean"),
    "de": ("menge", "anzahl", "betrag", "summe", "preis", "kosten", "umsatz", "gewicht", "wert", "stück", "bestand",
           "saldo", "gebühr", "steuer", "höhe", "breite", "länge", "dauer", "alter", "quote", "prozent", "gehalt"),
    "fr": ("montant", "quantité", "prix", "coût", "somme", "poids", "valeur", "nombre", "solde", "taux", "frais",
           "taxe", "durée", "âge", "chiffre", "salaire"),
    "es": ("cantidad", "importe", "monto", "precio", "coste", "costo", "suma", "peso", "valor", "saldo", "tasa",
           "tarifa", "ventas", "ingresos", "edad", "salario"),
    "it": ("quantità", "importo", "prezzo", "costo", "totale", "somma", "peso", "valore", "saldo", "tasso", "vendite",
           "età", "stipendio"),
    "pt": ("quantidade", "valor", "preço", "custo", "soma", "peso", "saldo", "taxa", "vendas", "receita", "idade",
           "salário"),
    "nl": ("aantal", "bedrag", "prijs", "kosten", "totaal", "som", "gewicht", "waarde", "saldo", "omzet", "salaris"),
    "sv": ("antal", "belopp", "pris", "kostnad", "summa", "vikt", "värde", "saldo", "lön"),
    "da": ("antal", "beløb", "pris", "vægt", "værdi", "saldo", "løn"),
    "no": ("antall", "beløp", "pris", "kostnad", "vekt", "verdi", "saldo", "lønn"),
    "pl": ("ilość", "kwota", "cena", "koszt", "suma", "waga", "wartość", "saldo", "pensja"),
    "tr": ("miktar", "adet", "tutar", "fiyat", "maliyet", "toplam", "ağırlık", "değer", "bakiye", "maaş"),
    "cs": ("množství", "počet", "částka", "cena", "náklady", "celkem", "hmotnost", "hodnota", "mzda"),
    "fi": ("määrä", "summa", "hinta", "kustannus", "paino", "arvo", "saldo", "lukumäärä", "palkka"),
}  # fmt: skip
# A name with one of these words names a date (a spreadsheet day number under it is a date).
DATE_WORDS: dict[str, tuple[str, ...]] = {
    "en": ("date", "dates", "day", "dt", "time", "timestamp", "datetime", "eta", "etd", "dob", "due", "deadline",
           "when", "created", "updated", "modified", "posted"),
    "de": ("datum", "tag", "zeit", "zeitpunkt", "termin", "geburtsdatum", "fällig"),
    "fr": ("date", "jour", "heure", "échéance"),
    "es": ("fecha", "día", "hora", "vencimiento"),
    "it": ("data", "giorno", "ora", "scadenza"),
    "pt": ("data", "dia", "hora", "vencimento"),
    "nl": ("datum", "dag", "tijd", "vervaldatum"),
    "sv": ("datum", "dag", "tid"),
    "da": ("dato", "dag", "tid"),
    "no": ("dato", "dag", "tid"),
    "pl": ("data", "dzień", "czas", "termin"),
    "tr": ("tarih", "gün", "zaman", "saat"),
    "cs": ("datum", "den", "čas", "termín"),
    "fi": ("päivämäärä", "pvm", "päivä", "aika"),
}  # fmt: skip
DATE_ENDINGS: tuple[str, ...] = ("datum", "dato", "tarih", "päivämäärä", "zeit")  # compounds: "Lieferdatum"
DATE_LAST_WORDS = ("at", "on")  # "shipped at", "paid on"

# ---------------------------------------------------------------- folding


_FOLD_EXTRA = str.maketrans({"ı": "i", "ł": "l", "ø": "o", "đ": "d", "ß": "ss", "æ": "ae", "œ": "oe", "þ": "th"})


def norm(text: str) -> str:
    """Lower case, NFC."""
    return unicodedata.normalize("NFC", str(text)).lower()


def _accented(base: str) -> bool:
    """True for a letter of the Latin, Greek or Cyrillic alphabets, whose accents `fold` drops; the marks of other
    scripts (Devanagari vowel signs, Thai tone marks, Arabic hamza, kana voicing) are part of their letters."""
    code = ord(base)
    return code < 0x0530 or 0x1E00 <= code < 0x2000


def fold(text: str) -> str:
    """Lower case, accents dropped: "Hayır" -> "hayir", "Łącznie" -> "lacznie", "Größe" -> "grosse", "Όχι" -> "οχι".
    Marks of scripts other than Latin, Greek and Cyrillic stay ("ไม่" is not "ไม", the word for wood without its tone)."""
    decomposed = unicodedata.normalize("NFKD", norm(text).translate(_FOLD_EXTRA))
    kept: list[str] = []
    for ch in decomposed:
        if unicodedata.combining(ch) and kept and _accented(kept[-1]):
            continue
        kept.append(ch)
    return unicodedata.normalize("NFC", "".join(kept))


def _forms(words: Any) -> list[str]:
    """Each word lower-cased, and its folded spelling as well when that differs; a Greek word that ends in ς also
    with σ, as lower case is written by tools that do not know the final sigma."""
    found: list[str] = []
    for word in words:
        for form in (norm(word).strip(), fold(word).strip()):
            for spelled in (form, form[:-1] + "σ" if form.endswith("ς") else ""):
                if spelled and spelled not in found:
                    found.append(spelled)
    return found


# ---------------------------------------------------------------- the merged table


@dataclass(frozen=True)
class Words:
    yes: frozenset[str]  # long yes / true words, lower case (folded spellings too)
    no: frozenset[str]
    short_yes: frozenset[str]  # one-letter forms read when a column is set to Yes/No
    short_no: frozenset[str]
    blanks: tuple[str, ...]  # lower case
    totals: tuple[str, ...]  # lower case, longest first
    units: frozenset[str]
    months: dict[str, int]  # word (lower case, also with a trailing ".") -> 1..12
    weekdays: dict[str, int]  # word -> 1..7 (Monday 1)
    currency_signs: tuple[str, ...]  # as written (case kept), longest first
    currency_codes: frozenset[str]  # upper case
    currency_of_sign: dict[str, str]  # sign in upper case -> code
    id_last: frozenset[str]
    id_after: frozenset[str]
    id_first: frozenset[str]
    id_endings: tuple[str, ...]
    measure: frozenset[str]
    date_words: frozenset[str]
    date_endings: tuple[str, ...]
    source: str | None  # the user's file, when one was read
    # (yes words, no words) of each language, then of the user's file: a column needs one of each from one group
    yes_no_groups: tuple[tuple[frozenset[str], frozenset[str]], ...] = ()
    user_yes_no: frozenset[str] = frozenset()  # the user's own yes / no words: they pair with any language's
    weekday_letters: frozenset[str] = frozenset()  # one-letter day names read only in brackets after a date
    ordinals: tuple[str, ...] = ()  # endings of an ordinal day, longest first
    date_marked: tuple[str, ...] = ()  # numeric dates with words, as strptime formats
    date_links: tuple[str, ...] = ()  # words between day, month and year
    letters: tuple[str, ...] = ()  # the user's alphabets: letters beyond a-z, most frequent first (app/code_pages.py)


def _flat(table: dict[str, tuple[str, ...]]) -> list[str]:
    return [word for words in table.values() for word in words]


def _numbered(table: dict[str, tuple[tuple[str, ...], ...]], extra: dict[int, list[str]], others: set[str]) -> dict[str, int]:
    """word -> number (1-based) over every language; words with two numbers, or in `others`, are left out."""
    seen: dict[str, set[int]] = {}
    for entries in table.values():
        for number, words in enumerate(entries, start=1):
            for word in _forms(words):
                seen.setdefault(word, set()).add(number)
    for number, words in extra.items():
        for word in _forms(words):
            seen.setdefault(word, set()).add(number)
    found = {word: next(iter(numbers)) for word, numbers in seen.items() if len(numbers) == 1 and word not in others}
    found.update({word + ".": number for word, number in list(found.items()) if not word.endswith(".")})
    return found


_KEYS = {
    "yes", "no", "blanks", "totals", "units", "months", "weekdays", "currency_signs", "currency_codes", "id_words",
    "id_endings", "measure_words", "date_words", "ordinals", "date_marked",
    "letters",  # agent readers: alphabets that help tell a file's code page (app/code_pages.py)
}  # fmt: skip


class WordsFileError(ValueError):
    """The user's word file cannot be used; the message is a plain sentence."""


def _read_user(path: Path) -> dict:
    """The user's word file, checked; WordsFileError with a sentence otherwise."""
    where = f"The word file {path} (setting {_setting_said()})"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as exc:
        raise WordsFileError(f"{where} cannot be read: {exc.strerror or exc}.") from None
    except ValueError as exc:
        raise WordsFileError(f"{where} is not JSON: {exc}.") from None
    if not isinstance(data, dict):
        raise WordsFileError(f"{where} must hold one object, such as {{\"yes\": [\"jo\"], \"no\": [\"nä\"]}}.")
    unknown = sorted(set(data) - _KEYS)
    if unknown:
        raise WordsFileError(f"{where} has keys this app does not know: {', '.join(unknown)}. Known: {', '.join(sorted(_KEYS))}.")

    def words(key: str, value: Any) -> list[str]:
        if not isinstance(value, list) or not all(isinstance(word, str) and 0 < len(word.strip()) <= 40 for word in value):
            raise WordsFileError(f'{where}: "{key}" must be a list of words of 1 to 40 characters.')
        return [word.strip() for word in value]

    clean: dict[str, Any] = {}
    for key, value in data.items():
        if key in ("months", "weekdays"):
            top = 12 if key == "months" else 7
            if not isinstance(value, dict) or not all(str(k).isdigit() and 1 <= int(k) <= top for k in value):
                raise WordsFileError(f'{where}: "{key}" must map the numbers 1 to {top} to lists of words.')
            clean[key] = {int(k): words(f"{key} {k}", v) for k, v in value.items()}
        else:
            clean[key] = words(key, value)
    bad_codes = [code for code in clean.get("currency_codes", []) if not (len(code) == 3 and code.isalpha() and code.isupper())]
    if bad_codes:
        raise WordsFileError(f"{where}: currency codes are three capital letters; {', '.join(bad_codes)} is not.")
    both = sorted(set(_forms(clean.get("yes", []))) & set(_forms(clean.get("no", []))))
    if both:
        raise WordsFileError(f"{where}: {', '.join(both)} cannot be both a yes and a no word.")
    marked = [fmt for fmt in clean.get("date_marked", []) if not all(part in fmt for part in ("%Y", "%m", "%d"))]
    if marked:
        raise WordsFileError(f'{where}: "date_marked" formats name %Y, %m and %d; {", ".join(marked)} does not.')
    return clean


def _build(path: Path | None) -> Words:
    user = _read_user(path) if path is not None else {}
    yes = set(_forms(word for long, _ in YES_NO.values() for word in long)) | set(_forms(user.get("yes", [])))
    no = set(_forms(word for _, long in YES_NO.values() for word in long)) | set(_forms(user.get("no", [])))
    clash = yes & no
    if clash and user:
        raise WordsFileError(f"The word file {path} (setting {_setting_said()}): {', '.join(sorted(clash))} cannot be both a yes and a no word.")
    short_yes = {word for short, _ in SHORT_YES_NO.values() for word in short}
    short_no = {word for _, short in SHORT_YES_NO.values() for word in short}
    short_yes, short_no = short_yes - short_no - yes - no, short_no - short_yes - yes - no
    months = _numbered(MONTHS, user.get("months", {}), set())
    weekdays = _numbered(WEEKDAYS, user.get("weekdays", {}), set(months))
    signs = [*CURRENCY_SIGNS, *user.get("currency_signs", [])]
    endings = [*ID_ENDINGS, *(word for word in user.get("id_endings", []))]
    measure = [*_flat(MEASURE_WORDS), *user.get("measure_words", [])]
    return Words(
        yes=frozenset(yes - clash),
        no=frozenset(no - clash),
        short_yes=frozenset(short_yes),
        short_no=frozenset(short_no),
        blanks=tuple(dict.fromkeys(_forms([*_flat(BLANKS), *user.get("blanks", [])]))),
        totals=tuple(sorted(set(_forms([*_flat(TOTALS), *user.get("totals", [])])), key=lambda w: (-len(w), w))),
        units=frozenset(_forms([*_flat(UNITS), *user.get("units", [])])),
        months=months,
        weekdays=weekdays,
        currency_signs=tuple(sorted(dict.fromkeys(signs), key=lambda s: (-len(s), s))),
        currency_codes=frozenset([*CURRENCY_CODES, *user.get("currency_codes", [])]),
        currency_of_sign=dict(CURRENCY_OF_SIGN),
        id_last=frozenset(_forms([*_flat(ID_WORDS), *user.get("id_words", [])])),
        id_after=frozenset(_forms(_flat(ID_WORDS_AFTER))),
        id_first=frozenset(_forms(ID_WORDS_FIRST)),
        id_endings=tuple(_forms(endings)),
        measure=frozenset(_forms(measure)),
        date_words=frozenset(_forms([*_flat(DATE_WORDS), *user.get("date_words", [])])),
        date_endings=tuple(_forms(DATE_ENDINGS)),
        source=str(path) if path is not None else None,
        yes_no_groups=_yes_no_groups(user, clash),
        user_yes_no=frozenset(_forms([*user.get("yes", []), *user.get("no", [])])) - clash,
        weekday_letters=frozenset(_forms(word for days in WEEKDAY_LETTERS.values() for day in days for word in day)),
        ordinals=tuple(sorted({norm(w).strip() for w in [*_flat(ORDINALS), *user.get("ordinals", [])]} - {""}, key=lambda w: (-len(w), w))),
        date_marked=tuple(dict.fromkeys([*_flat(DATE_MARKED), *user.get("date_marked", [])])),
        date_links=tuple(dict.fromkeys(_forms(_flat(DATE_LINKS)))),
        letters=tuple(dict.fromkeys(norm(word).replace(" ", "") for word in user.get("letters", []))),  # agent readers
    )


def _yes_no_groups(user: dict, clash: set[str]) -> tuple[tuple[frozenset[str], frozenset[str]], ...]:
    """(yes words, no words) per language, one-letter forms that make a column Yes/No by themselves (y / n, t / f)
    with English; the words two languages give opposite meanings are left out, as in `Words.yes`."""
    groups = []
    for language, (yes, no) in YES_NO.items():
        extra = ({"y", "t"}, {"n", "f"}) if language == "en" else (set(), set())
        groups.append((frozenset(set(_forms(yes)) - clash) | extra[0], frozenset(set(_forms(no)) - clash) | extra[1]))
    if user.get("yes") or user.get("no"):
        groups.append((frozenset(set(_forms(user.get("yes", []))) - clash), frozenset(set(_forms(user.get("no", []))) - clash)))
    return tuple(groups)


def _setting_said() -> str:
    """The setting of the word file as a message names it: AUGER_WORDS (or the old name the value came from)."""
    from app.setting_names import said

    return said("WORDS")


def _setting() -> Path | None:
    try:
        from app.config import WORDS_FILE  # the setting lives with the others
    except ImportError:  # app.config without the block yet
        from app.setting_names import get  # AUGER_WORDS, or its old name

        WORDS_FILE = get("WORDS")  # noqa: N806
    return Path(WORDS_FILE).expanduser() if WORDS_FILE else None


_TABLE: Words | None = None


def reload(path: Path | str | None = None) -> Words:
    """Build the lists again: from `path` when given (WordsFileError when it cannot be used), else
    from the setting AUGER_WORDS (config.BadSetting then, which stops the app with the sentence)."""
    global _TABLE
    if path is not None:
        _TABLE = _build(Path(path))
        return _TABLE
    try:
        _TABLE = _build(_setting())
    except WordsFileError as exc:
        from app.config import BadSetting

        raise BadSetting(f"{exc} Fix the file or remove the setting, then start Auger again.") from None
    return _TABLE


def table() -> Words:
    """The merged lists, built on first use."""
    return _TABLE if _TABLE is not None else reload()
