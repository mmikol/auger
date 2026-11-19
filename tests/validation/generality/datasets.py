"""Synthetic datasets of many domains and shapes, made here in code (nothing is downloaded or read
from outside the project), each with what the app should make of it.

    NAMES                       the regular datasets, in battery order (small: they run in seconds)
    SLOW                        the long one (2,000,000 rows x 8 columns), run on its own
    build(name) -> Dataset      the same bytes for the same name, every time (seeded by the name)

A Dataset holds the files to drop (name, bytes) and, per table the app should list, its columns:
the header as written, the name it should get (None: any name that is not empty and not taken),
the families it may get, every cell as written and what it should read as (None = blank). Nothing
here knows about the practice EDA; no column of it is named by the pipeline, which picks columns by
the type the app reports.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import random
import tempfile
import warnings
import zlib
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable

TEXT, INT, DEC, BOOL, DATE, TIME = (frozenset({f}) for f in ("text", "int", "decimal", "bool", "date", "datetime"))
NUM = INT | DEC
ANY = frozenset({"text", "int", "decimal", "bool", "date", "datetime", "other"})


@dataclass
class Col:
    header: str | None  # the header cell as written (None: the file has no header row)
    name: str | None  # the name the column should get; None: any name that is not empty and not taken
    fams: frozenset[str]  # the families it may get
    texts: list[Any] = field(default_factory=list)  # every cell as written (None: empty)
    values: list[Any] = field(default_factory=list)  # what each cell should read as (None: blank)

    def add(self, text: Any, value: Any) -> None:
        self.texts.append(text)
        self.values.append(value)


@dataclass
class Table:
    cols: list[Col]
    hint: str = ""  # a part of the name the table should get ("" = any)

    @property
    def rows(self) -> int:
        return len(self.cols[0].values) if self.cols else 0

    def truth(self) -> list[list[Any]]:
        return [list(row) for row in zip(*(col.values for col in self.cols))] if self.cols else []


@dataclass
class Dataset:
    name: str
    domain: str
    shape: str  # what is awkward about it, in a few words
    files: list[tuple[str, bytes]]
    tables: list[Table]
    main: int = 0  # the table the pipeline runs on
    slow: bool = False


def _rng(name: str) -> random.Random:
    return random.Random(zlib.crc32(name.encode()))


# ---------------------------------------------------------------- writing files


def delimited(table: Table, delimiter: str = ",", encoding: str = "utf-8", header: bool = True, newline: str = "\n") -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter, lineterminator=newline)
    if header:
        writer.writerow(["" if col.header is None else col.header for col in table.cols])
    for row in zip(*(col.texts for col in table.cols)):
        writer.writerow(["" if cell is None else cell for cell in row])
    text = out.getvalue()
    return ("﻿" + text).encode("utf-16-le") if encoding == "utf-16" else text.encode(encoding)


def money_us(x: float) -> str:
    return f"{'-' if x < 0 else ''}${abs(x):,.2f}"


def eu_number(x: float, places: int = 2) -> str:
    """1234.5 -> 1.234,50"""
    return f"{x:,.{places}f}".replace(",", "\0").replace(".", ",").replace("\0", ".")


def _day(rng: random.Random, start: dt.date = dt.date(2026, 1, 1), days: int = 180) -> dt.date:
    return start + dt.timedelta(days=rng.randint(0, days - 1))


# ---------------------------------------------------------------- the datasets


def retail_usd() -> Dataset:
    r = _rng("retail_usd")
    cols = [
        Col("order_id", "order_id", TEXT), Col("store", "store", TEXT), Col("category", "category", TEXT),
        Col("qty", "qty", INT), Col("unit_price", "unit_price", DEC), Col("revenue", "revenue", DEC),
        Col("order_date", "order_date", DATE), Col("paid", "paid", BOOL),
    ]  # fmt: skip
    cats = ["Toys", "Garden", "Kitchen", "Books", "Sports", "Audio"]
    for i in range(400):
        q = r.randint(1, 20)
        p = round(r.uniform(0.5, 2500), 2)
        rev = round(q * p * (-1 if r.random() < 0.05 else 1), 2)
        day = _day(r)
        paid = r.random() < 0.8
        cols[0].add(f"R-{10000 + i}", f"R-{10000 + i}")
        cols[1].add(f"Store {r.randint(1, 12):02d}", None)
        cols[1].values[-1] = cols[1].texts[-1]
        cat = r.choice(cats)
        cols[2].add(cat, cat)
        if r.random() < 0.02:
            cols[3].add(None, None)
        else:
            cols[3].add(str(q), q)
        cols[4].add(money_us(p), p)
        cols[5].add(money_us(rev), rev)
        cols[6].add(day.isoformat(), day)
        cols[7].add("yes" if paid else "no", paid)
    table = Table(cols, "sales")
    return Dataset("retail_usd", "retail", '"$1,234.50", "-$5.00", yes/no', [("sales.csv", delimited(table))], [table])


def retail_eur() -> Dataset:
    r = _rng("retail_eur")
    cols = [
        Col("order_ref", "order_ref", TEXT), Col("region", "region", TEXT), Col("amount_eur", "amount_eur", DEC),
        Col("units", "units", INT), Col("vat", "vat", DEC), Col("booked", "booked", DATE),
    ]  # fmt: skip
    regions = ["Nord", "Süd", "Ost", "West", "Zentrum"]
    for i in range(300):
        x = round(r.uniform(5, 25000), 2)
        text = f"€{eu_number(x)}" if i % 2 else f"{eu_number(x)} €"
        day = _day(r, days=300)
        vat = r.choice([19, 7, 0])
        cols[0].add(f"EU-{i:04d}-{r.choice('ABC')}", None)
        cols[0].values[-1] = cols[0].texts[-1]
        region = r.choice(regions)
        cols[1].add(region, region)
        cols[2].add(text, x)
        u = r.randint(1, 99)
        cols[3].add(str(u), u)
        cols[4].add(f"{vat}%", vat / 100)
        cols[5].add(day.strftime("%d.%m.%Y"), day)
    table = Table(cols, "orders_eu")
    return Dataset("retail_eur", "retail (Europe)", '"€1.234,50" and "1.234,50 €", 19%, dd.mm.yyyy', [("orders_eu.csv", delimited(table))], [table])


def currency_world() -> Dataset:
    r = _rng("currency_world")
    writers: list[tuple[str, frozenset, Callable[[float], str], bool]] = [
        ("sek", DEC, lambda x: f"{x:,.2f}".replace(",", " ").replace(".", ",") + " kr", False),
        ("pln", DEC, lambda x: f"{x:,.2f}".replace(",", " ").replace(".", ",") + " zł", False),
        ("chf", DEC, lambda x: "CHF " + f"{x:,.2f}".replace(",", "'"), False),
        ("krw", NUM, lambda x: f"₩{x:,.0f}", True),
        ("inr_lakh", DEC, lambda x: "₹" + _lakh(x), False),
        ("brl", DEC, lambda x: "R$ " + eu_number(x), False),
        ("try_", DEC, lambda x: "₺" + eu_number(x), False),
        ("gbp", DEC, lambda x: f"£{x:,.2f}", False),
        ("jpy", NUM, lambda x: f"¥{x:,.0f}", True),
    ]
    cols = [Col(name, name, fams) for name, fams, _, _ in writers]
    for _ in range(120):
        for col, (_, _, write, whole) in zip(cols, writers):
            x = float(r.randint(1000, 9_000_000)) if whole else round(r.uniform(1000, 900_000), 2)
            col.add(write(x), int(x) if whole else x)
    table = Table(cols, "fx")
    return Dataset("currency_world", "international sales", "kr, zł, CHF 1'234.50, ₩, ₹1,23,456.50, R$, ₺", [("fx.csv", delimited(table))], [table])


def _lakh(x: float) -> str:
    """Indian grouping: 1,23,456.50"""
    whole, frac = f"{x:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join([*groups, tail]) + "." + frac


def hr_intl() -> Dataset:
    r = _rng("hr_intl")
    heads = [
        ("Prénom", "Prénom", TEXT), ("Nom", "Nom", TEXT), ("部门", "部门", TEXT), ("入社日", "入社日", DATE),
        ("Salário", "Salário", DEC), ("⭐ Bewertung", "⭐ Bewertung", INT), (" Start date ", "Start date", DATE),
        ('Nick "name"', 'Nick "name"', TEXT), ("Name", "Name", TEXT), ("Name", None, TEXT), ("", None, TEXT),
        ("Größe (cm)", "Größe (cm)", INT),
    ]  # fmt: skip
    cols = [Col(h, n, f) for h, n, f in heads]
    first = ["Zoë", "Andrés", "Björn", "Chloé", "Łukasz", "Søren", "Ana", "Jürgen", "Noémie", "Ğül"]
    last = ["Müller", "García", "Øster", "Dupont", "Kowalski", "Nakamura", "Silva", "O'Brien"]
    depts = ["销售", "研发", "财务", "人事"]
    for i in range(150):
        f, l = r.choice(first), r.choice(last)
        hired, start = _day(r, dt.date(2015, 1, 1), 3000), _day(r, dt.date(2026, 1, 1), 60)
        salary = round(r.uniform(1800, 9500), 2)
        rating, height = r.randint(1, 5), r.randint(150, 200)
        nick = r.choice(['"Ace"', "the 'kid'", "Zé", "—"])
        for col, text, value in zip(
            cols,
            [f, l, r.choice(depts), hired.isoformat(), f"{salary:.2f}", str(rating), start.isoformat(), nick,
             f"{f} {l}", f"{f.lower()}.{i}@example.org", f"X{i % 7}", str(height)],
            [f, l, None, hired, salary, rating, start, nick, f"{f} {l}", f"{f.lower()}.{i}@example.org", f"X{i % 7}", height],
        ):  # fmt: skip
            col.add(text, value if col is not cols[2] else text)
    table = Table(cols, "people")
    return Dataset("hr_intl", "HR", "accents, CJK, emoji, spaces, quotes, duplicate and empty headers", [("people.csv", delimited(table))], [table])


def sensor_ts() -> Dataset:
    r = _rng("sensor_ts")
    cols = [
        Col("sensor", "sensor", TEXT), Col("ts_utc", "ts_utc", TIME), Col("ts_local", "ts_local", TIME),
        Col("temp_c", "temp_c", DEC), Col("humidity", "humidity", INT), Col("battery", "battery", DEC),
    ]  # fmt: skip
    moment = dt.datetime(2026, 3, 29, 0, 59, 30)
    switch = dt.datetime(2026, 3, 29, 1, 0, 0)  # summer time in Europe starts at 01:00 UTC
    for i in range(1000):
        moment += dt.timedelta(seconds=3600 if i % 97 == 96 else r.choice([1, 1, 1, 2]))
        offset = 2 if moment >= switch else 1
        local = moment + dt.timedelta(hours=offset)
        temp = round(r.uniform(-12, 31), 2)
        battery = r.randint(5, 100)
        sensor = f"S-{r.randint(1, 5):02d}"
        cols[0].add(sensor, sensor)
        cols[1].add(moment.strftime("%Y-%m-%dT%H:%M:%SZ"), moment)
        cols[2].add(local.strftime("%Y-%m-%d %H:%M:%S") + f"+{offset:02d}:00", moment)
        cols[3].add(f"{temp:.2f}", temp)
        h = r.randint(20, 95)
        cols[4].add(str(h), h)
        cols[5].add(f"{battery}%", battery / 100)
    table = Table(cols, "readings")
    return Dataset("sensor_ts", "IoT sensors", "seconds, gaps, Z and +01:00/+02:00 across a DST switch, 87%", [("readings.csv", delimited(table))], [table])


def survey() -> Dataset:
    r = _rng("survey")
    likert = ["Strongly disagree", "Disagree", "Neutral", "Agree", "Strongly agree"]
    comments = [
        "Great, fast, friendly", 'Said "soon", never came', "Line one\nline two", "👍 ok", "Ça va, merci",
        "Too expensive; would not buy again", "10/10", "", None,
    ]  # fmt: skip
    cols = [
        Col("respondent", "respondent", TEXT), Col("submitted", "submitted", TIME), Col("q1", "q1", TEXT),
        Col("q2_score", "q2_score", INT), Col("nps", "nps", INT), Col("comment", "comment", TEXT),
        Col("would_recommend", "would_recommend", BOOL),
    ]  # fmt: skip
    for i in range(250):
        rid = "".join(r.choice("abcdef") for _ in range(2)) + f"{r.randint(0, 0xFFFFFF):06x}"
        at = dt.datetime(2026, 3, 1) + dt.timedelta(seconds=r.randint(0, 30 * 86400))
        q1 = r.choice(likert)
        q2, nps = r.randint(1, 5), r.randint(0, 10)
        comment = r.choice(comments)
        yes = r.random() < 0.6
        cols[0].add(rid, rid)
        cols[1].add(at.strftime("%Y-%m-%d %H:%M:%S"), at)
        cols[2].add(q1, q1)
        cols[3].add(str(q2), q2)
        cols[4].add(str(nps), nps)
        cols[5].add(comment, comment or None)
        cols[6].add("Yes" if yes else "No", yes)
    table = Table(cols, "answers")
    return Dataset("survey", "survey", "free text with commas, quotes, line breaks, emoji; Likert", [("answers.csv", delimited(table))], [table])


def finance() -> Dataset:
    r = _rng("finance")
    cols = [
        Col("account", "account", TEXT), Col("period_end", "period_end", DATE), Col("amount", "amount", DEC),
        Col("pct_change", "pct_change", DEC), Col("fx_rate", "fx_rate", DEC), Col("budget", "budget", NUM),
    ]  # fmt: skip
    ends = [dt.date(2026, m + 1, 1) - dt.timedelta(days=1) for m in range(1, 12)]
    for _ in range(200):
        account = f"{r.randint(1, 99999):06d}"
        x = round(r.uniform(-50000, 50000), 2)
        pct = round(r.uniform(-30, 30), 1)
        fx = round(r.uniform(0.5, 1.5), 4)
        b = r.choice([(f"{n / 10:g}M", n * 100_000) for n in range(1, 40)] + [(f"{n}K", n * 1000) for n in range(1, 900, 37)])
        end = r.choice(ends)
        cols[0].add(account, account)
        cols[1].add(end.isoformat(), end)
        cols[2].add(f"({abs(x):,.2f})" if x < 0 else f"{x:,.2f}", x)
        cols[3].add(f"{pct:g}%", round(pct / 100, 6))
        cols[4].add(f"{fx:.4f}", fx)
        cols[5].add(b[0], b[1])
    table = Table(cols, "ledger")
    return Dataset("finance", "finance", "(1,234.00) negatives, 12.5%, 1.2M / 350K, zero-led accounts", [("ledger.csv", delimited(table))], [table])


def euro_csv() -> Dataset:
    r = _rng("euro_csv")
    cols = [
        Col("Kunde", "Kunde", TEXT), Col("Stadt", "Stadt", TEXT), Col("Betrag", "Betrag", DEC),
        Col("Menge", "Menge", INT), Col("Datum", "Datum", DATE), Col("Rabatt", "Rabatt", DEC),
    ]  # fmt: skip
    names = ["Société Générale", "Müller GmbH", "Ærø Fisk", "Øresund AB", "Straße & Söhne", "Café Noël"]
    cities = ["München", "Köln", "Zürich", "Genève", "Málaga"]
    for _ in range(180):
        x = round(r.uniform(1, 99999), 2)
        day = _day(r, dt.date(2025, 6, 1), 300)
        rebate = round(r.choice([0, 2.5, 5.5, 10]), 1)
        name, city, m = r.choice(names), r.choice(cities), r.randint(1, 500)
        cols[0].add(name, name)
        cols[1].add(city, city)
        cols[2].add(eu_number(x), x)
        cols[3].add(str(m), m)
        cols[4].add(day.strftime("%d/%m/%Y"), day)
        cols[5].add(eu_number(rebate, 1) + "%", round(rebate / 100, 6))
    table = Table(cols, "rechnungen")
    file = delimited(table, delimiter=";", encoding="cp1252", newline="\r\n")
    return Dataset("euro_csv", "invoices (Germany)", "semicolon, Windows-1252, 1.234,56, dd/mm/yyyy, 5,5%", [("rechnungen.csv", file)], [table])


def dates_ambiguous_eu() -> Dataset:
    r = _rng("dates_ambiguous_eu")
    cols = [Col("Datum", "Datum", DATE), Col("Betrag", "Betrag", DEC), Col("Ort", "Ort", TEXT)]
    for _ in range(60):
        day = dt.date(2026, r.randint(1, 12), r.randint(1, 12))
        x = round(r.uniform(1, 500), 2)
        place = r.choice(["Lyon", "Gent", "Graz", "Bern"])
        cols[0].add(day.strftime("%d/%m/%Y"), day)
        cols[1].add(eu_number(x), x)
        cols[2].add(place, place)
    table = Table(cols, "kasse")
    file = delimited(table, delimiter=";")
    return Dataset("dates_ambiguous_eu", "till receipts (Europe)", "semicolon + decimal comma, every date dd/mm with day <= 12", [("kasse.csv", file)], [table])


def headerless() -> Dataset:
    r = _rng("headerless")
    cols = [Col(None, None, INT | TEXT), Col(None, None, TEXT), Col(None, None, DEC), Col(None, None, DATE), Col(None, None, BOOL)]
    for i in range(200):
        x = round(r.uniform(1, 100), 2)
        day = _day(r)
        flag = r.random() < 0.5
        product = r.choice(["Widget", "Gadget", "Sprocket", "Gizmo"])
        cols[0].add(str(1001 + i), None)
        cols[0].values[-1] = 1001 + i
        cols[1].add(product, product)
        cols[2].add(f"{x:.2f}", x)
        cols[3].add(day.isoformat(), day)
        cols[4].add("true" if flag else "false", flag)
    table = Table(cols, "export")
    return Dataset("headerless", "machine export", "no header row", [("export.csv", delimited(table, header=False))], [table])


def excel_multi() -> Dataset:
    import xlsxwriter

    r = _rng("excel_multi")
    report = Table([Col("Region", None, TEXT), Col(None, None, INT), Col(None, None, DEC), Col(None, None, INT), Col(None, None, DEC)], "Report")
    lookup = Table([Col("region", "region", TEXT), Col("manager", "manager", TEXT)], "Lookup")
    daily = Table([Col("day", "day", DATE), Col("value", "value", DEC), Col("ok", "ok", BOOL)], "Daily")
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    sheet = book.add_worksheet("Report")
    sheet.write(0, 0, "Quarterly sales report")
    sheet.write(1, 0, "Generated 2026-04-01 by finance")
    head = book.add_format({"bold": True, "align": "center"})
    sheet.merge_range(3, 0, 4, 0, "Region", head)
    sheet.merge_range(3, 1, 3, 2, "Q1", head)
    sheet.merge_range(3, 3, 3, 4, "Q2", head)
    for c, word in enumerate(["Units", "Revenue", "Units", "Revenue"], start=1):
        sheet.write(4, c, word, head)
    sums = [0, 0.0, 0, 0.0]
    for i in range(40):
        region = f"Region {i + 1:02d}"
        cells = [r.randint(10, 900), round(r.uniform(100, 90000), 2), r.randint(10, 900), round(r.uniform(100, 90000), 2)]
        sheet.write(5 + i, 0, region)
        report.cols[0].add(region, region)
        for c, value in enumerate(cells, start=1):
            sheet.write_number(5 + i, c, value)
            report.cols[c].add(value, value)
            sums[c - 1] += value
    sheet.write(45, 0, "Total")
    for c, value in enumerate(sums, start=1):
        sheet.write_number(45, c, round(value, 2))
    names = ["Ana", "Bo", "Cyd", "Dee"]
    sheet = book.add_worksheet("Lookup")
    sheet.write_row(0, 0, ["region", "manager"])
    for i in range(40):
        region, who = f"Region {i + 1:02d}", names[i % 4]
        sheet.write_row(1 + i, 0, [region, who])
        lookup.cols[0].add(region, region)
        lookup.cols[1].add(who, who)
    sheet = book.add_worksheet("Daily")
    sheet.write_row(0, 0, ["day", "value", "ok"])
    shown = book.add_format({"num_format": "yyyy-mm-dd"})
    for i in range(90):
        day = dt.date(2026, 1, 1) + dt.timedelta(days=i)
        value = round(r.uniform(-50, 50), 3)
        ok = r.random() < 0.7
        sheet.write_datetime(1 + i, 0, dt.datetime.combine(day, dt.time()), shown)
        sheet.write_number(1 + i, 1, value)
        sheet.write_boolean(1 + i, 2, ok)
        daily.cols[0].add(day, day)
        daily.cols[1].add(value, value)
        daily.cols[2].add(ok, ok)
    book.close()
    return Dataset(
        "excel_multi", "sales report (Excel)", "3 sheets, title block, merged two-row header, totals row",
        [("report.xlsx", out.getvalue())], [report, lookup, daily],
    )  # fmt: skip


def numbers_doc() -> Dataset:
    from numbers_parser import Document

    r = _rng("numbers_doc")
    lines = Table(
        [Col("Order", "Order", TEXT), Col("Customer", "Customer", TEXT), Col("Amount", "Amount", DEC),
         Col("Shipped", "Shipped", DATE), Col("Paid", "Paid", BOOL), Col("Qty", "Qty", INT)], "Lines",
    )  # fmt: skip
    rates = Table([Col("Region", "Region", TEXT), Col("Rate", "Rate", DEC)], "Rates")
    doc = Document(num_rows=61, num_cols=6)
    sheet = doc.sheets[0]
    sheet.name = "Orders"
    table = sheet.tables[0]
    table.name = "Lines"
    for c, col in enumerate(lines.cols):
        table.write(0, c, col.header)
    for i in range(60):
        row = [f"A{i + 1:03d}", r.choice(["Acme", "Beta Ltd", "Gamma GmbH"]), round(r.uniform(1, 5000), 2),
               dt.datetime(2026, 1, 1) + dt.timedelta(days=r.randint(0, 120)), r.random() < 0.5, r.randint(1, 30)]  # fmt: skip
        for c, value in enumerate(row):
            table.write(1 + i, c, value)
            lines.cols[c].add(value, value.date() if isinstance(value, dt.datetime) else value)
    doc.add_sheet("Rates", "Rates", num_rows=5, num_cols=2)
    table = doc.sheets[1].tables[0]
    table.write(0, 0, "Region")
    table.write(0, 1, "Rate")
    for i, (region, rate) in enumerate([("North", 1.5), ("South", 2.25), ("East", 0.75), ("West", 3.0)]):
        table.write(1 + i, 0, region)
        table.write(1 + i, 1, rate)
        rates.cols[0].add(region, region)
        rates.cols[1].add(rate, rate)
    with tempfile.TemporaryDirectory() as folder, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        path = Path(folder) / "book.numbers"
        doc.save(str(path))
        content = path.read_bytes()
    return Dataset("numbers_doc", "orders (Apple Numbers)", "a .numbers file, two sheets", [("book.numbers", content)], [lines, rates])


def jsonl_nested() -> Dataset:
    r = _rng("jsonl_nested")
    cols = [
        Col("id", "id", INT | TEXT), Col("user", "user", TEXT), Col("tags", "tags", TEXT),
        Col("amount", "amount", DEC), Col("ts", "ts", TIME), Col("active", "active", BOOL),
    ]  # fmt: skip
    lines = []
    for i in range(300):
        user = {"name": r.choice(["ann", "bo", "cy"]), "geo": {"lat": round(r.uniform(-60, 60), 3), "lon": round(r.uniform(-150, 150), 3)}}
        tags = r.sample(["red", "green", "blue", "x,y"], r.randint(0, 3))
        amount = None if r.random() < 0.1 else round(r.uniform(0.5, 999), 2)
        ts = dt.datetime(2026, 2, 1) + dt.timedelta(minutes=r.randint(0, 40000))
        active = r.random() < 0.5
        record = {"id": 5000 + i, "user": user, "tags": tags, "amount": amount, "ts": ts.strftime("%Y-%m-%dT%H:%M:%S"), "active": active}
        lines.append(json.dumps(record, ensure_ascii=False))
        for col, value in zip(cols, [5000 + i, user, tags, amount, ts, active]):
            col.add(record[col.header], value)
    table = Table(cols, "events")
    return Dataset("jsonl_nested", "app events (JSON lines)", "nested objects and lists, nulls", [("events.jsonl", ("\n".join(lines) + "\n").encode())], [table])


def parquet_typed() -> Dataset:
    import pyarrow as pa
    import pyarrow.parquet as pq

    r = _rng("parquet_typed")
    n = 250
    ids = list(range(1, n + 1))
    prices = [Decimal(f"{r.uniform(0, 9999):.4f}") for _ in range(n)]
    tags = [r.sample(["a", "b", "c", "d"], r.randint(0, 3)) for _ in range(n)]
    qty = [None if i % 11 == 0 else r.randint(-5, 500) for i in range(n)]
    ts = [dt.datetime(2026, 1, 1, 8) + dt.timedelta(seconds=r.randint(0, 10**7)) for _ in range(n)]
    days = [dt.date(2025, 1, 1) + dt.timedelta(days=r.randint(0, 700)) for _ in range(n)]
    ok = [r.random() < 0.5 for _ in range(n)]
    label = [None if i % 7 == 0 else r.choice(["alpha", "beta", "gamma"]) for i in range(n)]
    arrow = pa.table({
        "id": pa.array(ids, pa.int64()), "price": pa.array(prices, pa.decimal128(18, 4)),
        "tags": pa.array(tags, pa.list_(pa.string())), "qty": pa.array(qty, pa.int32()),
        "ts": pa.array(ts, pa.timestamp("us")), "day": pa.array(days, pa.date32()), "ok": pa.array(ok, pa.bool_()),
        "label": pa.array(label, pa.string()),
    })  # fmt: skip
    out = io.BytesIO()
    pq.write_table(arrow, out)
    fams = [INT | TEXT, DEC, TEXT, INT, TIME, DATE, BOOL, TEXT]
    cols = [Col(name, name, fam) for name, fam in zip(arrow.column_names, fams)]
    for values, col in zip([ids, [float(p) for p in prices], tags, qty, ts, days, ok, label], cols):
        for value in values:
            col.add(value, value)
    table = Table(cols, "items")
    return Dataset("parquet_typed", "catalogue (Parquet)", "decimal128(18,4), list<string>, int32 nulls, timestamp", [("items.parquet", out.getvalue())], [table])


def wide() -> Dataset:
    r = _rng("wide")
    kinds = [INT, DEC, TEXT, DATE, BOOL]
    cols = [Col(f"v{i:04d}", f"v{i:04d}", kinds[i % 5]) for i in range(1000)]
    for _ in range(200):
        for i, col in enumerate(cols):
            kind = i % 5
            if kind == 0:
                v = r.randint(-1000, 1000)
                col.add(str(v), v)
            elif kind == 1:
                v = round(r.uniform(-100, 100), 3)
                col.add(f"{v:.3f}", v)
            elif kind == 2:
                v = r.choice(["p", "q", "r", "s", "t"])
                col.add(v, v)
            elif kind == 3:
                v = _day(r, days=365)
                col.add(v.isoformat(), v)
            else:
                v = r.random() < 0.5
                col.add("true" if v else "false", v)
    table = Table(cols, "wide")
    return Dataset("wide", "lab panel (wide)", "1,000 columns x 200 rows", [("wide.csv", delimited(table))], [table])


def blank_cols() -> Dataset:
    r = _rng("blank_cols")
    cols = [
        Col("id", "id", INT | TEXT), Col("name", "name", TEXT), Col("empty_a", "empty_a", ANY), Col("empty_b", "empty_b", ANY),
        Col("value", "value", DEC), Col("spaces", "spaces", ANY),
    ]  # fmt: skip
    for i in range(100):
        v = round(r.uniform(0, 10), 2)
        name = r.choice(["x", "y", "z"])
        cols[0].add(str(i + 1), i + 1)
        cols[1].add(name, name)
        cols[2].add(None, None)
        cols[3].add(None, None)
        cols[4].add(f"{v:.2f}", v)
        cols[5].add("   ", None)
    table = Table(cols, "sparse")
    return Dataset("blank_cols", "sparse export", "two all-blank columns and one of spaces only", [("sparse.csv", delimited(table))], [table])


def zero_rows() -> Dataset:
    table = Table([Col("alpha", "alpha", ANY), Col("beta", "beta", ANY), Col("gamma", "gamma", ANY)], "empty")
    return Dataset("zero_rows", "empty extract", "a header and no rows", [("empty.csv", b"alpha,beta,gamma\n")], [table])


def ids_zeros() -> Dataset:
    r = _rng("ids_zeros")
    cols = [
        Col("customer_no", "customer_no", TEXT), Col("Kundennummer", "Kundennummer", TEXT), Col("zip", "zip", TEXT),
        Col("sku", "sku", TEXT), Col("card", "card", TEXT), Col("n° client", "n° client", TEXT), Col("Menge", "Menge", INT),
    ]  # fmt: skip
    order = list(range(1, 121))
    r.shuffle(order)
    clients = r.sample(range(100000, 999999), 120)
    for i in range(120):
        values = [str(i + 1), str(order[i]), f"{r.randint(0, 99999):05d}" if i % 3 else f"0{r.randint(1000, 9999)}",
                  f"{r.randint(1, 999):06d}", "4" + "".join(r.choice("0123456789") for _ in range(15)), str(clients[i])]  # fmt: skip
        for col, text in zip(cols, values):
            col.add(text, text)
        m = r.randint(1, 50)
        cols[6].add(str(m), m)
    table = Table(cols, "kunden")
    return Dataset("ids_zeros", "customer master", "ids with leading zeros, 16 digits, id names in English / German / French", [("kunden.csv", delimited(table))], [table])


def booleans() -> Dataset:
    r = _rng("booleans")
    pairs = [("yn", "Y", "N", BOOL), ("yes_no", "yes", "no", BOOL), ("one_zero", "1", "0", BOOL | INT), ("true_false", "TRUE", "FALSE", BOOL),
             ("t_f", "t", "f", BOOL), ("ja_nein", "ja", "nein", BOOL), ("oui_non", "oui", "non", BOOL), ("si_no", "sí", "no", BOOL)]  # fmt: skip
    cols = [Col(name, name, fams) for name, _, _, fams in pairs] + [Col("value", "value", INT)]
    for _ in range(80):
        for col, (_, yes, no, _) in zip(cols, pairs):
            flag = r.random() < 0.5
            col.add(yes if flag else no, flag)
        v = r.randint(0, 999)
        cols[-1].add(str(v), v)
    table = Table(cols, "flags")
    return Dataset("booleans", "checklist", "Y/N, yes/no, 1/0, TRUE/FALSE, t/f, ja/nein, oui/non, sí/no", [("flags.csv", delimited(table))], [table])


def mixed_types() -> Dataset:
    r = _rng("mixed_types")
    cols = [Col("mostly_num", "mostly_num", DEC), Col("half", "half", TEXT), Col("int_dec", "int_dec", DEC),
            Col("date_mix", "date_mix", DATE), Col("code", "code", TEXT)]  # fmt: skip
    strays = {17: ("n/a", None), 60: ("?", None), 101: ("see note", None), 150: ("12 kg", None)}
    for i in range(200):
        x = round(r.uniform(0, 100), 2)
        cols[0].add(*strays.get(i, (f"{x:.2f}", x)))
        if i % 2:
            word = r.choice(["low", "high", "mid"])
            cols[1].add(word, word)
        else:
            n = r.randint(1, 99)
            cols[1].add(str(n), str(n))
        if i % 3:
            n = r.randint(1, 99)
            cols[2].add(str(n), n)
        else:
            y = round(r.uniform(0, 99), 1)
            cols[2].add(f"{y:.1f}", y)
        day = dt.date(2026, r.randint(1, 12), r.randint(13, 28))
        cols[3].add([day.isoformat(), day.strftime("%m/%d/%Y"), day.strftime("%d %b %Y")][i % 3], day)
        code = f"{r.choice('ABC')}{r.randint(1, 99)}"
        cols[4].add(code, code)
    table = Table(cols, "mixed")
    return Dataset("mixed_types", "hand-kept log", "strays in a number column, half words, ints + decimals, three date layouts", [("mixed.csv", delimited(table))], [table])


def unicode_text() -> Dataset:
    r = _rng("unicode_text")
    cities = ["東京", "القاهرة", "Москва", "São Paulo", "Zürich", "🏙️ Metro", "Ελλάδα"]
    cols = [Col("city", "city", TEXT), Col("segment", "segment", TEXT), Col("amount", "amount", DEC), Col("day", "day", DATE)]
    for _ in range(200):
        city, seg = r.choice(cities), r.choice(["α", "β", "γ", "δ"])
        x = round(r.uniform(1, 1000), 2)
        day = _day(r)
        for col, text, value in zip(cols, [city, seg, f"{x:.2f}", day.isoformat()], [city, seg, x, day]):
            col.add(text, value)
    table = Table(cols, "world")
    return Dataset("unicode_text", "world sales", "CJK, Arabic, Cyrillic, Greek, emoji values", [("world.csv", delimited(table))], [table])


def utf16_tsv() -> Dataset:
    r = _rng("utf16_tsv")
    cols = [Col("Name", "Name", TEXT), Col("Ort", "Ort", TEXT), Col("Wert", "Wert", DEC), Col("Datum", "Datum", DATE)]
    for _ in range(150):
        name, place = r.choice(["Jörg", "Ånne", "Çelik", "Đorđe"]), r.choice(["Düsseldorf", "Linz", "Brno"])
        x = round(r.uniform(0, 1000), 1)
        day = _day(r)
        for col, text, value in zip(cols, [name, place, f"{x:.1f}", day.isoformat()], [name, place, x, day]):
            col.add(text, value)
    table = Table(cols, "unicode_text")
    file = delimited(table, delimiter="\t", encoding="utf-16", newline="\r\n")
    return Dataset("utf16_tsv", "Excel 'Unicode text' export", "UTF-16 LE with BOM, tabs, CRLF", [("unicode_text.txt", file)], [table])


def excel_two_blocks() -> Dataset:
    """One sheet holding two tables side by side, a blank column between them."""
    import xlsxwriter

    r = _rng("excel_two_blocks")
    left = Table([Col("region", "region", TEXT), Col("units", "units", INT), Col("revenue", "revenue", DEC)], "")
    right = Table([Col("code", "code", TEXT), Col("rate", "rate", DEC)], "")
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    sheet = book.add_worksheet("Data")
    sheet.write_row(0, 0, ["region", "units", "revenue"])
    sheet.write_row(0, 4, ["code", "rate"])
    for i in range(20):
        row = [f"R{i % 5}", r.randint(1, 99), round(r.uniform(1, 999), 2)]
        sheet.write_row(1 + i, 0, row)
        for col, value in zip(left.cols, row):
            col.add(value, value)
    for i in range(10):
        row = [f"C{i:02d}", round(r.uniform(0, 1), 3)]
        sheet.write_row(1 + i, 4, row)
        for col, value in zip(right.cols, row):
            col.add(value, value)
    book.close()
    return Dataset("excel_two_blocks", "planning sheet (Excel)", "two tables side by side on one sheet", [("plan.xlsx", out.getvalue())], [left, right])


def csv_preamble() -> Dataset:
    """A report export: title lines and a blank line above the header."""
    r = _rng("csv_preamble")
    cols = [Col("id", "id", INT | TEXT), Col("product", "product", TEXT), Col("amount", "amount", DEC), Col("day", "day", DATE)]
    for i in range(50):
        x, day, product = round(r.uniform(1, 500), 2), _day(r), r.choice(["tea", "coffee", "cocoa"])
        for col, text, value in zip(cols, [str(i + 1), product, f"{x:.2f}", day.isoformat()], [i + 1, product, x, day]):
            col.add(text, value)
    table = Table(cols, "extract")
    file = b"Sales extract\nPeriod: 2026-01-01 to 2026-06-30\n\n" + delimited(table)
    return Dataset("csv_preamble", "report export", "two title lines and a blank line above the header", [("extract.csv", file)], [table])


def month_names() -> Dataset:
    """Dates written with month names in four languages."""
    r = _rng("month_names")
    de = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
    fr = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    es = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    cols = [Col("en", "en", DATE), Col("de", "de", DATE), Col("fr", "fr", DATE), Col("es", "es", DATE), Col("n", "n", INT)]
    for i in range(60):
        day = _day(r, days=365)
        texts = [day.strftime("%B %-d, %Y"), f"{day.day}. {de[day.month - 1]} {day.year}", f"{day.day} {fr[day.month - 1]} {day.year}",
                 f"{day.day} de {es[day.month - 1]} de {day.year}", str(i)]  # fmt: skip
        for col, text, value in zip(cols, texts, [day, day, day, day, i]):
            col.add(text, value)
    table = Table(cols, "months")
    return Dataset("month_names", "letters log", "March 15, 2026 / 15. März 2026 / 15 mars 2026 / 15 de marzo de 2026", [("months.csv", delimited(table))], [table])


def us_datetimes() -> Dataset:
    """12-hour clock with AM / PM, and ISO moments with milliseconds."""
    r = _rng("us_datetimes")
    cols = [Col("when_us", "when_us", TIME), Col("when_iso", "when_iso", TIME), Col("amount", "amount", DEC)]
    for _ in range(80):
        at = dt.datetime(2026, r.randint(1, 12), r.randint(13, 28), r.randint(0, 23), r.randint(0, 59))
        ms = dt.datetime(2026, 3, 1) + dt.timedelta(milliseconds=r.randint(0, 10**9))
        x = round(r.uniform(0, 99), 2)
        cols[0].add(at.strftime("%m/%d/%Y %I:%M %p"), at)
        cols[1].add(ms.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms.microsecond // 1000:03d}", ms.replace(microsecond=ms.microsecond // 1000 * 1000))
        cols[2].add(f"{x:.2f}", x)
    table = Table(cols, "clock")
    return Dataset("us_datetimes", "time sheet", "03/15/2026 02:05 PM and 2026-03-15T14:05:33.123", [("clock.csv", delimited(table))], [table])


def reserved_names() -> Dataset:
    """Column names that are SQL words, the app's own hidden names, dots and semicolons."""
    r = _rng("reserved_names")
    heads = [("__rid", None, TEXT), ("__ord", None, INT | TEXT), ("select", "select", TEXT), ("from", "from", DEC),
             ("a.b", "a.b", TEXT), ("x;y", "x;y", INT), ("Order By", "Order By", TEXT), ("1st", "1st", DATE)]  # fmt: skip
    cols = [Col(h, n, f) for h, n, f in heads]
    for i in range(40):
        x, day = round(r.uniform(0, 9), 2), _day(r)
        texts = [f"r{i}", str(i), r.choice(["u", "v"]), f"{x:.2f}", r.choice(["k", "m", "n"]), str(r.randint(1, 9)), r.choice(["asc", "desc"]), day.isoformat()]
        values = [texts[0], i, texts[2], x, texts[4], int(texts[5]), texts[6], day]
        for col, text, value in zip(cols, texts, values):
            col.add(text, value)
    table = Table(cols, "keywords")
    return Dataset("reserved_names", "odd export", "columns named __rid, __ord, select, from, a.b, x;y", [("keywords.csv", delimited(table))], [table])


def french_csv() -> Dataset:
    """French export: semicolon, narrow no-break space between thousands, decimal comma, dd/mm/yyyy."""
    r = _rng("french_csv")
    cols = [Col("Libellé", "Libellé", TEXT), Col("Montant", "Montant", DEC), Col("Quantité", "Quantité", INT), Col("Date", "Date", DATE)]
    for _ in range(90):
        x, n, day = round(r.uniform(1000, 900000), 2), r.randint(1000, 99999), _day(r, days=365)
        label = r.choice(["Été", "Hiver", "Côte", "Forêt"])
        money = f"{x:,.2f}".replace(",", "\u202f").replace(".", ",")
        for col, text, value in zip(cols, [label, money, f"{n:,}".replace(",", "\u202f"), day.strftime("%d/%m/%Y")], [label, x, n, day]):
            col.add(text, value)
    table = Table(cols, "export_fr")
    return Dataset("french_csv", "accounting (France)", "1\u202f234,56 with narrow no-break spaces, ';', dd/mm/yyyy", [("export_fr.csv", delimited(table, delimiter=";"))], [table])


def german_report() -> Dataset:
    """A German export: ';', decimal comma, "k.A." for a missing number, a "Summe" row at the bottom."""
    r = _rng("german_report")
    cols = [Col("Filiale", "Filiale", TEXT), Col("Umsatz", "Umsatz", DEC), Col("Stück", "Stück", INT)]
    total, pieces = 0.0, 0
    for i in range(60):
        shop = r.choice(["Berlin", "Hamburg", "Köln", "Leipzig"])
        x, n = round(r.uniform(100, 9999), 2), r.randint(1, 400)
        cols[0].add(shop, shop)
        if i % 8 == 3:
            cols[1].add("k.A.", None)
        else:
            cols[1].add(eu_number(x), x)
            total += x
        cols[2].add(str(n), n)
        pieces += n
    table = Table(cols, "umsatz")
    file = delimited(table, delimiter=";") + f"Summe;{eu_number(total)};{pieces}\n".encode()
    return Dataset("german_report", "branch report (Germany)", '"k.A." for missing numbers (1 in 8), a "Summe" totals row', [("umsatz.csv", file)], [table])


def long() -> Dataset:
    """2,000,000 rows x 8 columns, as one csv (about 120 MB). Values come from the row number alone,
    so `long_truth` can work every expected number out again without keeping the rows."""
    lines = ["id,grp,sub,value,qty,day,flag,ts"]
    for i in range(LONG_ROWS):
        lines.append(",".join(long_row(i)))
    content = ("\n".join(lines) + "\n").encode()
    cols = [Col(h, h, f) for h, f in zip(["id", "grp", "sub", "value", "qty", "day", "flag", "ts"], [INT | TEXT, TEXT, TEXT, DEC, INT, DATE, BOOL, TIME])]
    return Dataset("long", "transactions (long)", "2,000,000 rows x 8 columns", [("long.csv", content)], [Table(cols, "long")], slow=True)


LONG_ROWS = 2_000_000
_GROUPS = [f"G{k:02d}" for k in range(20)]


def long_row(i: int) -> list[str]:
    value = ((i * 7919) % 100_000) / 100  # 0.00 .. 999.99
    day = dt.date(2025, 1, 1) + dt.timedelta(days=(i * 31) % 365)
    moment = dt.datetime(2025, 1, 1) + dt.timedelta(seconds=(i * 104729) % 31_536_000)
    return [str(i + 1), _GROUPS[(i * 13) % 20], f"s{(i * 17) % 100:03d}", f"{value:.2f}", str((i * 3) % 50),
            day.isoformat(), "true" if (i * 11) % 3 == 0 else "false", moment.strftime("%Y-%m-%d %H:%M:%S")]  # fmt: skip


BUILDERS: dict[str, Callable[[], Dataset]] = {
    f.__name__: f
    for f in (
        retail_usd, retail_eur, currency_world, hr_intl, sensor_ts, survey, finance, euro_csv, dates_ambiguous_eu,
        headerless, excel_multi, numbers_doc, jsonl_nested, parquet_typed, wide, blank_cols, zero_rows, ids_zeros,
        booleans, mixed_types, unicode_text, utf16_tsv, excel_two_blocks, csv_preamble, month_names, us_datetimes,
        reserved_names, french_csv, german_report,
    )
}  # fmt: skip
NAMES = tuple(BUILDERS)
SLOW = "long"


def build(name: str) -> Dataset:
    return long() if name == SLOW else BUILDERS[name]()
