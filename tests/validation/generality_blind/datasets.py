"""The blind battery's datasets: made in code, seeded, each with its truth.

Written by an independent tester (agent blind, 2026-11-18) without reading the older battery
(tests/validation/generality/) or its audit, so that fixes fitted to that battery show. Every
dataset is a small set of files as a person would drop them, plus what each table should hold:
the column names as written in the header, the family each column should get ("number" = int or
decimal) and every value as Python reads it (None = blank). Nothing here is read by the app; the
tests pick columns by the family the app reports and work numbers out again from the rows read back.

    DATASETS        {id: maker}; maker(rng) -> Dataset
    make(id)        the dataset, made with its own seed (the same bytes on every run)
    wide(cols, rows), thin(rows)   the two heavy files (tests/validation/generality_blind/test_heavy.py)

Families used in the truth: text, number, int, decimal, date, datetime, bool, json (text or other),
exact (digits that must survive as written: text, or a whole number of exactly that value),
percent (a number, read as written or divided by 100), ambiguous (text, or a note that names the
column), mixed_money (text, or a note that names the column).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import random
import tempfile
import zlib
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable

# ------------------------------------------------------------------ shapes


@dataclass
class Col:
    name: str
    family: str
    values: list


@dataclass
class Table:
    file: str
    cols: list[Col]
    sheet: str | None = None  # a sheet name the table's name should hold (workbooks)

    @property
    def rows(self) -> int:
        return len(self.cols[0].values) if self.cols else 0

    def col(self, name: str) -> Col:
        return next(c for c in self.cols if c.name == name)


@dataclass
class Dataset:
    id: str
    what: str  # domain, language, shape: one line for the report
    files: list[tuple[str, bytes]]
    tables: list[Table]
    script: bool = False  # also run the downloaded script.py
    extra: dict = field(default_factory=dict)  # stage-specific facts (units, rates, json paths ...)


# ------------------------------------------------------------------ writing numbers and dates

FULL = {str(d): chr(0xFF10 + d) for d in range(10)}
ARABIC = {str(d): chr(0x0660 + d) for d in range(10)}
DEVA = {str(d): chr(0x0966 + d) for d in range(10)}


def digits(text: str, table: dict) -> str:
    return "".join(table.get(ch, ch) for ch in text)


def grouped(whole: int, sep: str, indian: bool = False) -> str:
    s = str(whole)
    if not sep:
        return s
    if indian and len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        return sep.join(parts + [tail])
    out = []
    while len(s) > 3:
        out.insert(0, s[-3:])
        s = s[:-3]
    out.insert(0, s)
    return sep.join(out)


def money(cents: int, dec: str = ".", grp: str = ",", indian: bool = False, minus: str = "-", places: int = 2) -> str:
    """cents (an integer count of 1/10**places) written with the given marks."""
    neg = cents < 0
    cents = abs(cents)
    unit = 10**places
    text = grouped(cents // unit, grp, indian)
    if places:
        text += dec + str(cents % unit).zfill(places)
    return (minus if neg else "") + text


def days(rng: random.Random, n: int, start=dt.date(2026, 1, 1), span: int = 365, first: dt.date | None = None) -> list[dt.date]:
    out = [start + dt.timedelta(days=rng.randrange(span)) for _ in range(n)]
    if first is not None:
        out[0] = first
    return out


def csv_bytes(header: list[str], rows: list[list[str]], delimiter: str = ",", encoding: str = "utf-8", newline: str = "\r\n") -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=delimiter, lineterminator=newline)
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue().encode(encoding)


def blank(value: Any, written: str) -> str:
    return "" if value is None else written


# ------------------------------------------------------------------ the datasets


def jp_sales(rng: random.Random) -> Dataset:
    """Japanese shop sales: 年月日 dates, full-width digits, yen with group marks, はい/いいえ, +09:00 times."""
    n = 60
    stores = ["東京", "大阪", "名古屋", "札幌", "福岡"]
    store = [rng.choice(stores) for _ in range(n)]
    pay = [rng.choice(["現金", "カード", "電子マネー"]) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    qty = [rng.randint(1, 250) for _ in range(n)]
    amount = [rng.randint(100, 99999) for _ in range(n)]
    member = [rng.random() < 0.4 for _ in range(n)]
    local = [dt.datetime.combine(d, dt.time(rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59))) for d in day]
    utc = [t - dt.timedelta(hours=9) for t in local]
    rows = [
        [store[i], f"{day[i].year}年{day[i].month}月{day[i].day}日", digits(str(qty[i]), FULL), f"¥{amount[i]:,}",
         "はい" if member[i] else "いいえ", local[i].strftime("%Y-%m-%d %H:%M:%S") + "+09:00", pay[i]]
        for i in range(n)
    ]
    header = ["店舗", "日付", "数量", "金額", "会員", "受付時刻", "支払"]
    master = [["東京", "関東"], ["大阪", "近畿"], ["名古屋", "中部"], ["札幌", "北海道"], ["福岡", "九州"], ["仙台", "東北"]]
    t1 = Table("売上.csv", [Col("店舗", "text", store), Col("日付", "date", day), Col("数量", "int", qty), Col("金額", "number", amount),
                           Col("会員", "bool", member), Col("受付時刻", "datetime", utc), Col("支払", "text", pay)])
    t2 = Table("店舗マスタ.csv", [Col("店舗", "text", [m[0] for m in master]), Col("地方", "text", [m[1] for m in master])])
    return Dataset("jp_sales", "Japanese retail: 年月日 dates, full-width digits, ¥ amounts, はい/いいえ, +09:00 clock times; a store master to join",
                   [("売上.csv", csv_bytes(header, rows)), ("店舗マスタ.csv", csv_bytes(["店舗", "地方"], master))], [t1, t2],
                   script=True, extra={"join2": True})


def kr_orders(rng: random.Random) -> Dataset:
    """Korean orders: "2026. 3. 9." dates, ₩ amounts."""
    n = 50
    region = [rng.choice(["서울", "부산", "대구", "인천", "광주"]) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    amount = [rng.randint(1, 900) * 100 for _ in range(n)]
    qty = [rng.randint(1, 40) for _ in range(n)]
    ship = [rng.choice(["완료", "대기", "취소"]) for _ in range(n)]
    rows = [[region[i], f"{day[i].year}. {day[i].month}. {day[i].day}.", f"₩{amount[i]:,}", str(qty[i]), ship[i]] for i in range(n)]
    header = ["지역", "주문일", "금액", "수량", "배송"]
    t = Table("주문.csv", [Col("지역", "text", region), Col("주문일", "date", day), Col("금액", "number", amount),
                          Col("수량", "int", qty), Col("배송", "text", ship)])
    return Dataset("kr_orders", "Korean orders: 'YYYY. M. D.' dates, ₩ with group marks", [("주문.csv", csv_bytes(header, rows))], [t])


def cn_inventory(rng: random.Random) -> Dataset:
    """Chinese stock list saved by Excel in GBK: Y/M/D dates, full-width ￥ prices, 是/否."""
    n = 50
    wh = [rng.choice(["北京", "上海", "广州", "深圳"]) for _ in range(n)]
    item = [rng.choice(["螺丝", "螺母", "垫圈", "弹簧"]) for _ in range(n)]
    day = days(rng, n)
    stock = [rng.randint(0, 50000) for _ in range(n)]
    price = [rng.randint(5, 99999) for _ in range(n)]  # fen
    instock = [rng.random() < 0.5 for _ in range(n)]
    rows = [[wh[i], f"{day[i]:%Y/%m/%d}", f"{stock[i]:,}", "￥" + money(price[i], grp=""), "是" if instock[i] else "否", item[i]] for i in range(n)]
    header = ["仓库", "日期", "库存", "单价", "在库", "品名"]
    t = Table("库存.csv", [Col("仓库", "text", wh), Col("日期", "date", day), Col("库存", "int", stock),
                         Col("单价", "decimal", [p / 100 for p in price]), Col("在库", "bool", instock), Col("品名", "text", item)])
    return Dataset("cn_inventory", "Chinese stock list in GBK (Excel's default there): Y/M/D dates, ¥ prices, 是/否",
                   [("库存.csv", csv_bytes(header, rows, encoding="gbk"))], [t], script=True)


def ar_readings(rng: random.Random) -> Dataset:
    """Arabic meter readings written with Arabic-Indic digits and the Arabic decimal and group signs."""
    n = 40
    city = [rng.choice(["القاهرة", "الرياض", "دبي", "عمّان"]) for _ in range(n)]
    state = [rng.choice(["نشط", "متوقف"]) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    reading = [rng.randint(100, 999999) for _ in range(n)]  # hundredths
    count = [rng.randint(1, 500) for _ in range(n)]
    rows = [[city[i], digits(day[i].isoformat(), ARABIC), digits(money(reading[i], dec="٫", grp="٬"), ARABIC), digits(str(count[i]), ARABIC), state[i]]
            for i in range(n)]
    header = ["المدينة", "التاريخ", "القراءة", "العدد", "الحالة"]
    t = Table("قراءات.csv", [Col("المدينة", "text", city), Col("التاريخ", "date", day), Col("القراءة", "decimal", [r / 100 for r in reading]),
                            Col("العدد", "int", count), Col("الحالة", "text", state)])
    return Dataset("ar_readings", "Arabic readings: Arabic-Indic digits, ٫ decimal and ٬ group signs", [("قراءات.csv", csv_bytes(header, rows))], [t])


def hi_survey(rng: random.Random) -> Dataset:
    """Hindi survey: Devanagari labels and digits, Indian grouping with ₹, हाँ/नहीं."""
    n = 60
    state = [rng.choice(["महाराष्ट्र", "कर्नाटक", "तमिलनाडु", "गुजरात", "केरल"]) for _ in range(n)]
    sex = [rng.choice(["पुरुष", "महिला"]) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    income = [rng.randint(1000000, 99999999) for _ in range(n)]  # paise
    score = [rng.randint(1, 999) for _ in range(n)]
    agree = [rng.random() < 0.5 for _ in range(n)]
    rows = [[state[i], f"{day[i]:%d-%m-%Y}", "₹" + money(income[i], indian=True), digits(str(score[i]), DEVA), "हाँ" if agree[i] else "नहीं", sex[i]]
            for i in range(n)]
    header = ["राज्य", "तारीख", "आय", "अंक", "सहमत", "लिंग"]
    t = Table("सर्वेक्षण.csv", [Col("राज्य", "text", state), Col("तारीख", "date", day), Col("आय", "decimal", [v / 100 for v in income]),
                               Col("अंक", "int", score), Col("सहमत", "bool", agree), Col("लिंग", "text", sex)])
    return Dataset("hi_survey", "Hindi survey: Indian grouping ₹1,23,456.50, Devanagari digits, हाँ/नहीं", [("सर्वेक्षण.csv", csv_bytes(header, rows))], [t])


def pl_faktury(rng: random.Random) -> Dataset:
    """Polish invoices: ';', no-break space groups, 'zł', tak/nie, 'b.d.' for no data."""
    n = 80
    city = [rng.choice(["Kraków", "Gdańsk", "Łódź", "Wrocław", "Poznań"]) for _ in range(n)]
    kind = [rng.choice(["Usługi", "Towary", "Materiały"]) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    gross = [rng.randint(100, 9999999) for _ in range(n)]
    gross_v: list = [g / 100 for g in gross]
    for i in (5, 17, 40):
        gross_v[i] = None
    paid = [rng.random() < 0.6 for _ in range(n)]
    qty = [rng.randint(1, 99) for _ in range(n)]
    rows = [[city[i], f"{day[i]:%d.%m.%Y}", "b.d." if gross_v[i] is None else money(gross[i], dec=",", grp=" ") + " zł",
             "tak" if paid[i] else "nie", str(qty[i]), kind[i]] for i in range(n)]
    header = ["Miasto", "Data wystawienia", "Kwota brutto", "Opłacona", "Ilość", "Kategoria"]
    t = Table("faktury.csv", [Col("Miasto", "text", city), Col("Data wystawienia", "date", day), Col("Kwota brutto", "decimal", gross_v),
                              Col("Opłacona", "bool", paid), Col("Ilość", "int", qty), Col("Kategoria", "text", kind)])
    return Dataset("pl_faktury", "Polish invoices: ';', 1 234,56 zł with no-break spaces, tak/nie, 'b.d.' blanks",
                   [("faktury.csv", csv_bytes(header, rows, delimiter=";"))], [t])


def cz_mzdy(rng: random.Random) -> Dataset:
    """Czech payroll in windows-1250: '15. 3. 2026' dates, '45 678,50 Kč', ano/ne."""
    n = 50
    dept = [rng.choice(["Účetnictví", "Výroba", "Sklad", "Prodej"]) for _ in range(n)]
    shift = [rng.choice(["ranní", "odpolední", "noční"]) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    wage = [rng.randint(2000000, 9999999) for _ in range(n)]
    over = [rng.random() < 0.3 for _ in range(n)]
    load = [rng.choice([50, 75, 100]) for _ in range(n)]
    rows = [[dept[i], f"{day[i].day}. {day[i].month}. {day[i].year}", money(wage[i], dec=",", grp=" ") + " Kč", "ano" if over[i] else "ne",
             money(load[i], dec=",", grp=""), shift[i]] for i in range(n)]
    header = ["Oddělení", "Datum", "Mzda", "Přesčas", "Úvazek", "Směna"]
    t = Table("mzdy.csv", [Col("Oddělení", "text", dept), Col("Datum", "date", day), Col("Mzda", "decimal", [w / 100 for w in wage]),
                           Col("Přesčas", "bool", over), Col("Úvazek", "decimal", [v / 100 for v in load]), Col("Směna", "text", shift)])
    return Dataset("cz_mzdy", "Czech payroll in windows-1250: 'D. M. YYYY' dates with spaces, 45 678,50 Kč, ano/ne",
                   [("mzdy.csv", csv_bytes(header, rows, delimiter=";", encoding="cp1250"))], [t], script=True)


def tr_satis(rng: random.Random) -> Dataset:
    """Turkish sales: dotted capital İ, ₺1.234,56, Evet/Hayır."""
    n = 60
    city = [rng.choice(["İstanbul", "İzmir", "Iğdır", "Ankara", "Şanlıurfa"]) for _ in range(n)]
    chan = [rng.choice(["Mağaza", "Çevrimiçi"]) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    amount = [rng.randint(100, 5000000) for _ in range(n)]
    ret = [rng.random() < 0.2 for _ in range(n)]
    qty = [rng.randint(1, 30) for _ in range(n)]
    rows = [[city[i], f"{day[i]:%d.%m.%Y}", "₺" + money(amount[i], dec=",", grp="."), "Evet" if ret[i] else "Hayır", str(qty[i]), chan[i]] for i in range(n)]
    header = ["Şehir", "Tarih", "Tutar", "İade", "Adet", "Kanal"]
    t = Table("satış.csv", [Col("Şehir", "text", city), Col("Tarih", "date", day), Col("Tutar", "decimal", [a / 100 for a in amount]),
                            Col("İade", "bool", ret), Col("Adet", "int", qty), Col("Kanal", "text", chan)])
    return Dataset("tr_satis", "Turkish sales: İ/ı letters, ₺1.234,56, Evet/Hayır", [("satış.csv", csv_bytes(header, rows, delimiter=";"))], [t])


def ch_preise(rng: random.Random) -> Dataset:
    """Swiss prices: apostrophe groups (' and ’), CHF before the number."""
    n = 50
    canton = [rng.choice(["Zürich", "Bern", "Genève", "Ticino", "Basel-Stadt"]) for _ in range(n)]
    lang = [rng.choice(["Deutsch", "Français", "Italiano"]) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    price = [rng.randint(100, 9999999) for _ in range(n)]
    qty = [rng.randint(1, 99) * 100 for _ in range(n)]
    rows = [[canton[i], f"{day[i]:%d.%m.%Y}", "CHF " + money(price[i], grp="'" if i % 3 else "’"), grouped(qty[i], "'"), lang[i]] for i in range(n)]
    header = ["Kanton", "Datum", "Preis", "Menge", "Sprache"]
    t = Table("preise.csv", [Col("Kanton", "text", canton), Col("Datum", "date", day), Col("Preis", "decimal", [p / 100 for p in price]),
                             Col("Menge", "int", qty), Col("Sprache", "text", lang)])
    return Dataset("ch_preise", "Swiss prices: CHF 1'234.50 and 1’234.50, 1'200 counts", [("preise.csv", csv_bytes(header, rows, delimiter=";"))], [t], script=True)


def br_vendas(rng: random.Random) -> Dataset:
    """Brazilian sales: R$ 1.234,56, dd/mm/yyyy, Sim/Não; a second file of states to join."""
    n = 70
    states = ["São Paulo", "Rio de Janeiro", "Minas Gerais", "Bahia", "Paraná"]
    state = [rng.choice(states) for _ in range(n)]
    seller = [rng.choice(["Ana", "Bruno", "Carla", "Diego"]) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    value = [rng.randint(100, 9999999) for _ in range(n)]
    paid = [rng.random() < 0.7 for _ in range(n)]
    rows = [[state[i], f"{day[i]:%d/%m/%Y}", "R$ " + money(value[i], dec=",", grp="."), "Sim" if paid[i] else "Não", seller[i]] for i in range(n)]
    header = ["Estado", "Data", "Valor", "Pago", "Vendedor"]
    uf = [["São Paulo", "SP", "Sudeste"], ["Rio de Janeiro", "RJ", "Sudeste"], ["Minas Gerais", "MG", "Sudeste"], ["Bahia", "BA", "Nordeste"],
          ["Paraná", "PR", "Sul"], ["Amazonas", "AM", "Norte"]]
    t1 = Table("vendas.csv", [Col("Estado", "text", state), Col("Data", "date", day), Col("Valor", "decimal", [v / 100 for v in value]),
                              Col("Pago", "bool", paid), Col("Vendedor", "text", seller)])
    t2 = Table("estados.csv", [Col("Estado", "text", [u[0] for u in uf]), Col("Sigla", "text", [u[1] for u in uf]), Col("Região", "text", [u[2] for u in uf])])
    return Dataset("br_vendas", "Brazilian sales: R$ 1.234,56, dd/mm/yyyy, Sim/Não; a states file to join",
                   [("vendas.csv", csv_bytes(header, rows, delimiter=";")), ("estados.csv", csv_bytes(["Estado", "Sigla", "Região"], uf, delimiter=";"))],
                   [t1, t2], extra={"join2": True})


def se_lager(rng: random.Random) -> Dataset:
    """Swedish stock: '−1 234,56 kr' with the true minus sign, ja/nej."""
    n = 50
    store = [rng.choice(["Göteborg", "Malmö", "Umeå", "Västerås"]) for _ in range(n)]
    kind = [rng.choice(["Inleverans", "Utleverans"]) for _ in range(n)]
    day = days(rng, n)
    bal = [rng.randint(-500000, 900000) for _ in range(n)]
    active = [rng.random() < 0.5 for _ in range(n)]
    count = [rng.randint(-50, 200) for _ in range(n)]
    rows = [[store[i], day[i].isoformat(), money(bal[i], dec=",", grp=" ", minus="−") + " kr", "ja" if active[i] else "nej",
             ("−" + str(-count[i])) if count[i] < 0 else str(count[i]), kind[i]] for i in range(n)]
    header = ["Lager", "Datum", "Saldo", "Aktiv", "Antal", "Typ"]
    t = Table("lager.csv", [Col("Lager", "text", store), Col("Datum", "date", day), Col("Saldo", "decimal", [b / 100 for b in bal]),
                            Col("Aktiv", "bool", active), Col("Antal", "int", count), Col("Typ", "text", kind)])
    return Dataset("se_lager", "Swedish stock: −1 234,56 kr with U+2212 minus and no-break spaces, ja/nej", [("lager.csv", csv_bytes(header, rows, delimiter=";"))], [t])


def iso_weeks(rng: random.Random) -> Dataset:
    """Timesheets keyed by ISO 8601 week dates (2026-W11-3)."""
    n = 40
    team = [rng.choice(["alfa", "beta", "gama", "delta"]) for _ in range(n)]
    task = [rng.choice(["revizio", "kodado", "testado"]) for _ in range(n)]
    wk = [rng.randint(1, 52) for _ in range(n)]
    wd = [rng.randint(1, 7) for _ in range(n)]
    day = [dt.date.fromisocalendar(2026, w, d) for w, d in zip(wk, wd)]
    hours = [rng.randint(1, 20) * 5 for _ in range(n)]  # tenths
    rows = [[team[i], f"2026-W{wk[i]:02d}-{wd[i]}", money(hours[i], places=1, grp=""), task[i]] for i in range(n)]
    t = Table("horoj.csv", [Col("teamo", "text", team), Col("tago", "date", day), Col("horoj", "decimal", [h / 10 for h in hours]), Col("tasko", "text", task)])
    return Dataset("iso_weeks", "Timesheets keyed by ISO week dates 2026-W11-3", [("horoj.csv", csv_bytes(["teamo", "tago", "horoj", "tasko"], rows))], [t])


def _xlsx(build: Callable[[Any], None], **options: Any) -> bytes:
    import xlsxwriter

    buf = io.BytesIO()
    wb = xlsxwriter.Workbook(buf, {"in_memory": True, **options})
    build(wb)
    wb.close()
    return buf.getvalue()


def excel_1904(rng: random.Random) -> Dataset:
    """A workbook in Excel's 1904 date system (old Mac Excel): every serial is 1,462 days off the 1900 system."""
    n = 30
    proj = [rng.choice(["Brücke", "Tunnel", "Schleuse", "Damm"]) for _ in range(n)]
    owner = [rng.choice(["Bund", "Land", "Stadt"]) for _ in range(n)]
    start = days(rng, n, start=dt.date(2025, 1, 1), span=500)
    end = [s + dt.timedelta(days=rng.randint(10, 400)) for s in start]
    budget = [rng.randint(1000, 999999) / 4 for _ in range(n)]
    done = [rng.random() < 0.5 for _ in range(n)]

    def build(wb: Any) -> None:
        ws = wb.add_worksheet("Projekte")
        dfmt = wb.add_format({"num_format": "dd.mm.yyyy"})
        for c, h in enumerate(["Projekt", "Start", "Ende", "Budget", "Fertig", "Träger"]):
            ws.write(0, c, h)
        for i in range(n):
            ws.write(i + 1, 0, proj[i])
            ws.write_datetime(i + 1, 1, dt.datetime.combine(start[i], dt.time()), dfmt)
            ws.write_datetime(i + 1, 2, dt.datetime.combine(end[i], dt.time()), dfmt)
            ws.write_number(i + 1, 3, budget[i])
            ws.write_boolean(i + 1, 4, done[i])
            ws.write(i + 1, 5, owner[i])

    t = Table("projekte_1904.xlsx", [Col("Projekt", "text", proj), Col("Start", "date", start), Col("Ende", "date", end),
                                     Col("Budget", "decimal", budget), Col("Fertig", "bool", done), Col("Träger", "text", owner)], sheet="Projekte")
    return Dataset("excel_1904", "Workbook in the 1904 date system (date cells 1,462 days off the usual serials)",
                   [("projekte_1904.xlsx", _xlsx(build, date_1904=True))], [t], script=True)


def workbook_traps(rng: random.Random) -> Dataset:
    """A workbook with formulas (cached values), a hidden sheet, and the header row repeated mid-sheet."""
    n = 40
    prod = [rng.choice(["Tornillo", "Tuerca", "Arandela", "Muelle"]) for _ in range(n)]
    qty = [rng.randint(1, 60) for _ in range(n)]
    price = [rng.randint(10, 999) / 4 for _ in range(n)]
    total = [q * p for q, p in zip(qty, price)]
    day = days(rng, n)
    codes = [["T-1", "Tornillo"], ["T-2", "Tuerca"], ["A-1", "Arandela"], ["M-1", "Muelle"], ["X-9", "Sin uso"], ["X-8", "Retirado"]]
    header = ["Producto", "Cantidad", "Precio", "Total", "Fecha"]

    def build(wb: Any) -> None:
        ws = wb.add_worksheet("Pedidos")
        dfmt = wb.add_format({"num_format": "dd/mm/yyyy"})
        r = 0
        for c, h in enumerate(header):
            ws.write(r, c, h)
        for i in range(n):
            if i == 20:  # the header again, as when two printed pages were pasted into one sheet
                r += 1
                for c, h in enumerate(header):
                    ws.write(r, c, h)
            r += 1
            ws.write(r, 0, prod[i])
            ws.write_number(r, 1, qty[i])
            ws.write_number(r, 2, price[i])
            ws.write_formula(r, 3, f"=B{r + 1}*C{r + 1}", None, total[i])
            ws.write_datetime(r, 4, dt.datetime.combine(day[i], dt.time()), dfmt)
        hidden = wb.add_worksheet("Cálculos")
        for i in range(8):
            hidden.write_row(i, 0, [f"aux{i}", i * 3.5, i * i])
        hidden.hide()
        ws3 = wb.add_worksheet("Listas")
        ws3.write_row(0, 0, ["Código", "Descripción"])
        for i, row in enumerate(codes):
            ws3.write_row(i + 1, 0, row)

    t1 = Table("pedidos.xlsx", [Col("Producto", "text", prod), Col("Cantidad", "int", qty), Col("Precio", "decimal", price),
                                Col("Total", "decimal", total), Col("Fecha", "date", day)], sheet="Pedidos")
    t2 = Table("pedidos.xlsx", [Col("Código", "text", [c[0] for c in codes]), Col("Descripción", "text", [c[1] for c in codes])], sheet="Listas")
    return Dataset("workbook_traps", "Spanish workbook: formula cells with cached values, a hidden sheet, the header repeated mid-sheet",
                   [("pedidos.xlsx", _xlsx(build))], [t1, t2], script=True, extra={"hidden_sheet": "Cálculos"})


def bom_mixed(rng: random.Random) -> Dataset:
    """A Dutch CSV with a byte-order mark and three kinds of line ending in one file."""
    n = 30
    name = [rng.choice(["de Vries", "Jansen", "Bakker", "Visser", "Smit"]) for _ in range(n)]
    value = [rng.randint(1, 99999) / 10 for _ in range(n)]
    day = days(rng, n)
    active = [rng.random() < 0.5 for _ in range(n)]
    ends = ["\r\n", "\n", "\r"]
    lines = ["Naam,Waarde,Datum,Actief"] + [f"{name[i]},{value[i]},{day[i].isoformat()},{'ja' if active[i] else 'nee'}" for i in range(n)]
    text = "".join(line + ends[i % 3] for i, line in enumerate(lines))
    t = Table("metingen.csv", [Col("Naam", "text", name), Col("Waarde", "decimal", value), Col("Datum", "date", day), Col("Actief", "bool", active)])
    return Dataset("bom_mixed", "Dutch CSV with a UTF-8 byte-order mark and \\r\\n, \\n and \\r line endings mixed",
                   [("metingen.csv", "﻿".encode() + text.encode())], [t])


def server_log(rng: random.Random) -> Dataset:
    """Concatenated request logs: the header line comes back every 25 lines."""
    n = 200
    t0 = dt.datetime(2026, 3, 9, 8, 0, 0)
    ts = []
    cur = t0
    for _ in range(n):
        cur += dt.timedelta(milliseconds=rng.randint(1, 90000))
        ts.append(cur.replace(microsecond=(cur.microsecond // 1000) * 1000))
    level = [rng.choice(["INFO", "INFO", "WARN", "ERROR", "DEBUG"]) for _ in range(n)]
    svc = [rng.choice(["auth", "api", "db", "cache"]) for _ in range(n)]
    ms = [rng.randint(1, 4000) for _ in range(n)]
    lines = []
    for i in range(n):
        if i % 25 == 0:
            lines.append("ts,level,service,ms")
        lines.append(f"{ts[i].strftime('%Y-%m-%dT%H:%M:%S')}.{ts[i].microsecond // 1000:03d}Z,{level[i]},{svc[i]},{ms[i]}")
    t = Table("requests.log", [Col("ts", "datetime", ts), Col("level", "text", level), Col("service", "text", svc), Col("ms", "int", ms)])
    return Dataset("server_log", "Request log made of 8 files glued together: the header line repeats every 25 lines",
                   [("requests.log", ("\n".join(lines) + "\n").encode())], [t])


def nested_json(rng: random.Random) -> Dataset:
    """Spanish orders as deep JSON: objects five levels down, lists of objects, +01:00 times."""
    n = 80
    recs = []
    lat, created, total, paid, ids = [], [], [], [], []
    for i in range(n):
        la = round(rng.uniform(36, 43), 5)
        when = dt.datetime(2026, 1, 1, 0, 0) + dt.timedelta(minutes=rng.randrange(525600))
        tot = rng.randint(100, 99999) / 100
        p = rng.random() < 0.5
        recs.append({
            "id": 1000 + i,
            "cliente": {"nombre": rng.choice(["Lucía", "Mateo", "Sofía", "Hugo"]),
                        "dirección": {"ciudad": rng.choice(["Sevilla", "Bilbao", "Vigo"]), "geo": {"lat": la, "lon": round(rng.uniform(-8, 3), 5)}}},
            "líneas": [{"sku": f"S{rng.randint(1, 99):02d}", "cant": rng.randint(1, 5)} for _ in range(rng.randint(0, 4))],
            "total": tot,
            "creado": when.strftime("%Y-%m-%dT%H:%M:%S") + "+01:00",
            "pagado": p,
        })
        ids.append(1000 + i)
        lat.append(la)
        created.append(when - dt.timedelta(hours=1))
        total.append(tot)
        paid.append(p)
    t = Table("pedidos.json", [Col("id", "int", ids), Col("cliente", "json", [None] * n), Col("líneas", "json", [None] * n), Col("total", "decimal", total),
                               Col("creado", "datetime", created), Col("pagado", "bool", paid)])
    return Dataset("nested_json", "Spanish orders as deep JSON (objects 4 levels down, lists of objects, +01:00 times)",
                   [("pedidos.json", json.dumps(recs, ensure_ascii=False, indent=1).encode())], [t], script=True,
                   extra={"json_col": "cliente", "json_path": "cliente.dirección.geo.lat", "json_truth": lat})


def parquet_structs(rng: random.Random) -> Dataset:
    """A Parquet file with a struct, a map, a list, a decimal(18,2), a Berlin time stamp and Greek text."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    n = 100
    ids = list(range(1, n + 1))
    cents = [rng.randint(-99999, 9999999) for _ in range(n)]
    price = [Decimal(c).scaleb(-2) for c in cents]
    dims = [{"ancho": rng.randint(1, 300) / 2, "alto": rng.randint(1, 300) / 2} for _ in range(n)]
    tags = [[("a", rng.randint(0, 9)), ("b", rng.randint(0, 9))] for _ in range(n)]
    parts = [[f"p{rng.randint(1, 9)}" for _ in range(rng.randint(0, 3))] for _ in range(n)]
    utc = [dt.datetime(2026, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(seconds=rng.randrange(31536000)) for _ in range(n)]
    day = days(rng, n)
    active = [rng.random() < 0.5 for _ in range(n)]
    city = [rng.choice(["Αθήνα", "Θεσσαλονίκη", "Πάτρα", "Ηράκλειο"]) for _ in range(n)]
    table = pa.table({
        "id": pa.array(ids, pa.int64()),
        "τιμή": pa.array(price, pa.decimal128(18, 2)),
        "διαστάσεις": pa.array(dims, pa.struct([("ancho", pa.float64()), ("alto", pa.float64())])),
        "ετικέτες": pa.array(tags, pa.map_(pa.string(), pa.int32())),
        "τεμάχια": pa.array(parts, pa.list_(pa.string())),
        "στιγμή": pa.array(utc, pa.timestamp("us", tz="Europe/Berlin")),
        "ημέρα": pa.array(day, pa.date32()),
        "ενεργό": pa.array(active, pa.bool_()),
        "πόλη": pa.array(city, pa.string()),
    })
    buf = io.BytesIO()
    pq.write_table(table, buf)
    t = Table("δεδομένα.parquet", [Col("id", "int", ids), Col("τιμή", "decimal", [c / 100 for c in cents]), Col("διαστάσεις", "json", [None] * n),
                                   Col("ετικέτες", "json", [None] * n), Col("τεμάχια", "json", [None] * n),
                                   Col("στιγμή", "datetime", [u.replace(tzinfo=None) for u in utc]), Col("ημέρα", "date", day),
                                   Col("ενεργό", "bool", active), Col("πόλη", "text", city)])
    return Dataset("parquet_structs", "Greek Parquet: struct, map and list columns, decimal(18,2), Europe/Berlin time stamps",
                   [("δεδομένα.parquet", buf.getvalue())], [t], script=True)


# Exact factors to kilograms and metres (definitions: 1 lb = 0.45359237 kg, 1 oz = lb / 16, 1 in = 0.0254 m, 1 ft = 12 in).
KG = {"kg": 1.0, "lb": 0.45359237, "g": 0.001, "oz": 0.45359237 / 16, "t": 1000.0}
M = {"cm": 0.01, "mm": 0.001, "m": 1.0, "in": 0.0254, "ft": 0.3048}


def mixed_units(rng: random.Random) -> Dataset:
    """Lab samples: one column mixes kg, lb, g, oz and t (some with a decimal comma, one with no space);
    a length column with its unit in a column of its own."""
    n = 60
    sample = [f"P-{i + 1:03d}" for i in range(n)]
    store = [rng.choice(["Nord", "Süd"]) for _ in range(n)]
    wtxt, wkg = [], []
    for i in range(n):
        unit = ["kg", "lb", "g", "oz", "t"][i % 5]
        if unit == "g":
            v = rng.randint(1, 999)
            text = f"{v} g"
        elif unit == "t":
            v = rng.randint(1, 30) / 10
            text = f"{v} t"
        else:
            v = rng.randint(1, 999) / 10
            text = f"{v} {unit}" if i % 7 else f"{v}{unit}"
            if unit == "kg" and i % 2 == 0:
                text = text.replace(".", ",")
        wtxt.append(text)
        wkg.append(v * KG[unit])
    wtxt[13], wkg[13] = "5 Bananen", None  # no unit anybody knows: blank and counted
    wtxt[29], wkg[29] = "", None  # an empty cell: blank, not counted
    lval = [rng.randint(1, 9999) / 10 for _ in range(n)]
    lunit = [rng.choice(list(M)) for _ in range(n)]
    lm = [v * M[u] for v, u in zip(lval, lunit)]
    rows = [[sample[i], wtxt[i], str(lval[i]), lunit[i], store[i]] for i in range(n)]
    t = Table("proben.csv", [Col("Probe", "text", sample), Col("Gewicht", "text", wtxt), Col("Länge", "decimal", lval),
                             Col("Einheit", "text", lunit), Col("Lager", "text", store)])
    return Dataset("mixed_units", "German lab samples: one column mixes kg / lb / g / oz / t; a length with its unit beside it",
                   [("proben.csv", csv_bytes(t_header(t), rows))], [t], script=True,
                   extra={"mass_kg": wkg, "mass_lost": 1, "length_m": lm})


def t_header(t: Table) -> list[str]:
    return [c.name for c in t.cols]


# rates to EUR typed by the user (made up, fixed)
RATES_EUR = {"EUR": 1.0, "€": 1.0, "USD": 0.92, "$": 0.92, "GBP": 1.17, "£": 1.17, "CHF": 1.05, "JPY": 0.0061,
             "¥": 0.0061}  # ¥ is what currency_signs writes for JPY (added by agent infer: the table lacked it)


def mixed_currency(rng: random.Random) -> Dataset:
    """German expenses: one column mixes €, $, £, CHF and JPY, signs before or after."""
    n = 50
    item = [rng.choice(["Hotel", "Bahn", "Taxi", "Essen"]) for _ in range(n)]
    day = days(rng, n)
    txt, eur, code = [], [], []
    for i in range(n):
        kind = i % 6
        cents = rng.randint(100, 99999)
        if kind == 0:
            txt.append("€" + money(cents, dec=",", grp=".")); c = "EUR"
        elif kind == 1:
            txt.append("$" + money(cents)); c = "USD"
        elif kind == 2:
            txt.append("£" + money(cents)); c = "GBP"
        elif kind == 3:
            txt.append("CHF " + money(cents, grp="'")); c = "CHF"
        elif kind == 4:
            cents = rng.randint(100, 50000) * 100
            txt.append("JPY " + str(cents // 100)); c = "JPY"
        else:
            txt.append(money(cents, dec=",", grp=".") + " €"); c = "EUR"
        code.append(c)
        eur.append(cents / 100 * RATES_EUR[c])
    rows = [[item[i], txt[i], day[i].isoformat()] for i in range(n)]
    t = Table("spesen.csv", [Col("Posten", "text", item), Col("Betrag", "mixed_money", txt), Col("Datum", "date", day)])
    return Dataset("mixed_currency", "German expenses: one column mixes €, $, £, CHF and JPY (sign before or after)",
                   [("spesen.csv", csv_bytes(t_header(t), rows))], [t], extra={"eur": eur, "codes": code})


def currency_signs(rng: random.Random) -> Dataset:
    """English expenses where every cell is a sign and a number with a decimal point: $, €, £ and ¥ in one column."""
    n = 48
    item = [rng.choice(["hotel", "rail", "taxi", "meals"]) for _ in range(n)]
    signs = [("$", "USD"), ("€", "EUR"), ("£", "GBP"), ("¥", "JPY")]
    txt, eur = [], []
    for i in range(n):
        sign, code = signs[i % 4]
        cents = rng.randint(100, 99999) if code != "JPY" else rng.randint(100, 50000) * 100
        txt.append(sign + (money(cents, grp="") if code != "JPY" else str(cents // 100)))
        eur.append(cents / 100 * RATES_EUR[code])
    day = days(rng, n)
    rows = [[item[i], txt[i], day[i].isoformat()] for i in range(n)]
    t = Table("expenses.csv", [Col("item", "text", item), Col("amount", "mixed_money", txt), Col("day", "date", day)])
    return Dataset("currency_signs", "English expenses: $12.50, €9.99, £3.20 and ¥1200 in one column (signs only, decimal points)",
                   [("expenses.csv", csv_bytes(t_header(t), rows))], [t], extra={"eur": eur})


def de_lager(rng: random.Random) -> Dataset:
    """German stock in a ';' file: counts with a thousands point (1.234), prices with a decimal comma."""
    n = 40
    art = [rng.choice(["Schraube", "Mutter", "Dübel", "Nagel"]) for _ in range(n)]
    qty = [rng.choice([1234, 12500, 7, 250, 3000, 45600, 999]) for _ in range(n)]
    price = [rng.randint(5, 99999) for _ in range(n)]
    rows = [[art[i], grouped(qty[i], "."), money(price[i], dec=",", grp=".")] for i in range(n)]
    t = Table("lager.csv", [Col("Artikel", "text", art), Col("Menge", "int", qty), Col("Preis", "decimal", [p / 100 for p in price])])
    return Dataset("de_lager", "German stock: 1.234 counts with a thousands point beside 12,50 prices", [("lager.csv", csv_bytes(t_header(t), rows, delimiter=";"))], [t])


def pivot_report(rng: random.Random) -> Dataset:
    """A Dutch pivot-shaped report: a title, months across, a 'Totaal' column and row, a source line under it."""
    regions = ["Noord", "Oost", "Zuid", "West", "Midden", "Randstad"]
    months = ["jan", "feb", "mrt", "apr", "mei", "jun"]
    vals = [[rng.randint(100, 99999) / 4 for _ in months] for _ in regions]

    def build(wb: Any) -> None:
        ws = wb.add_worksheet("Omzet")
        ws.write(0, 0, "Omzet per regio, eerste halfjaar 2026")
        ws.write_row(2, 0, ["Regio", *months, "Totaal"])
        for i, reg in enumerate(regions):
            ws.write(3 + i, 0, reg)
            for j, v in enumerate(vals[i]):
                ws.write_number(3 + i, 1 + j, v)
            ws.write_number(3 + i, 1 + len(months), sum(vals[i]))
        r = 3 + len(regions)
        ws.write(r, 0, "Totaal")
        for j in range(len(months)):
            ws.write_number(r, 1 + j, sum(v[j] for v in vals))
        ws.write_number(r, 1 + len(months), sum(sum(v) for v in vals))
        ws.write(r + 2, 0, "Bron: interne cijfers, voorlopig")

    cols = [Col("Regio", "text", regions)] + [Col(m, "decimal", [v[j] for v in vals]) for j, m in enumerate(months)]
    cols.append(Col("Totaal", "decimal", [sum(v) for v in vals]))
    t = Table("omzet.xlsx", cols, sheet="Omzet")
    return Dataset("pivot_report", "Dutch pivot-shaped report: title, months across, Totaal row and column, a source line",
                   [("omzet.xlsx", _xlsx(build))], [t], extra={"unpivot": True})


def only_text(rng: random.Random) -> Dataset:
    """A glossary with nothing but text: quoted commas and quotes inside cells."""
    n = 50
    words = ["saudade", "cafuné", "desenrascar", "lusco-fusco", "chuva", "mar", "pão", "coração"]
    word = [rng.choice(words) for _ in range(n)]
    lang = [rng.choice(["português", "galego", "mirandês"]) for _ in range(n)]
    gloss = [rng.choice(["longing, nostalgia", "a tender stroke, through the hair", "to get by, somehow", "dusk"]) for _ in range(n)]
    example = [rng.choice(['ele disse "nunca"', "sem exemplo", 'o "mar", de novo']) for _ in range(n)]
    rows = [[word[i], lang[i], gloss[i], example[i]] for i in range(n)]
    t = Table("glossario.csv", [Col("palavra", "text", word), Col("língua", "text", lang), Col("sentido", "text", gloss), Col("exemplo", "text", example)])
    return Dataset("only_text", "Portuguese glossary of text only, with quoted commas and quotes", [("glossario.csv", csv_bytes(t_header(t), rows))], [t])


def prose_txt(rng: random.Random) -> Dataset:
    """A .txt of prose lines, some with commas or semicolons, no header."""
    n = 120
    words = ["o", "rio", "corre", "devagar", "sob", "a", "ponte", "velha", "e", "chove", "na", "serra", "longe", "luz", "casa"]
    lines = []
    for i in range(n):
        parts = [" ".join(rng.choice(words) for _ in range(rng.randint(2, 6))) for _ in range(rng.randint(1, 3))]
        lines.append((", " if i % 2 else "; ").join(parts) if i % 5 else " ".join(parts))
    return Dataset("prose_txt", "A .txt of 120 prose lines, some with commas or semicolons, no header",
                   [("cadernos.txt", ("\n".join(lines) + "\n").encode())], [], extra={"lines": lines})


def only_dates(rng: random.Random) -> Dataset:
    """Nothing but dates and times in six ways of writing them."""
    n = 40
    d = days(rng, n, first=dt.date(2026, 3, 25))
    when = [dt.datetime.combine(x, dt.time(rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59))) for x in d]
    fr_months = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    en_months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
    rows = [[x.isoformat(), f"{x:%d/%m/%Y}", f"{en_months[x.month - 1]} {x.day}, {x.year}", w.strftime("%Y-%m-%dT%H:%M:%SZ"),
             (w + dt.timedelta(hours=-5)).strftime("%Y-%m-%d %H:%M:%S") + " -05:00", f"{x.day} {fr_months[x.month - 1]} {x.year}"]
            for x, w in zip(d, when)]
    header = ["iso", "dmy", "us_long", "utc_z", "offset", "fr_long"]
    t = Table("dates.csv", [Col("iso", "date", d), Col("dmy", "date", d), Col("us_long", "date", d), Col("utc_z", "datetime", when),
                            Col("offset", "datetime", when), Col("fr_long", "date", d)])
    return Dataset("only_dates", "Only dates and times: ISO, d/m/Y, 'March 9, 2026', Z, -05:00, '9 mars 2026'",
                   [("dates.csv", csv_bytes(header, rows))], [t])


def es_clinica(rng: random.Random) -> Dataset:
    """Spanish clinic in windows-1252: '15 de marzo de 2026', sí/no, 1.234,50 € (€ is byte 0x80)."""
    n = 60
    es_months = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    patient = [rng.choice(["Núñez", "Peña", "Ibáñez", "Muñoz", "Gómez"]) for _ in range(n)]
    hosp = [rng.choice(["Sevilla", "Málaga", "Córdoba", "Cádiz"]) for _ in range(n)]
    day = days(rng, n)
    weight = [rng.randint(400, 1300) for _ in range(n)]
    out = [rng.random() < 0.5 for _ in range(n)]
    cost = [rng.randint(1000, 999999) for _ in range(n)]
    rows = [[patient[i], f"{day[i].day} de {es_months[day[i].month - 1]} de {day[i].year}", money(weight[i], dec=",", grp="", places=1),
             "sí" if out[i] else "no", hosp[i], money(cost[i], dec=",", grp=".") + " €"] for i in range(n)]
    header = ["Paciente", "Fecha de ingreso", "Peso", "Alta", "Hospital", "Coste"]
    t = Table("clinica.csv", [Col("Paciente", "text", patient), Col("Fecha de ingreso", "date", day), Col("Peso", "decimal", [w / 10 for w in weight]),
                              Col("Alta", "bool", out), Col("Hospital", "text", hosp), Col("Coste", "decimal", [c / 100 for c in cost])])
    return Dataset("es_clinica", "Spanish clinic in windows-1252: '15 de marzo de 2026', sí/no, 1.234,50 €",
                   [("clinica.csv", csv_bytes(header, rows, delimiter=";", encoding="cp1252"))], [t], script=True)


def fr_meteo(rng: random.Random) -> Dataset:
    """French weather: '1er mars 2026', U+2212 minus, '85 %' with a no-break space, narrow no-break space groups."""
    n = 60
    fr_months = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    station = [rng.choice(["Brest", "Lyon", "Nice", "Strasbourg", "Besançon"]) for _ in range(n)]
    sky = [rng.choice(["clair", "nuageux", "pluie"]) for _ in range(n)]
    day = days(rng, n)
    day[3] = dt.date(2026, 3, 1)
    temp = [rng.randint(-150, 380) for _ in range(n)]
    hum = [rng.randint(20, 100) for _ in range(n)]
    press = [rng.randint(9800, 10400) for _ in range(n)]
    rows = [[station[i], f"{'1er' if day[i].day == 1 else day[i].day} {fr_months[day[i].month - 1]} {day[i].year}",
             money(temp[i], dec=",", grp="", minus="−", places=1), f"{hum[i]} %", money(press[i], dec=",", grp=" ", places=1), sky[i]]
            for i in range(n)]
    header = ["Station", "Date", "Température", "Humidité", "Pression", "Ciel"]
    t = Table("meteo.csv", [Col("Station", "text", station), Col("Date", "date", day), Col("Température", "decimal", [v / 10 for v in temp]),
                            Col("Humidité", "percent", hum), Col("Pression", "decimal", [p / 10 for p in press]), Col("Ciel", "text", sky)])
    return Dataset("fr_meteo", "French weather: '1er mars 2026', −3,5 with U+2212, '85 %', 1 013,2 with U+202F", [("meteo.csv", csv_bytes(header, rows, delimiter=";"))], [t])


def it_ordini(rng: random.Random) -> Dataset:
    """Italian orders as TSV: 'lunedì 9 marzo 2026', € 1.234,56, sì/no."""
    n = 50
    it_months = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre"]
    it_days = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
    client = [rng.choice(["Rossi", "Bianchi", "Esposito", "Ricci"]) for _ in range(n)]
    zone = [rng.choice(["Nord", "Centro", "Sud", "Isole"]) for _ in range(n)]
    day = days(rng, n)
    amount = [rng.randint(100, 9999999) for _ in range(n)]
    sent = [rng.random() < 0.5 for _ in range(n)]
    qty = [rng.randint(1, 80) for _ in range(n)]
    rows = [[client[i], f"{it_days[day[i].weekday()]} {day[i].day} {it_months[day[i].month - 1]} {day[i].year}", "€ " + money(amount[i], dec=",", grp="."),
             "sì" if sent[i] else "no", str(qty[i]), zone[i]] for i in range(n)]
    header = ["Cliente", "Data", "Importo", "Spedito", "Quantità", "Zona"]
    t = Table("ordini.tsv", [Col("Cliente", "text", client), Col("Data", "date", day), Col("Importo", "decimal", [a / 100 for a in amount]),
                             Col("Spedito", "bool", sent), Col("Quantità", "int", qty), Col("Zona", "text", zone)])
    return Dataset("it_ordini", "Italian orders as TSV: 'lunedì 9 marzo 2026', € 1.234,56, sì/no", [("ordini.tsv", csv_bytes(header, rows, delimiter="\t"))], [t])


def nl_ambig(rng: random.Random) -> Dataset:
    """Dutch shop days with every day and month 12 or less, in a ';' file that writes decimals with a comma."""
    n = 30
    shop = [rng.choice(["Utrecht", "Leiden", "Delft"]) for _ in range(n)]
    day = [dt.date(2026, rng.randint(1, 12), rng.randint(1, 12)) for _ in range(n)]
    amount = [rng.randint(100, 99999) for _ in range(n)]
    rows = [[shop[i], f"{day[i]:%d-%m-%Y}", money(amount[i], dec=",", grp="")] for i in range(n)]
    t = Table("kassa.csv", [Col("Winkel", "text", shop), Col("Datum", "date", day), Col("Bedrag", "decimal", [a / 100 for a in amount])])
    return Dataset("nl_ambig", "Dutch shop days, all parts ≤ 12, ';' and decimal commas say day first", [("kassa.csv", csv_bytes(t_header(t), rows, delimiter=";"))], [t])


def us_ambig(rng: random.Random) -> Dataset:
    """Dates with every part 12 or less and nothing in the file to tell day from month."""
    n = 30
    store = [rng.choice(["Elm", "Oak", "Pine"]) for _ in range(n)]
    day = [dt.date(2026, rng.randint(1, 12), rng.randint(1, 12)) for _ in range(n)]
    amount = [rng.randint(100, 99999) for _ in range(n)]
    rows = [[store[i], f"{day[i]:%m/%d/%Y}", money(amount[i], grp="")] for i in range(n)]
    t = Table("tills.csv", [Col("store", "text", store), Col("day", "ambiguous", day), Col("amount", "decimal", [a / 100 for a in amount])])
    return Dataset("us_ambig", "Dates with all parts ≤ 12 and no other signal: must not be guessed silently", [("tills.csv", csv_bytes(t_header(t), rows))], [t])


def utf16_export(rng: random.Random) -> Dataset:
    """Excel's 'Unicode text' export: UTF-16 LE with a byte-order mark, tabs, Greek and Russian, decimal commas."""
    n = 40
    gr = [rng.choice(["Αθήνα", "Πάτρα", "Λάρισα"]) for _ in range(n)]
    ru = [rng.choice(["Москва", "Казань", "Самара"]) for _ in range(n)]
    amount = [rng.randint(100, 999999) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    rows = [[gr[i], ru[i], money(amount[i], dec=",", grp=""), f"{day[i]:%d.%m.%Y}"] for i in range(n)]
    header = ["Πόλη", "Город", "Сумма", "Дата"]
    data = "﻿".encode("utf-16-le") + csv_bytes(header, rows, delimiter="\t").decode().encode("utf-16-le")
    t = Table("export.txt", [Col("Πόλη", "text", gr), Col("Город", "text", ru), Col("Сумма", "decimal", [a / 100 for a in amount]), Col("Дата", "date", day)])
    return Dataset("utf16_export", "Excel 'Unicode text' export: UTF-16 LE with BOM, tabs, Greek and Russian, decimal commas",
                   [("export.txt", data)], [t], script=True)


def big_ids(rng: random.Random) -> Dataset:
    """Identifiers that must survive as written: leading zeros, 19 digits (beyond 2^53), 25 digits (beyond 64 bits)."""
    n = 40
    plz = [f"{rng.randint(1000, 99999):05d}" for _ in range(n)]
    plz[0] = "01067"
    cust = [f"{rng.randint(1, 999999):08d}" for _ in range(n)]
    cust[0] = "00000123"
    acct = [str(9007199254740993 + rng.randint(0, 10**12) * 2) for _ in range(n)]
    tx = ["".join(str(rng.randint(1, 9)) for _ in range(25)) for _ in range(n)]
    amount = [rng.randint(100, 999999) for _ in range(n)]
    region = [rng.choice(["Ost", "West"]) for _ in range(n)]
    rows = [[plz[i], cust[i], acct[i], tx[i], money(amount[i], grp=""), region[i]] for i in range(n)]
    header = ["plz", "kunde", "konto", "vorgang", "betrag", "gebiet"]
    t = Table("konten.csv", [Col("plz", "exact", plz), Col("kunde", "exact", cust), Col("konto", "exact", acct), Col("vorgang", "exact", tx),
                             Col("betrag", "decimal", [a / 100 for a in amount]), Col("gebiet", "text", region)])
    return Dataset("big_ids", "Identifiers: postal codes with leading zeros, 19-digit accounts (> 2^53), 25-digit ids (> 64 bits)",
                   [("konten.csv", csv_bytes(header, rows))], [t], script=True)


def multiline_pipe(rng: random.Random) -> Dataset:
    """Russian reviews: '|' separated, quoted cells holding line breaks and doubled quotes."""
    n = 30
    author = [rng.choice(["Иванова", "Петров", "Сидоров"]) for _ in range(n)]
    text = [rng.choice(["Отлично", "Хорошо,\nно долго", 'Сказал "да"\nи ушёл', "Плохо | очень"]) for _ in range(n)]
    score = [rng.randint(1, 10) / 2 for _ in range(n)]
    ids = list(range(1, n + 1))
    rows = [[str(ids[i]), author[i], text[i], str(score[i])] for i in range(n)]
    t = Table("отзывы.csv", [Col("id", "exact", [str(i) for i in ids]), Col("автор", "text", author), Col("текст", "text", text), Col("оценка", "decimal", score)])
    return Dataset("multiline_pipe", "Russian reviews: '|' separated, quoted line breaks, doubled quotes, a '|' inside a cell",
                   [("отзывы.csv", csv_bytes(t_header(t), rows, delimiter="|", newline="\n"))], [t])


def ru_sklad(rng: random.Random) -> Dataset:
    """Russian stock (a language outside the word lists): да/нет, '15 марта 2026', 1 234,56 ₽."""
    n = 40
    ru_months = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"]
    store = [rng.choice(["Москва", "Казань", "Новосибирск"]) for _ in range(n)]
    day = days(rng, n, first=dt.date(2026, 3, 25))
    arrive = days(rng, n)
    amount = [rng.randint(100, 9999999) for _ in range(n)]
    paid = [rng.random() < 0.5 for _ in range(n)]
    rows = [[store[i], f"{day[i]:%d.%m.%Y}", money(amount[i], dec=",", grp=" ") + " ₽", "да" if paid[i] else "нет",
             f"{arrive[i].day} {ru_months[arrive[i].month - 1]} {arrive[i].year}"] for i in range(n)]
    header = ["Склад", "Дата", "Сумма", "Оплачено", "Поставка"]
    t = Table("склад.csv", [Col("Склад", "text", store), Col("Дата", "date", day), Col("Сумма", "decimal", [a / 100 for a in amount]),
                            Col("Оплачено", "bool", paid), Col("Поставка", "date", arrive)])
    return Dataset("ru_sklad", "Russian stock (outside the 14 word-list languages): да/нет, '15 марта 2026', 1 234,56 ₽",
                   [("склад.csv", csv_bytes(header, rows, delimiter=";"))], [t])


def korean_numbers(rng: random.Random) -> Dataset:
    """A Numbers file (written by numbers-parser) with Korean names, dates, numbers and checkboxes."""
    from numbers_parser import Document

    n = 30
    name = [rng.choice(["김민준", "이서연", "박지호", "최수아"]) for _ in range(n)]
    team = [rng.choice(["가", "나", "다"]) for _ in range(n)]
    day = days(rng, n)
    score = [rng.randint(0, 100) for _ in range(n)]
    ratio = [rng.randint(0, 1000) / 8 for _ in range(n)]
    ok = [rng.random() < 0.5 for _ in range(n)]
    doc = Document()
    tab = doc.sheets[0].tables[0]
    for c, h in enumerate(["이름", "날짜", "점수", "비율", "통과", "팀"]):
        tab.write(0, c, h)
    for i in range(n):
        tab.write(i + 1, 0, name[i])
        tab.write(i + 1, 1, dt.datetime.combine(day[i], dt.time()))
        tab.write(i + 1, 2, score[i])
        tab.write(i + 1, 3, ratio[i])
        tab.write(i + 1, 4, ok[i])
        tab.write(i + 1, 5, team[i])
    if tab.num_cols > 6:
        tab.delete_column(num_cols=tab.num_cols - 6, start_col=6)
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, "성적.numbers")
    doc.save(path)
    with open(path, "rb") as fh:
        data = fh.read()
    t = Table("성적.numbers", [Col("이름", "text", name), Col("날짜", "date", day), Col("점수", "int", score), Col("비율", "decimal", ratio),
                             Col("통과", "bool", ok), Col("팀", "text", team)])
    return Dataset("korean_numbers", "Numbers file (numbers-parser) with Korean names, dates, numbers, checkboxes",
                   [("성적.numbers", data)], [t], script=True)


DATASETS: dict[str, Callable[[random.Random], Dataset]] = {
    f.__name__: f
    for f in (
        jp_sales, kr_orders, cn_inventory, ar_readings, hi_survey, pl_faktury, cz_mzdy, tr_satis, ch_preise, br_vendas, se_lager,
        iso_weeks, excel_1904, workbook_traps, bom_mixed, server_log, nested_json, parquet_structs, mixed_units, mixed_currency,
        pivot_report, only_text, prose_txt, only_dates, es_clinica, fr_meteo, it_ordini, nl_ambig, us_ambig, utf16_export, big_ids,
        multiline_pipe, ru_sklad, korean_numbers, currency_signs, de_lager,
    )
}


def make(name: str) -> Dataset:
    made = DATASETS[name](random.Random(zlib.crc32(name.encode())))
    assert made.id == name, (made.id, name)
    return made


# ------------------------------------------------------------------ the two heavy files


def wide(cols: int = 3000, rows: int = 60, seed: int = 7) -> tuple[bytes, list[str], list[str], list[list]]:
    """A CSV of `cols` columns: every third whole numbers, every third decimals, every third words.
    Returns (bytes, header, families, columns of Python values)."""
    rng = random.Random(seed)
    header, fams, data = [], [], []
    for j in range(cols):
        kind = j % 3
        header.append(f"m{j + 1:04d}")
        if kind == 0:
            fams.append("int")
            data.append([rng.randint(-999, 99999) for _ in range(rows)])
        elif kind == 1:
            fams.append("decimal")
            data.append([rng.randint(-99999, 999999) / 100 for _ in range(rows)])
        else:
            fams.append("text")
            data.append([rng.choice(["rot", "grün", "blau", "gelb"]) for _ in range(rows)])
    out = io.StringIO()
    out.write(",".join(header) + "\n")
    for i in range(rows):
        out.write(",".join(f"{data[j][i]:.2f}" if fams[j] == "decimal" else str(data[j][i]) for j in range(cols)) + "\n")
    return out.getvalue().encode(), header, fams, data


def thin(rows: int, seed: int = 11) -> tuple[bytes, int, int]:
    """A CSV of `rows` rows and two columns: `k` (0..999) and `v` (hundredths). Returns (bytes, sum of v in hundredths, rows with k = 7)."""
    rng = random.Random(seed)
    ks = [rng.randrange(1000) for _ in range(rows)]
    vs = [rng.randrange(100000) for _ in range(rows)]
    lines = ["k,v"]
    lines.extend(f"{k},{v // 100}.{v % 100:02d}" for k, v in zip(ks, vs))
    return ("\n".join(lines) + "\n").encode(), sum(vs), ks.count(7)
