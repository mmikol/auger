"""Import and type detection for data of any language and layout (generality wave, agent "types").

Each rule has the battery's case (tests/validation/generality) somewhere else and cases of its own here,
in languages and layouts the battery does not have: Polish, Turkish, Czech, Finnish, Dutch, Portuguese,
Danish, Italian, Hebrew shekels, Czech koruna, Indian lakh, IANA zone names, a units row in German, a
totals row in Polish, three blocks on one sheet. Every expected value is worked out here with Python's
own datetime / arithmetic, not read back from the app.
"""

from __future__ import annotations

import datetime as dt
import io
import json

import duckdb
import pytest

from app import infer, ingest, locale_words as lw, readers, typeparse as tp
from app.config import BadSetting, limits
from app.errors import UserError
from app.sqlutil import cell, qi
from tests.helpers import table


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(":memory:", config={"threads": 2, "memory_limit": "1GB"})
    con.execute("SET TimeZone = 'UTC'")
    return con


@pytest.fixture()
def con():
    con = connect()
    yield con
    con.close()


def load(con, columns: dict[str, list]) -> None:
    names = list(columns)
    con.execute(f"CREATE OR REPLACE TABLE t ({', '.join(f'{qi(n)} VARCHAR' for n in names)}, __rid BIGINT)")
    rows = [[*values, i + 1] for i, values in enumerate(zip(*columns.values()))]
    if rows:
        con.executemany(f"INSERT INTO t VALUES ({', '.join('?' for _ in range(len(names) + 1))})", rows)


def run(con, columns: dict[str, list], delimiter: str | None = None) -> dict:
    load(con, columns)
    return infer.infer_types(con.cursor(), "t", list(columns), delimiter=delimiter)


def read(con, name: str, spec: dict) -> list:
    return [row[0] for row in con.execute(f"SELECT {tp.parse_sql(qi(name), spec)} FROM t ORDER BY __rid").fetchall()]


def kinds(out: dict, col: str) -> list[str]:
    return [note["kind"] for note in out["notes"] if note["col"] == col]


def drop(case, name: str, content: bytes) -> dict:
    return ingest.add_files(case, [(name, io.BytesIO(content))])


# ---------------------------------------------------------------- the word module


def test_the_word_module_holds_every_language_and_folds_accents():
    words = lw.table()
    for yes, no in (("tak", "nie"), ("evet", "hayır"), ("ano", "ne"), ("kyllä", "ei"), ("ja", "nee"), ("sim", "não")):
        assert yes in words.yes and no in words.no
    assert "hayir" in words.no and "kylla" in words.yes and "nao" in words.no  # written without accents
    assert {"marca": 3, "března": 3, "maaliskuuta": 3, "mart": 3, "maart": 3, "março": 3}.items() <= words.months.items()
    assert words.weekdays["poniedziałek"] == 1 and words.weekdays["sunnuntai"] == 7
    assert "mar" not in words.weekdays  # Spanish Tuesday and March: a month word, never a day
    assert {"razem", "toplam", "celkem", "yhteensä", "summe", "totaal"} <= set(words.totals)
    assert {"b.d.", "n.v.t.", "s/d", "k.a.", "yok"} <= set(words.blanks)
    assert {"SEK", "PLN", "CZK", "ILS", "INR"} <= words.currency_codes and "kč" not in words.currency_codes
    assert lw.fold("Łącznie Größe HAYIR") == "lacznie grosse hayir"


def test_the_users_word_file_adds_words_and_bad_files_are_refused(tmp_path):
    good = tmp_path / "words.json"
    good.write_text(json.dumps({"yes": ["jo"], "no": ["nä"], "blanks": ["keine Daten"], "totals": ["Gesamtbetrag"],
                                "months": {"3": ["mrzz"]}, "currency_codes": ["XAU"]}), encoding="utf-8")  # fmt: skip
    try:
        words = lw.reload(good)
        tp.refresh_words()
        assert "jo" in words.yes and "nä" in words.no and "keine daten" in words.blanks and words.months["mrzz"] == 3
        assert "gesamtbetrag" in words.totals and "XAU" in words.currency_codes and words.source == str(good)
        assert "jo" in tp.TRUE_WORDS
        bad = tmp_path / "bad.json"
        for content, said in (
            ("[1, 2]", "must hold one object"), ('{"yess": ["x"]}', "keys this app does not know: yess"),
            ('{"yes": ["ja"], "no": ["JA"]}', "cannot be both a yes and a no word"), ('{"months": {"13": ["x"]}}', "1 to 12"),
            ('{"currency_codes": ["eu"]}', "three capital letters"), ("{not json", "is not JSON"),
        ):  # fmt: skip
            bad.write_text(content, encoding="utf-8")
            with pytest.raises(lw.WordsFileError, match=said):
                lw.reload(bad)
        with pytest.raises(lw.WordsFileError, match="cannot be read"):
            lw.reload(tmp_path / "missing.json")
    finally:
        lw.reload()
        tp.refresh_words()
    assert "jo" not in lw.table().yes


def test_a_bad_word_file_named_by_the_setting_stops_the_start(tmp_path, monkeypatch):
    bad = tmp_path / "bad.json"
    bad.write_text('{"nope": []}', encoding="utf-8")
    import app.config

    monkeypatch.setattr(app.config, "WORDS_FILE", str(bad))
    try:
        with pytest.raises(BadSetting, match="AUGER_WORDS"):
            lw.reload()
    finally:
        monkeypatch.setattr(app.config, "WORDS_FILE", None)
        lw.reload()


# ---------------------------------------------------------------- yes / no


def test_yes_no_words_of_many_languages(con):
    pairs = {"aktywny": ("tak", "nie"), "onaylı": ("EVET", "HAYIR"), "platný": ("ano", "ne"), "voimassa": ("kyllä", "ei"),
             "betaald": ("ja", "nee"), "pago": ("sim", "não")}  # fmt: skip
    flags = [i % 3 != 0 for i in range(30)]
    out = run(con, {name: [yes if flag else no for flag in flags] for name, (yes, no) in pairs.items()})
    for name in pairs:
        assert out["types"][name] == {"to": "bool"}, name
        assert read(con, name, out["types"][name]) == flags, name


def test_one_letter_forms_are_read_when_asked_but_do_not_make_a_column_yes_no(con):
    out = run(con, {"hemisferio": ["N", "S", "S", "N"] * 5, "yn": ["Y", "N"] * 10})
    assert out["types"]["hemisferio"] == {"to": "text"}  # S / N may be compass points
    assert out["types"]["yn"] == {"to": "bool"}
    assert read(con, "hemisferio", {"to": "bool"})[:4] == [False, True, True, False]  # Cast type reads S / N


def test_three_hundred_yes_no_columns_are_cast_within_one_gigabyte():
    con = connect()  # memory_limit 1GB: one IN list per column ran out of it from about 250 columns
    names = [f"f{i}" for i in range(1000)]
    con.execute(f"CREATE TABLE t AS SELECT {', '.join(f'CASE WHEN random() < 0.5 THEN {chr(39)}ja{chr(39)} ELSE {chr(39)}nein{chr(39)} END AS {n}' for n in names)} FROM range(200)")
    got = con.execute(f"SELECT {', '.join(tp.parse_sql(n, 'bool') for n in names)} FROM t").fetchall()
    assert len(got) == 200 and all(value in (True, False) for value in got[0])
    con.close()


# ---------------------------------------------------------------- blanks


def test_blank_words_of_other_languages_leave_a_number_column_a_number(con):
    out = run(con, {"kwota": ["12,50", "b.d.", "3,75", "7,00"] * 5, "bedrag": ["1.5", "n.v.t.", "2.25", "4"] * 5,
                    "monto": ["10", "s/d", "20", "30"] * 5})  # fmt: skip
    assert out["types"]["kwota"]["to"] == "decimal" and out["types"]["kwota"]["blanks"] == ["b.d."]
    assert read(con, "kwota", out["types"]["kwota"])[:4] == [12.5, None, 3.75, 7.0]
    assert out["types"]["bedrag"]["to"] == "decimal" and out["types"]["monto"]["to"] == "int"


# ---------------------------------------------------------------- currencies


def test_currency_signs_codes_and_letters_next_to_a_number(con):
    out = run(con, {
        "czk": ["1 234,50 Kč", "99,00 Kč", "12 000,00 Kč"], "ils": ["₪1,234.50", "₪99.00", "₪12,000.00"],
        "sek": ["SEK 1 234,50", "SEK 99,00", "SEK 12 000,00"], "inr": ["₹12,34,56,789.00", "₹1,23,456.50", "₹999.00"],
        "huf": ["1 234 Ft", "99 Ft", "12 000 Ft"],
    })  # fmt: skip
    want = {"czk": [1234.5, 99.0, 12000.0], "ils": [1234.5, 99.0, 12000.0], "sek": [1234.5, 99.0, 12000.0],
            "inr": [123456789.0, 123456.5, 999.0], "huf": [1234, 99, 12000]}  # fmt: skip
    for name, values in want.items():
        assert out["types"][name]["to"] in ("int", "decimal"), (name, out["types"][name])
        assert read(con, name, out["types"][name]) == values, name
    assert out["types"]["sek"]["currencies"] == ["SEK"]  # an ISO code beyond the usual ones is named in the spec
    assert read(con, "sek", {k: v for k, v in out["types"]["sek"].items() if k != "currencies"}) == [None] * 3


def test_a_code_like_word_that_is_no_currency_stays_text(con):
    out = run(con, {"plate": ["ABC 123", "XYZ 456", "KLM 789"] * 4, "cents": ["50¢", "25¢", "75¢"] * 4})
    assert out["types"]["plate"] == {"to": "text"} and out["types"]["cents"] == {"to": "text"}


# ---------------------------------------------------------------- month and day names


@pytest.mark.parametrize(("name", "write"), [
    ("pl", lambda d: f"{d.day} {['stycznia', 'lutego', 'marca', 'kwietnia', 'maja', 'czerwca', 'lipca', 'sierpnia', 'września', 'października', 'listopada', 'grudnia'][d.month - 1]} {d.year}"),
    ("tr", lambda d: f"{d.day} {['Ocak', 'Şubat', 'Mart', 'Nisan', 'Mayıs', 'Haziran', 'Temmuz', 'Ağustos', 'Eylül', 'Ekim', 'Kasım', 'Aralık'][d.month - 1]} {d.year}"),
    ("cs", lambda d: f"{d.day}. {['ledna', 'února', 'března', 'dubna', 'května', 'června', 'července', 'srpna', 'září', 'října', 'listopadu', 'prosince'][d.month - 1]} {d.year}"),
    ("fi", lambda d: f"{d.day}. {['tammikuuta', 'helmikuuta', 'maaliskuuta', 'huhtikuuta', 'toukokuuta', 'kesäkuuta', 'heinäkuuta', 'elokuuta', 'syyskuuta', 'lokakuuta', 'marraskuuta', 'joulukuuta'][d.month - 1]} {d.year}"),
    ("nl", lambda d: f"{d.day} {['jan', 'feb', 'mrt', 'apr', 'mei', 'jun', 'jul', 'aug', 'sep', 'okt', 'nov', 'dec'][d.month - 1]} {d.year}"),
    ("pt", lambda d: f"{d.day} de {['janeiro', 'fevereiro', 'março', 'abril', 'maio', 'junho', 'julho', 'agosto', 'setembro', 'outubro', 'novembro', 'dezembro'][d.month - 1]} de {d.year}"),
    ("it", lambda d: f"{['lunedì', 'martedì', 'mercoledì', 'giovedì', 'venerdì', 'sabato', 'domenica'][d.weekday()]} {d.day} {['gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno', 'luglio', 'agosto', 'settembre', 'ottobre', 'novembre', 'dicembre'][d.month - 1]} {d.year}"),
])  # fmt: skip
def test_month_and_day_names_of_other_languages(con, name, write):
    days = [dt.date(2026, 1, 1) + dt.timedelta(days=17 * i) for i in range(22)]  # every month of the year
    out = run(con, {name: [write(day) for day in days]})
    spec = out["types"][name]
    assert spec["to"] == "date", spec
    assert read(con, name, spec) == days
    assert spec.get("month_names")  # the words the column uses, so the step reads them anywhere


# ---------------------------------------------------------------- time zones


def test_offsets_abbreviations_and_zone_names_are_read_as_utc(con):
    moments = [dt.datetime(2026, 3, 8, 6, 30) + dt.timedelta(hours=1 + 2 * i) for i in range(10)]  # US summer time starts 10:00 UTC
    import zoneinfo

    new_york = zoneinfo.ZoneInfo("America/New_York")
    named = [m.replace(tzinfo=dt.timezone.utc).astimezone(new_york).strftime("%Y-%m-%d %H:%M:%S") + " America/New_York" for m in moments]
    shortened = [m.replace(tzinfo=dt.timezone.utc).astimezone(new_york).strftime("%Y-%m-%d %H:%M:%S %Z") for m in moments]  # EST / EDT
    kolkata = [(m + dt.timedelta(hours=5, minutes=30)).strftime("%Y-%m-%dT%H:%M:%S+05:30") for m in moments]
    out = run(con, {"named": named, "shortened": shortened, "kolkata": kolkata})
    for column in ("named", "shortened", "kolkata"):
        spec = out["types"][column]
        assert spec["to"] == "datetime", (column, spec)
        assert read(con, column, spec) == moments, column
    assert out["types"]["named"]["zones"] == {"America/New_York": "tz"}
    note = next(note for note in out["notes"] if note["col"] == "kolkata")
    assert note["kind"] == "time_zones" and note["text"].endswith("read as UTC.") and note["kept"] == 0


def test_an_abbreviation_of_two_meanings_is_settled_by_its_neighbours_or_kept(con):
    assert tp.settle_zones({"PST", "PDT"}) == {"PST": -480, "PDT": -420}
    assert tp.settle_zones({"IST", "GMT"}) == {"IST": 60, "GMT": 0}  # Dublin writes both
    assert tp.settle_zones({"IST"}) == {}  # India, Ireland or Israel
    out = run(con, {"seen": ["2026-01-05 10:00:00 IST", "2026-01-06 11:00:00 IST", "2026-01-07 12:00:00 IST"]})
    spec, note = out["types"]["seen"], out["notes"][0]
    assert read(con, "seen", spec)[0] == dt.datetime(2026, 1, 5, 10)  # kept as written
    assert note["kept"] == 3 and "3 with IST (more than one zone): kept as written." in note["text"]


# ---------------------------------------------------------------- day / month order


def test_the_order_comes_from_the_file_or_the_column_stays_text(con):
    ambiguous = ["03/04/2026", "01/02/2026", "11/12/2026", "05/06/2026"]
    assert run(con, {"dato": ambiguous})["types"]["dato"] == {"to": "text"}
    assert run(con, {"dato": ambiguous}, delimiter=";")["types"]["dato"]["day_first"] is True
    dotted = run(con, {"päivämäärä": ["3.4.2026", "1.2.2026", "11.12.2026"]})["types"]["päivämäärä"]
    assert dotted["day_first"] is True and read(con, "päivämäärä", dotted) == [dt.date(2026, 4, 3), dt.date(2026, 2, 1), dt.date(2026, 12, 11)]
    out = run(con, {"data": ambiguous, "valor": ["1.234,50", "99,90", "12,00", "1,00"]})  # a Brazilian file: decimal comma
    assert out["types"]["data"]["day_first"] is True and read(con, "data", out["types"]["data"])[0] == dt.date(2026, 4, 3)


def test_the_order_never_comes_from_a_comma_file_alone(con):
    out = run(con, {"date": ["03/04/2026", "01/02/2026"], "amount": ["1,234.50", "99.90"]}, delimiter=",")
    assert out["types"]["date"] == {"to": "text"}  # a point and a comma say nothing about the day


# ---------------------------------------------------------------- identifiers by name, as a tie-break only


def test_identifier_names_in_other_languages_break_a_tie_only(con):
    numbers = [str(i) for i in range(1, 41)]
    out = run(con, {"Kundennummer": numbers, "asiakasnumero": numbers, "N° de client": numbers, "numer klienta": numbers,
                    "Gesamtbetrag": ["007", "12", "100", "3"] * 10, "Menge": numbers,
                    "Rechnungsnummer": ["-5", "3", "12", "8"] * 10})  # fmt: skip
    for name in ("Kundennummer", "asiakasnumero", "N° de client", "numer klienta"):
        assert out["types"][name] == {"to": "text", "id": True}, name
    assert out["types"]["Gesamtbetrag"] == {"to": "int"}  # a quantity typed with a zero in front
    assert out["types"]["Menge"] == {"to": "int"}
    assert out["types"]["Rechnungsnummer"] == {"to": "int"}  # negative numbers: the values say quantity, not the name


def test_name_words_split_on_letters_of_any_script():
    assert infer._words("Größe (cm)") == ["größe", "cm"] and infer._words("orderNo") == ["order", "no"]
    assert infer._words("ÜberweisungsDatum") == ["überweisungs", "datum"]
    assert infer._date_like("Lieferdatum") and infer._date_like("fecha_alta") and not infer._date_like("Menge")


# ---------------------------------------------------------------- whole files: totals, units, blocks


def test_a_totals_row_in_polish_and_one_known_by_its_sums_alone(case):
    rows = [("Kraków", 12.5, 3), ("Gdańsk", 7.25, 4), ("Łódź", 10.0, 5), ("Poznań", 0.25, 1)]
    body = "Miasto;Kwota;Sztuki\n" + "".join(f"{a};{str(b).replace('.', ',')};{c}\n" for a, b, c in rows)
    total = sum(b for _, b, _ in rows), sum(c for _, _, c in rows)
    for label in ("Razem", "∑ wszystkie"):  # a word of the list, then a label no list has: the sums alone decide
        result = drop(case, f"sprzedaz_{len(label)}.csv", (body + f"{label};{str(total[0]).replace('.', ',')};{total[1]}\n").encode())
        nid = result["added"][0]
        assert len(table(case, nid)) == len(rows), label
        assert any(note.endswith(" removed") and "totals row" in note for note in result["notes"]), label
    near = drop(case, "near.csv", (body + f"Zielona Góra;{str(total[0]).replace('.', ',')};{total[1] + 1}\n").encode())
    assert len(table(case, near["added"][0])) == len(rows) + 1  # one column is not the sum: an ordinary row


def test_a_units_row_in_german_joins_the_names(case):
    content = "Artikel;Menge;Preis\n;Stk.;€\nSchraube;10;1,50\nMutter;20;0,75\nScheibe;5;0,10\n".encode()
    result = drop(case, "lager.csv", content)
    nid = result["added"][0]
    from tests.helpers import names

    assert names(case, nid) == ["Artikel", "Menge (Stk.)", "Preis (€)"]
    assert table(case, nid, "Menge (Stk.)") == [(10,), (20,), (5,)]


def test_three_blocks_on_one_sheet_give_three_tables_named_by_their_titles(case):
    lines = ["Umsatz", "Filiale,Betrag", "Nord,10", "Süd,20", "Ost,30", "", "", "Preise", "Artikel,Preis", "A,1.5", "B,2.5",
             "C,3.5", "", "", "", "Personal", "Name,Stunden", "Ann,8", "Bo,6", "Cy,7"]  # fmt: skip
    result = drop(case, "bericht.csv", ("\n".join(lines) + "\n").encode())
    assert len(result["added"]) == 3, result["notes"]
    from tests.helpers import names

    shown = {tuple(names(case, nid)): table(case, nid) for nid in result["added"]}
    assert shown[("Filiale", "Betrag")] == [("Nord", 10), ("Süd", 20), ("Ost", 30)]
    assert shown[("Artikel", "Preis")] == [("A", 1.5), ("B", 2.5), ("C", 3.5)]
    assert shown[("Name", "Stunden")] == [("Ann", 8), ("Bo", 6), ("Cy", 7)]
    called = sorted(case.recipe["nodes"][nid]["name"] for nid in result["added"])
    assert "Preise" in called and "Personal" in called


# ---------------------------------------------------------------- limits and JSON


def test_spreadsheet_day_numbers_follow_the_year_settings(con, monkeypatch):
    serials = [str((dt.date(1985, 6, 1) - dt.date(1899, 12, 30)).days + i) for i in range(5)]
    assert run(con, {"fecha": serials})["types"]["fecha"]["to"] == "int"  # 1985 is before AUGER_SERIAL_FIRST_YEAR
    monkeypatch.setattr(limits, "SERIAL_FIRST_YEAR", 1980)
    spec = run(con, {"fecha": serials})["types"]["fecha"]
    assert spec["to"] == "date" and read(con, "fecha", spec)[0] == dt.date(1985, 6, 1)
    assert run(con, {"menge": serials})["types"]["menge"]["to"] == "int"  # the values alone are a tie: the name decides


def test_the_date_formats_limit_names_its_setting(monkeypatch):
    monkeypatch.setattr(limits, "DATE_FORMATS_MAX", 2)
    with pytest.raises(UserError, match=r"at most 2 date formats \(AUGER_DATE_FORMATS_MAX\); 3 were given"):
        tp.parse_sql("x", {"to": "date", "formats": ["%Y", "%m/%d/%Y", "%d.%m.%Y"]})


def test_json_cells_keep_the_fraction_of_a_second():
    assert cell(dt.datetime(2026, 3, 15, 14, 5, 33, 123000)) == "2026-03-15 14:05:33.123"
    assert cell(dt.datetime(2026, 3, 15, 14, 5, 33, 100)) == "2026-03-15 14:05:33.0001"
    assert cell(dt.datetime(2026, 3, 15, 14, 5, 33)) == "2026-03-15 14:05:33"


def test_a_wide_file_is_typed_in_seconds(case):
    width = 600
    head = ",".join(f"c{i}" for i in range(width))
    lines = [head] + [",".join(("ja" if (i + r) % 2 else "nein") if i % 3 == 0 else str(i * r) if i % 3 == 1 else f"2026-01-{1 + r % 28:02d}" for i in range(width)) for r in range(50)]  # fmt: skip
    started = dt.datetime.now()
    result = drop(case, "breit.csv", ("\n".join(lines) + "\n").encode())
    seconds = (dt.datetime.now() - started).total_seconds()
    nid = result["added"][0]
    from tests.helpers import status

    families = [column["family"] for column in status(case, nid)["columns"]]
    assert families.count("bool") == 200 and families.count("int") == 200 and families.count("date") == 200
    assert seconds < 60, seconds  # about 3 s alone; the whole suite runs beside it (peak memory: SPEC 30, measured apart)


def test_a_type_proposed_from_part_of_the_shapes_says_so(con, monkeypatch):
    monkeypatch.setattr(limits, "TYPE_SHAPES", 10)
    load(con, {"v": [str(10 ** (i % 12)) + (".5" if i % 3 == 0 else "") for i in range(300)]})  # 24 shapes
    out = infer.infer_types(con.cursor(), "t", ["v"])
    assert out["types"]["v"] == {"to": "decimal"}
    (note,) = out["notes"]
    assert note["kind"] == "shapes_cut" and note["level"] == "amber" and "(AUGER_TYPE_SHAPES)" in note["text"]
