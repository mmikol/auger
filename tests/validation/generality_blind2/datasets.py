"""The second blind battery's datasets, made in code from a fixed seed (agent blind2, 2026-11-19).

Written before the first batteries were read: every dataset is a shape, script, code page, calendar or layout picked
to be unlike what an earlier tester is likely to have tried. Each dataset holds its files as bytes and, per column,
what a person reading the file would say: the families it may be read as (the first is the one a person expects), the
value of every data row under that family, and the cells as written (what the column must hold if it stays text).

Nothing here comes from the app: every expected value is worked out in this file with plain Python (calendars,
digit scripts, unit factors, time zones), from the same seeded rows the file is written from.
"""

from __future__ import annotations

import csv
import io
import random
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

# ---------------------------------------------------------------- the shape of a dataset


@dataclass
class Col:
    name: str | tuple[str, ...]  # the column's name, or words its name must hold (a header over two rows)
    family: tuple[str, ...]  # families a person accepts, the expected one first
    values: list  # each data row's value under that family (None: blank)
    written: list | None = None  # the cells as written: what the column holds if it stays text (None: the values)
    percent: bool = False  # the values may also come back divided by 100 ("12,5 %" as 0.125)


@dataclass
class Dataset:
    name: str
    about: str  # domain, language, script, code page, shape
    files: list[tuple[str, bytes]]
    cols: list[Col] = field(default_factory=list)
    table: str | None = None  # the name of the table under test (default: the first one added)
    tables: int | None = None  # tables the import must add
    refused: tuple[str, ...] = ()  # files the import must refuse with a message naming each
    units: list[dict] = field(default_factory=list)  # Standardize units: {"col", "to", "map"?, "want": [...]}
    stages: tuple[str, ...] | None = None  # the stages that apply (None: every stage)
    seconds: float | None = None  # the import must take no longer (a person waiting for a small file)

    @property
    def rows(self) -> int:
        return len(self.cols[0].values) if self.cols else 0


ALL: list[Callable[[], Dataset]] = []


def dataset(make: Callable[[], Dataset]) -> Callable[[], Dataset]:
    ALL.append(make)
    return make


# ---------------------------------------------------------------- writing numbers and digits as people do


def script_digits(text: str, zero: str) -> str:
    """ASCII digits as the digits of a script whose zero is `zero` (۰ Persian, ๐ Thai, ০ Bengali ...)."""
    base = ord(zero)
    return "".join(chr(base + int(ch)) if ch.isdigit() and ch.isascii() else ch for ch in text)


def grouped(value: float, places: int, point: str = ".", group: str = ",", lakh: bool = False) -> str:
    """A number with group marks every three digits (or Indian: three, then two), `places` decimals."""
    sign = "-" if value < 0 else ""
    whole, _, frac = f"{abs(value):.{places}f}".partition(".")
    if lakh and len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        pairs = []
        while len(head) > 2:
            pairs.insert(0, head[-2:])
            head = head[:-2]
        parts = ([head] if head else []) + pairs + [tail]
    else:
        parts = []
        while len(whole) > 3:
            parts.insert(0, whole[-3:])
            whole = whole[:-3]
        parts.insert(0, whole)
    text = group.join(parts)
    return sign + text + (point + frac if places else "")


def csv_bytes(header: list[str], rows: list[list[str]], delimiter: str = ",", encoding: str = "utf-8", newline: str = "\n") -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter, lineterminator=newline)
    writer.writerow(header)
    writer.writerows(rows)
    text = out.getvalue()
    return text.encode(encoding)


def cp1258(text: str) -> bytes:
    """Windows-1258 as Vietnamese Windows writes it: letters it has whole, tone marks as combining marks."""
    out = b""
    for ch in unicodedata.normalize("NFC", text):
        try:
            out += ch.encode("cp1258")
            continue
        except UnicodeEncodeError:
            pass
        parts = unicodedata.normalize("NFD", ch)
        tones = "".join(mark for mark in parts if mark in "̣̀́̃̉")  # the five tone marks of the code page
        rest = unicodedata.normalize("NFC", "".join(mark for mark in parts if mark not in tones))  # â ă ê ô ơ ư stay whole
        out += (rest + tones).encode("cp1258")
    return out


def workbook(sheets: list[tuple[str, Callable]]) -> bytes:
    """An .xlsx file: each sheet filled by its function(book, sheet)."""
    import xlsxwriter

    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    for name, fill in sheets:
        fill(book, book.add_worksheet(name))
    book.close()
    return out.getvalue()


def days(rnd: random.Random, first: date, last: date) -> date:
    return first + timedelta(days=rnd.randint(0, (last - first).days))


def with_late_days(rnd: random.Random, n: int, first: date, last: date) -> list[date]:
    """n days, at least a third of them after the 12th of the month (so day and month cannot swap)."""
    found = [days(rnd, first, last) for _ in range(n)]
    for i in range(0, n, 3):
        while found[i].day <= 12:
            found[i] = days(rnd, first, last)
    return found


# ---------------------------------------------------------------- calendars and scripts


@dataset
def fa_jalali() -> Dataset:
    """Retail sales from Iran: Persian digits, the Solar Hijri calendar (1404 = 21 March 2025 to 20 March 2026),
    the Arabic thousands and decimal signs ٬ ٫, yes / no in Persian."""
    rnd = random.Random(101)
    lengths = [31] * 6 + [30] * 5 + [29]  # 1404 is a common year: Esfand has 29 days
    nowruz = date(2025, 3, 21)
    cities = ["تهران", "اصفهان", "شیراز", "تبریز", "مشهد"]
    rows, city, day, amount, count, sent = [], [], [], [], [], []
    for _ in range(40):
        month = rnd.randint(1, 12)
        d = rnd.randint(1, lengths[month - 1])
        city.append(rnd.choice(cities))
        day.append(nowruz + timedelta(days=sum(lengths[: month - 1]) + d - 1))
        amount.append(round(rnd.uniform(1000, 250000), 1))
        count.append(rnd.randint(1, 40))
        sent.append(rnd.random() < 0.6)
        rows.append([
            city[-1], script_digits(f"1404/{month:02d}/{d:02d}", "۰"),
            script_digits(grouped(amount[-1], 1, "٫", "٬"), "۰"), script_digits(str(count[-1]), "۰"), "بله" if sent[-1] else "خیر",
        ])  # fmt: skip
    header = ["شهر", "تاریخ", "مبلغ", "تعداد", "تحویل"]
    return Dataset("fa_jalali", "retail, Persian, Solar Hijri dates, Persian digits, UTF-8", [("فروش.csv", csv_bytes(header, rows))], [
        Col("شهر", ("text",), city),
        Col("تاریخ", ("date",), day, [row[1] for row in rows]),
        Col("مبلغ", ("decimal",), amount, [row[2] for row in rows]),
        Col("تعداد", ("int", "decimal"), count, [row[3] for row in rows]),
        Col("تحویل", ("bool",), sent, [row[4] for row in rows]),
    ])  # fmt: skip


@dataset
def th_buddhist() -> Dataset:
    """Shop stock from Thailand in TIS-620 (cp874): Thai digits, Buddhist-era years (2569 = 2026), Thai month
    abbreviations with points inside."""
    rnd = random.Random(102)
    months = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    goods = ["ข้าวสาร", "น้ำปลา", "ไข่ไก่", "น้ำตาล"]
    rows, item, day, qty, price = [], [], [], [], []
    for when in with_late_days(rnd, 36, date(2025, 10, 1), date(2026, 6, 30)):
        item.append(rnd.choice(goods))
        day.append(when)
        qty.append(rnd.randint(1, 900))
        price.append(round(rnd.uniform(5, 4000), 2))
        rows.append([
            item[-1], script_digits(f"{when.day} ", "๐") + months[when.month - 1] + script_digits(f" {when.year + 543}", "๐"),
            script_digits(str(qty[-1]), "๐"), script_digits(grouped(price[-1], 2), "๐"),
        ])  # fmt: skip
    header = ["สินค้า", "วันที่", "จำนวน", "ราคา"]
    return Dataset("th_buddhist", "shop stock, Thai, Buddhist era, Thai digits, cp874", [("stock_th.csv", csv_bytes(header, rows, encoding="cp874"))], [
        Col("สินค้า", ("text",), item),
        Col("วันที่", ("date",), day, [row[1] for row in rows]),
        Col("จำนวน", ("int", "decimal"), qty, [row[2] for row in rows]),
        Col("ราคา", ("decimal",), price, [row[3] for row in rows]),
    ])  # fmt: skip


@dataset
def he_cp1255() -> Dataset:
    """Expense claims from Israel in Windows-1255: Hebrew right-to-left labels, a right-to-left mark before some
    amounts, the shekel sign before or after, negatives."""
    rnd = random.Random(103)
    people = ["דוד כהן", "שרה לוי", "משה פרץ", "רחל מזרחי"]
    depts = ["כספים", "שיווק", "פיתוח"]
    rows, who, dept, amount, day, hours = [], [], [], [], [], []
    for n, when in enumerate(with_late_days(rnd, 30, date(2026, 1, 1), date(2026, 6, 30))):
        who.append(rnd.choice(people))
        dept.append(rnd.choice(depts))
        amount.append(round(rnd.uniform(-400, 6000), 2))
        day.append(when)
        hours.append(rnd.choice([7.5, 8.0, 8.5, 6.25, 9.0]))
        money = grouped(amount[-1], 2)
        cell = f"\u200f{money} ₪" if n % 2 else f"₪ {money}"
        rows.append([who[-1], dept[-1], cell, when.strftime("%d/%m/%Y"), f"{hours[-1]}"])
    header = ["עובד", "מחלקה", "סכום", "תאריך", "שעות"]
    return Dataset("he_cp1255", "expenses, Hebrew, right-to-left marks, shekel, Windows-1255", [("הוצאות.csv", csv_bytes(header, rows, encoding="cp1255"))], [
        Col("עובד", ("text",), who),
        Col("מחלקה", ("text",), dept),
        Col("סכום", ("decimal",), amount, [row[2] for row in rows]),
        Col("תאריך", ("date",), day, [row[3] for row in rows]),
        Col("שעות", ("decimal",), hours, [row[4] for row in rows]),
    ])  # fmt: skip


@dataset
def vi_cp1258() -> Dataset:
    """Orders from Vietnam in Windows-1258 (tone marks stored as combining marks): dong amounts with points as
    group marks, some of one group only ("850.000"), yes / no in Vietnamese."""
    rnd = random.Random(104)
    people = ["Nguyễn Văn An", "Trần Thị Bích", "Lê Hoàng Phúc", "Phạm Minh Đức"]
    towns = ["Hà Nội", "Hồ Chí Minh", "Đà Nẵng", "Huế"]
    rows, who, town, day, qty, price, sent = [], [], [], [], [], [], []
    for when in with_late_days(rnd, 30, date(2026, 1, 1), date(2026, 5, 31)):
        who.append(rnd.choice(people))
        town.append(rnd.choice(towns))
        day.append(when)
        qty.append(rnd.randint(1, 50))
        price.append(rnd.choice([850_000, 1_250_000, 99_000, 2_400_000, 15_500_000, 450_000]))
        sent.append(rnd.random() < 0.5)
        rows.append([who[-1], town[-1], when.strftime("%d/%m/%Y"), str(qty[-1]), grouped(price[-1], 0, ",", ".") + " ₫", "Có" if sent[-1] else "Không"])
    header = ["Khách hàng", "Thành phố", "Ngày đặt", "Số lượng", "Đơn giá", "Đã giao"]
    text = csv_bytes(header, rows).decode()
    return Dataset("vi_cp1258", "orders, Vietnamese, combining tone marks, Windows-1258", [("don_hang.csv", cp1258(text))], [
        Col("Khách hàng", ("text",), who),
        Col("Thành phố", ("text",), town),
        Col("Ngày đặt", ("date",), day, [row[2] for row in rows]),
        Col("Số lượng", ("int", "decimal"), qty, [row[3] for row in rows]),
        Col("Đơn giá", ("int", "decimal"), price, [row[4] for row in rows]),
        Col("Đã giao", ("bool",), sent, [row[5] for row in rows]),
    ])  # fmt: skip


@dataset
def uk_koi8u() -> Dataset:
    """A warehouse in Ukraine in KOI8-U (the letters і ї є ґ that KOI8-R lacks): genitive month names, no-break
    spaces as group marks, the hryvnia written "грн"."""
    rnd = random.Random(105)
    months = ["січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня", "листопада", "грудня"]
    goods = ["Гречка", "Олія соняшникова", "Їжак іграшка", "Ґудзики", "Євро-піддон"]
    stores = ["Київ", "Львів", "Одеса"]
    rows, item, day, qty, price, store = [], [], [], [], [], []
    for when in with_late_days(rnd, 30, date(2025, 9, 1), date(2026, 8, 31)):
        item.append(rnd.choice(goods))
        day.append(when)
        qty.append(rnd.randint(1, 25_000))
        price.append(round(rnd.uniform(3, 90_000), 2))
        store.append(rnd.choice(stores))
        rows.append([item[-1], f"{when.day} {months[when.month - 1]} {when.year}", grouped(qty[-1], 0, ",", "\u00a0"),
                     grouped(price[-1], 2, ",", "\u00a0") + " грн", store[-1]])  # fmt: skip
    header = ["Товар", "Дата", "Кількість", "Ціна", "Склад"]
    return Dataset("uk_koi8u", "warehouse, Ukrainian, genitive months, KOI8-U", [("склад.csv", csv_bytes(header, rows, ";", "koi8_u"))], [
        Col("Товар", ("text",), item),
        Col("Дата", ("date",), day, [row[1] for row in rows]),
        Col("Кількість", ("int", "decimal"), qty, [row[2] for row in rows]),
        Col("Ціна", ("decimal",), price, [row[3] for row in rows]),
        Col("Склад", ("text",), store),
    ])  # fmt: skip


@dataset
def el_iso88597() -> Dataset:
    """Pharmacy sales from Greece in ISO-8859-7: Greek genitive month names (Μαΐου with a diaeresis and an accent),
    euro amounts with a decimal comma, ναι / όχι."""
    rnd = random.Random(106)
    months = ["Ιανουαρίου", "Φεβρουαρίου", "Μαρτίου", "Απριλίου", "Μαΐου", "Ιουνίου", "Ιουλίου", "Αυγούστου", "Σεπτεμβρίου",
              "Οκτωβρίου", "Νοεμβρίου", "Δεκεμβρίου"]  # fmt: skip
    drugs = ["Ασπιρίνη", "Παρακεταμόλη", "Ιβουπροφαίνη", "Αμοξικιλλίνη"]
    rows, drug, day, price, script, qty = [], [], [], [], [], []
    for when in with_late_days(rnd, 32, date(2026, 1, 1), date(2026, 12, 31)):
        drug.append(rnd.choice(drugs))
        day.append(when)
        price.append(round(rnd.uniform(1, 80), 2))
        script.append(rnd.random() < 0.4)
        qty.append(rnd.randint(1, 6))
        rows.append([drug[-1], f"{when.day} {months[when.month - 1]} {when.year}", grouped(price[-1], 2, ",", ".") + " €",
                     "ναι" if script[-1] else "όχι", str(qty[-1])])  # fmt: skip
    header = ["Φάρμακο", "Ημερομηνία", "Τιμή", "Συνταγή", "Ποσότητα"]
    return Dataset("el_iso88597", "pharmacy, Greek, genitive months, ISO-8859-7", [("pharmakeio.csv", csv_bytes(header, rows, ";", "iso8859_7"))], [
        Col("Φάρμακο", ("text",), drug),
        Col("Ημερομηνία", ("date",), day, [row[1] for row in rows]),
        Col("Τιμή", ("decimal",), price, [row[2] for row in rows]),
        Col("Συνταγή", ("bool",), script, [row[3] for row in rows]),
        Col("Ποσότητα", ("int", "decimal"), qty, [row[4] for row in rows]),
    ])  # fmt: skip


@dataset
def ja_sjis_era() -> Dataset:
    """Orders from Japan in Shift_JIS (cp932): dates in the Reiwa era (令和8年 = 2026), half of them in full-width
    digits; yen written 円 after or ￥ before; full-width quantities."""
    rnd = random.Random(107)
    stores = ["東京本店", "大阪支店", "名古屋支店", "福岡支店"]
    staff = ["佐藤", "鈴木", "高橋"]
    rows, store, day, amount, qty, who = [], [], [], [], [], []
    for n, when in enumerate(with_late_days(rnd, 32, date(2025, 6, 1), date(2026, 9, 30))):
        store.append(rnd.choice(stores))
        day.append(when)
        amount.append(rnd.randint(300, 2_000_000))
        qty.append(rnd.randint(1, 120))
        who.append(rnd.choice(staff))
        era = f"令和{when.year - 2018}年{when.month}月{when.day}日"
        rows.append([store[-1], era if n % 2 else script_digits(era, "０"),
                     f"{grouped(amount[-1], 0)}円" if n % 3 else f"￥{grouped(amount[-1], 0)}", script_digits(str(qty[-1]), "０"), who[-1]])  # fmt: skip
    header = ["店舗", "受注日", "金額", "数量", "担当"]
    return Dataset("ja_sjis_era", "orders, Japanese, Reiwa era years, full-width digits, Shift_JIS", [("受注.csv", csv_bytes(header, rows, encoding="cp932"))], [
        Col("店舗", ("text",), store),
        Col("受注日", ("date",), day, [row[1] for row in rows]),
        Col("金額", ("int", "decimal"), amount, [row[2] for row in rows]),
        Col("数量", ("int", "decimal"), qty, [row[3] for row in rows]),
        Col("担当", ("text",), who),
    ])  # fmt: skip


@dataset
def zh_big5_roc() -> Dataset:
    """Invoices from Taiwan in Big5: dates in Minguo years (民國115年 = 2026) written 115/03/15 and 民國115年4月30日,
    NT$ amounts, 是 / 否."""
    rnd = random.Random(108)
    customers = ["台北商行", "高雄貿易", "台中電子", "新竹科技"]
    rows, who, issued, due, amount, paid = [], [], [], [], [], []
    for when in with_late_days(rnd, 30, date(2025, 11, 1), date(2026, 8, 31)):
        later = when + timedelta(days=rnd.choice([30, 45, 60]))
        who.append(rnd.choice(customers))
        issued.append(when)
        due.append(later)
        amount.append(rnd.randint(500, 900_000))
        paid.append(rnd.random() < 0.5)
        rows.append([who[-1], f"{when.year - 1911}/{when.month:02d}/{when.day:02d}", f"民國{later.year - 1911}年{later.month}月{later.day}日",
                     f"NT${grouped(amount[-1], 0)}", "是" if paid[-1] else "否"])  # fmt: skip
    header = ["客戶", "發票日期", "到期日", "金額", "已付款"]
    return Dataset("zh_big5_roc", "invoices, Traditional Chinese, Minguo years, Big5", [("發票.csv", csv_bytes(header, rows, encoding="big5"))], [
        Col("客戶", ("text",), who),
        Col("發票日期", ("date",), issued, [row[1] for row in rows]),
        Col("到期日", ("date",), due, [row[2] for row in rows]),
        Col("金額", ("int", "decimal"), amount, [row[3] for row in rows]),
        Col("已付款", ("bool",), paid, [row[4] for row in rows]),
    ])  # fmt: skip


@dataset
def bn_lakh() -> Dataset:
    """Microfinance branches in Bangladesh: Bengali digits, Indian lakh groups (১২,৩৪,৫৬৭.৫০), the taka sign ৳,
    day-first dates in Bengali digits."""
    rnd = random.Random(109)
    branches = ["ঢাকা", "চট্টগ্রাম", "খুলনা", "রাজশাহী"]
    rows, branch, loan, members, day = [], [], [], [], []
    for when in with_late_days(rnd, 30, date(2025, 7, 1), date(2026, 6, 30)):
        branch.append(rnd.choice(branches))
        loan.append(round(rnd.uniform(10_000, 90_000_000), 2))
        members.append(rnd.randint(5, 250_000))
        day.append(when)
        rows.append([branch[-1], "৳" + script_digits(grouped(loan[-1], 2, lakh=True), "০"), script_digits(grouped(members[-1], 0, lakh=True), "০"),
                     script_digits(when.strftime("%d/%m/%Y"), "০")])  # fmt: skip
    header = ["শাখা", "ঋণ", "সদস্য", "তারিখ"]
    return Dataset("bn_lakh", "microfinance, Bengali digits, lakh groups, taka", [("shakha.csv", csv_bytes(header, rows))], [
        Col("শাখা", ("text",), branch),
        Col("ঋণ", ("decimal",), loan, [row[1] for row in rows]),
        Col("সদস্য", ("int", "decimal"), members, [row[2] for row in rows]),
        Col("তারিখ", ("date",), day, [row[3] for row in rows]),
    ])  # fmt: skip


@dataset
def mekong_markets() -> Dataset:
    """Market prices from Cambodia with a Myanmar column: Khmer digits with the riel sign ៛ after them, Myanmar digits,
    ISO dates in Khmer digits."""
    rnd = random.Random(110)
    markets = ["ផ្សារធំថ្មី", "ផ្សារអូរឫស្សី", "ផ្សារទួលទំពូង"]
    rows, market, price, qty, day = [], [], [], [], []
    for _ in range(30):
        market.append(rnd.choice(markets))
        price.append(rnd.randint(1, 400) * 100)
        qty.append(rnd.randint(1, 999))
        day.append(days(rnd, date(2026, 1, 1), date(2026, 4, 30)))
        rows.append([market[-1], script_digits(grouped(price[-1], 0), "០") + "៛", script_digits(str(qty[-1]), "၀"), script_digits(day[-1].isoformat(), "០")])
    header = ["ផ្សារ", "តម្លៃ", "ပမာဏ", "ថ្ងៃ"]
    return Dataset("mekong_markets", "market prices, Khmer and Myanmar digits, riel", [("psar.csv", csv_bytes(header, rows))], [
        Col("ផ្សារ", ("text",), market),
        Col("តម្លៃ", ("int", "decimal"), price, [row[1] for row in rows]),
        Col("ပမာဏ", ("int", "decimal"), qty, [row[2] for row in rows]),
        Col("ថ្ងៃ", ("date",), day, [row[3] for row in rows]),
    ])  # fmt: skip


@dataset
def tr_utf16() -> Dataset:
    """Sales from Turkey as Excel's "Unicode text": UTF-16 with a byte-order mark, tabs, CRLF; İ and ı, the lira sign
    ₺, Evet / Hayır."""
    rnd = random.Random(111)
    towns = ["İstanbul", "İzmir", "Ankara", "Diyarbakır", "Iğdır"]
    goods = ["Çay", "Şeker", "Fındık"]
    rows, town, item, amount, day, paid, qty = [], [], [], [], [], [], []
    for when in with_late_days(rnd, 30, date(2026, 1, 1), date(2026, 6, 30)):
        town.append(rnd.choice(towns))
        item.append(rnd.choice(goods))
        amount.append(round(rnd.uniform(10, 50_000), 2))
        day.append(when)
        paid.append(rnd.random() < 0.5)
        qty.append(rnd.randint(1, 300))
        rows.append([town[-1], item[-1], grouped(amount[-1], 2, ",", ".") + " ₺", when.strftime("%d.%m.%Y"), "Evet" if paid[-1] else "Hayır", str(qty[-1])])
    header = ["Şehir", "Ürün", "Tutar", "Tarih", "Ödendi", "Adet"]
    return Dataset("tr_utf16", "sales, Turkish, UTF-16 tab text, lira", [("satislar.txt", csv_bytes(header, rows, "\t", "utf-16", "\r\n"))], [
        Col("Şehir", ("text",), town),
        Col("Ürün", ("text",), item),
        Col("Tutar", ("decimal",), amount, [row[2] for row in rows]),
        Col("Tarih", ("date",), day, [row[3] for row in rows]),
        Col("Ödendi", ("bool",), paid, [row[4] for row in rows]),
        Col("Adet", ("int", "decimal"), qty, [row[5] for row in rows]),
    ])  # fmt: skip


# ---------------------------------------------------------------- numbers, dates and words written other ways


@dataset
def hu_meters() -> Dataset:
    """Electricity meters in Hungary: "2026. 03. 15. 14:05" readings, "2026. március 15." invoice dates, no-break
    spaces in numbers, the minus sign U+2212 on corrections, igen / nem."""
    rnd = random.Random(112)
    months = ["január", "február", "március", "április", "május", "június", "július", "augusztus", "szeptember", "október", "november", "december"]
    sites = ["Győr", "Pécs", "Szeged", "Debrecen"]
    rows, site, read, used, billed, paid = [], [], [], [], [], []
    for n in range(32):
        when = datetime(2026, 1, 1, 6) + timedelta(hours=rnd.randint(0, 24 * 300), minutes=rnd.randint(0, 59))
        site.append(rnd.choice(sites))
        read.append(when)
        used.append(round(rnd.uniform(-60, 4000) if n % 7 == 0 else rnd.uniform(5, 4000), 1))
        billed.append(when.date() + timedelta(days=rnd.randint(1, 20)))
        paid.append(rnd.random() < 0.7)
        rows.append([site[-1], when.strftime("%Y. %m. %d. %H:%M"), grouped(used[-1], 1, ",", "\u00a0").replace("-", "−"),
                     f"{billed[-1].year}. {months[billed[-1].month - 1]} {billed[-1].day}.", "igen" if paid[-1] else "nem"])  # fmt: skip
    header = ["Mérőhely", "Leolvasás", "Fogyasztás (kWh)", "Számla kelte", "Fizetve"]
    return Dataset("hu_meters", "energy, Hungarian dates and times, U+2212 minus", [("meroallas.csv", csv_bytes(header, rows, ";"))], [
        Col("Mérőhely", ("text",), site),
        Col("Leolvasás", ("datetime",), read, [row[1] for row in rows]),
        Col("Fogyasztás (kWh)", ("decimal",), used, [row[2] for row in rows]),
        Col("Számla kelte", ("date",), billed, [row[3] for row in rows]),
        Col("Fizetve", ("bool",), paid, [row[4] for row in rows]),
    ])  # fmt: skip


@dataset
def ch_payroll_xlsx() -> Dataset:
    """Payroll from Switzerland in a workbook: salaries typed as TEXT cells with apostrophes ("7'850.50", "12’300.00")
    and the Swiss dash for no cents ("CHF 7'850.–"); dates and hours as real cells."""
    rnd = random.Random(113)
    people = ["Müller", "Rüegg", "Favre", "Bianchi", "Keller", "Rossi"]
    cantons = ["ZH", "BE", "VD", "TI"]
    rows = []
    for n in range(24):
        cents = 0 if n % 3 == 0 else rnd.randint(1, 99)
        pay = rnd.randint(3_500, 18_000) + cents / 100
        if n % 3 == 0:
            written = f"CHF {grouped(pay, 0, '.', chr(39))}.–"
        elif n % 3 == 1:
            written = grouped(pay, 2, ".", "'")
        else:
            written = grouped(pay, 2, ".", "’")
        rows.append((rnd.choice(people), rnd.choice(cantons), round(pay, 2), written, days(rnd, date(2015, 1, 1), date(2026, 3, 1)), rnd.choice([42.0, 33.6, 21.0, 40.5])))

    def fill(book, sheet):
        dated = book.add_format({"num_format": "dd.mm.yyyy"})
        for c, name in enumerate(["Mitarbeiter", "Kanton", "Lohn", "Eintritt", "Stunden"]):
            sheet.write_string(0, c, name)
        for r, (who, canton, _pay, written, start, hours) in enumerate(rows, 1):
            sheet.write_string(r, 0, who)
            sheet.write_string(r, 1, canton)
            sheet.write_string(r, 2, written)
            sheet.write_datetime(r, 3, datetime.combine(start, datetime.min.time()), dated)
            sheet.write_number(r, 4, hours)

    return Dataset("ch_payroll_xlsx", "payroll, Swiss apostrophes and .– in text cells of a workbook", [("lohnliste.xlsx", workbook([("Löhne", fill)]))], [
        Col("Mitarbeiter", ("text",), [row[0] for row in rows]),
        Col("Kanton", ("text",), [row[1] for row in rows]),
        Col("Lohn", ("decimal",), [row[2] for row in rows], [row[3] for row in rows]),
        Col("Eintritt", ("date", "datetime"), [row[4] for row in rows]),
        Col("Stunden", ("decimal",), [row[5] for row in rows]),
    ])  # fmt: skip


@dataset
def pt_call_durations() -> Dataset:
    """A call centre in Brazil: durations written h:mm:ss (some over 24 hours), ISO 8601 (PT1H2M3S) and in words
    ("90 min", "1 h 15 min"). No date and no time of day: they must not be read as one."""
    rnd = random.Random(114)
    agents = ["Ana Souza", "Bruno Lima", "Carla Dias"]
    rows = []
    for n in range(30):
        total = rnd.randint(30, 30 * 3600) if n % 9 else rnd.randint(24 * 3600, 40 * 3600)
        hours, rest = divmod(total, 3600)
        wait = rnd.randint(5, 2 * 3600)
        wh, wr = divmod(wait, 3600)
        iso = "PT" + (f"{wh}H" if wh else "") + (f"{wr // 60}M" if wr // 60 else "") + (f"{wr % 60}S" if wr % 60 else "")
        pause = rnd.choice([15, 45, 75, 90, 135])
        words = f"{pause} min" if pause < 60 or n % 2 else f"{pause // 60} h {pause % 60} min"
        rows.append([rnd.choice(agents), f"{hours}:{rest // 60:02d}:{rest % 60:02d}", iso, words, str(rnd.randint(1, 80))])
    header = ["Atendente", "Duração", "Espera", "Pausa", "Chamadas"]
    text_cols = [Col(name, ("text", "other"), [row[i] for row in rows]) for i, name in enumerate(header[:4])]
    return Dataset("pt_call_durations", "call centre, durations in three spellings", [("chamadas.csv", csv_bytes(header, rows))], [
        *text_cols, Col("Chamadas", ("int", "decimal"), [int(row[4]) for row in rows], [row[4] for row in rows]),
    ])  # fmt: skip


@dataset
def fr_survey_percent() -> Dataset:
    """Survey response rates from France: "12,5 %" with a no-break space (or a narrow one) before the sign, signed
    changes "−3,25 %" and "+1,5 %", counts with narrow no-break spaces as group marks."""
    rnd = random.Random(115)
    regions = ["Île-de-France", "Bretagne", "Occitanie", "Grand Est", "Hauts-de-France"]
    rows, region, rate, change, people = [], [], [], [], []
    for n in range(30):
        region.append(regions[n % len(regions)])
        rate.append(round(rnd.uniform(0, 100), 1))
        change.append(round(rnd.uniform(-9, 9), 2))
        people.append(rnd.randint(10, 250_000))
        space = "\u00a0" if n % 2 else "\u202f"
        sign = "+" if change[-1] > 0 else ""
        rows.append([region[-1], f"{grouped(rate[-1], 1, ',', '')}{space}%", f"{sign}{grouped(change[-1], 2, ',', '')}{space}%".replace("-", "−"),
                     grouped(people[-1], 0, ",", "\u202f")])  # fmt: skip
    header = ["Région", "Taux de réponse", "Évolution", "Répondants"]
    return Dataset("fr_survey_percent", "survey, French percents with no-break spaces", [("enquete.csv", csv_bytes(header, rows, ";"))], [
        Col("Région", ("text",), region),
        Col("Taux de réponse", ("decimal",), rate, [row[1] for row in rows], percent=True),
        Col("Évolution", ("decimal",), change, [row[2] for row in rows], percent=True),
        Col("Répondants", ("int", "decimal"), people, [row[3] for row in rows]),
    ])  # fmt: skip


@dataset
def de_lab_scientific() -> Dataset:
    """Lab concentrations from Germany: scientific notation with a decimal comma ("1,5E-03") in one column and with a
    point in another ("-2.5e-7"); dilutions written 1:10 that are neither times nor numbers."""
    rnd = random.Random(116)
    rows, sample, conc, signal, dilution = [], [], [], [], []
    for n in range(30):
        sample.append(f"P-{n + 1:03d}")
        mantissa, power = round(rnd.uniform(1, 9.99), 2), rnd.randint(-9, 23)
        conc.append(float(f"{mantissa}e{power}"))
        smant, spow = round(rnd.uniform(-9.9, 9.9), 1), rnd.randint(-8, 6)
        signal.append(float(f"{smant}e{spow}"))
        dilution.append(rnd.choice(["1:10", "1:100", "1:1000", "1:5"]))
        sign = "+" if power >= 0 else "-"
        rows.append([sample[-1], f"{mantissa:.2f}".replace(".", ",") + f"E{sign}{abs(power):02d}", f"{smant}e{spow}" if n % 2 else f"{smant}E{spow:+d}", dilution[-1]])
    header = ["Probe", "Konzentration", "Signal", "Verdünnung"]
    return Dataset("de_lab_scientific", "lab, scientific notation with comma and point", [("labor.csv", csv_bytes(header, rows, ";"))], [
        Col("Probe", ("text",), sample),
        Col("Konzentration", ("decimal",), conc, [row[1] for row in rows]),
        Col("Signal", ("decimal",), signal, [row[2] for row in rows]),
        Col("Verdünnung", ("text",), dilution),
    ])  # fmt: skip


@dataset
def nl_ledger_negatives() -> Dataset:
    """A ledger from the Netherlands: negatives in accounting brackets "(1,234.50)", SAP's trailing minus "1.234,50-"
    in another column, and the minus sign U+2212 on whole corrections."""
    rnd = random.Random(117)
    accounts = ["Debiteuren", "Crediteuren", "Kas", "Bank"]
    rows, account, amount, balance, fix, day = [], [], [], [], [], []
    for _ in range(30):
        account.append(rnd.choice(accounts))
        amount.append(round(rnd.uniform(-9000, 9000), 2))
        balance.append(round(rnd.uniform(-90000, 90000), 2))
        fix.append(rnd.randint(-50, 50))
        day.append(days(rnd, date(2026, 1, 1), date(2026, 12, 31)))
        bracket = f"({grouped(-amount[-1], 2)})" if amount[-1] < 0 else grouped(amount[-1], 2)
        trailing = grouped(abs(balance[-1]), 2, ",", ".") + ("-" if balance[-1] < 0 else "")
        rows.append([account[-1], bracket, trailing, f"{fix[-1]:+d}".replace("-", "−"), day[-1].isoformat()])
    header = ["Rekening", "Bedrag", "Saldo", "Correctie", "Datum"]
    return Dataset("nl_ledger_negatives", "ledger, brackets, trailing minus, U+2212", [("grootboek.csv", csv_bytes(header, rows))], [
        Col("Rekening", ("text",), account),
        Col("Bedrag", ("decimal",), amount, [row[1] for row in rows]),
        Col("Saldo", ("decimal",), balance, [row[2] for row in rows]),
        Col("Correctie", ("int", "decimal"), fix, [row[3] for row in rows]),
        Col("Datum", ("date",), day, [row[4] for row in rows]),
    ])  # fmt: skip


@dataset
def pl_check_marks() -> Dataset:
    """A vehicle inspection list from Poland: passed / failed written ✓ / ✗ and ✔ / ✘, scores with a decimal comma."""
    rnd = random.Random(118)
    parts = ["Hamulce", "Światła", "Opony", "Klakson", "Wycieraczki"]
    rows, part, ok, seen, score, day = [], [], [], [], [], []
    for when in with_late_days(rnd, 30, date(2026, 1, 1), date(2026, 6, 30)):
        part.append(rnd.choice(parts))
        ok.append(rnd.random() < 0.7)
        seen.append(rnd.random() < 0.5)
        score.append(round(rnd.uniform(0, 5), 1))
        day.append(when)
        rows.append([part[-1], "✓" if ok[-1] else "✗", "✔" if seen[-1] else "✘", f"{score[-1]}".replace(".", ","), when.strftime("%d.%m.%Y")])
    header = ["Element", "OK", "Sprawdzone", "Wynik", "Data"]
    return Dataset("pl_check_marks", "inspection, check marks as yes / no", [("przeglad.csv", csv_bytes(header, rows, ";"))], [
        Col("Element", ("text",), part),
        Col("OK", ("bool",), ok, [row[1] for row in rows]),
        Col("Sprawdzone", ("bool",), seen, [row[2] for row in rows]),
        Col("Wynik", ("decimal",), score, [row[3] for row in rows]),
        Col("Data", ("date",), day, [row[4] for row in rows]),
    ])  # fmt: skip


@dataset
def cs_roman_months() -> Dataset:
    """Shipping dates from Czechia and Poland with Roman-numeral months: "15.III.2026" and "2. XI. 2025"."""
    rnd = random.Random(119)
    roman = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]
    towns = ["Kraków", "Łódź", "Gdańsk", "Brno", "Ostrava"]
    rows, sent, due, town, weight = [], [], [], [], []
    for _ in range(30):
        a, b = days(rnd, date(2025, 1, 1), date(2026, 12, 31)), days(rnd, date(2025, 1, 1), date(2026, 12, 31))
        sent.append(a)
        due.append(b)
        town.append(rnd.choice(towns))
        weight.append(round(rnd.uniform(0.1, 99), 1))
        rows.append([f"{a.day}.{roman[a.month - 1]}.{a.year}", f"{b.day}. {roman[b.month - 1]}. {b.year}", town[-1], f"{weight[-1]}".replace(".", ",")])
    header = ["Data wysyłki", "Termín", "Miasto", "Waga"]
    return Dataset("cs_roman_months", "shipping, Roman-numeral months", [("zasilki.csv", csv_bytes(header, rows, ";"))], [
        Col("Data wysyłki", ("date",), sent, [row[0] for row in rows]),
        Col("Termín", ("date",), due, [row[1] for row in rows]),
        Col("Miasto", ("text",), town),
        Col("Waga", ("decimal",), weight, [row[3] for row in rows]),
    ])  # fmt: skip


@dataset
def ko_shift_ampm() -> Dataset:
    """Shift times from Korea: "2026-03-15 오전 8:05" and "오후 5:30" (morning / afternoon written before the time)."""
    rnd = random.Random(120)
    staff = ["김민준", "이서연", "박지호", "최유나"]
    teams = ["생산", "물류", "품질"]
    rows, who, team, came, went = [], [], [], [], []
    for _ in range(30):
        day = days(rnd, date(2026, 3, 1), date(2026, 4, 30))
        start = datetime.combine(day, datetime.min.time()) + timedelta(hours=rnd.randint(6, 10), minutes=rnd.randint(0, 59))
        end = start + timedelta(hours=rnd.randint(7, 11), minutes=rnd.randint(0, 59))
        who.append(rnd.choice(staff))
        team.append(rnd.choice(teams))
        came.append(start)
        went.append(end)

        def said(t: datetime) -> str:
            half = "오전" if t.hour < 12 else "오후"
            return f"{t:%Y-%m-%d} {half} {(t.hour - 1) % 12 + 1}:{t.minute:02d}"

        rows.append([who[-1], team[-1], said(start), said(end)])
    header = ["직원", "부서", "출근", "퇴근"]
    return Dataset("ko_shift_ampm", "shifts, Korean morning / afternoon markers", [("근무.csv", csv_bytes(header, rows))], [
        Col("직원", ("text",), who),
        Col("부서", ("text",), team),
        Col("출근", ("datetime",), came, [row[2] for row in rows]),
        Col("퇴근", ("datetime",), went, [row[3] for row in rows]),
    ])  # fmt: skip


@dataset
def de_codes_leading_zeros() -> Dataset:
    """Customer addresses from Germany: postal codes with leading zeros, 18-digit references and IBANs that must stay
    text, quantities that are numbers."""
    rnd = random.Random(121)
    places = [("01067", "Dresden"), ("04109", "Leipzig"), ("06108", "Halle"), ("09111", "Chemnitz"), ("80331", "München"), ("10115", "Berlin"),
              ("07743", "Jena"), ("02625", "Bautzen")]  # fmt: skip
    rows = []
    for n in range(30):
        code, town = places[n % len(places)]
        ref = str(100_000_000_000_000_000 + rnd.randint(0, 899_999_999_999_999_999))
        iban = "DE" + "".join(str(rnd.randint(0, 9)) for _ in range(20))
        rows.append([code, town, ref, iban, str(rnd.randint(1, 500))])
    header = ["PLZ", "Ort", "Referenz", "IBAN", "Menge"]
    return Dataset("de_codes_leading_zeros", "addresses, leading zeros, 18-digit references", [("kunden.csv", csv_bytes(header, rows, ";"))], [
        Col("PLZ", ("text",), [row[0] for row in rows]),
        Col("Ort", ("text",), [row[1] for row in rows]),
        Col("Referenz", ("text",), [row[2] for row in rows]),
        Col("IBAN", ("text",), [row[3] for row in rows]),
        Col("Menge", ("int", "decimal"), [int(row[4]) for row in rows], [row[4] for row in rows]),
    ])  # fmt: skip


@dataset
def ar_hijri_lunar() -> Dataset:
    """Zakat records from Saudi Arabia: Arabic-Indic digits, amounts in riyals written "١٢٬٥٠٠٫٧٥ ر.س", and the
    Islamic (lunar) calendar date beside the Gregorian one ("١٤٤٧/٠٩/٠١ هـ")."""
    rnd = random.Random(122)
    # The lunar calendar is read from tables (Umm al-Qura), not worked out: a person expects its column kept as written.
    # The Gregorian column beside it is the date. 1 Ramadan 1447 is taken as 18 February 2026, days 1 to 29 only.
    ramadan = date(2026, 2, 18)
    cities = ["الرياض", "جدة", "الدمام", "مكة"]
    rows, city, amount, greg, hijri_written = [], [], [], [], []
    for _ in range(30):
        offset = rnd.randint(0, 28)
        day = ramadan + timedelta(days=offset)
        city.append(rnd.choice(cities))
        amount.append(round(rnd.uniform(100, 900_000), 2))
        greg.append(day)
        hijri_written.append(script_digits(f"1447/09/{offset + 1:02d}", "٠") + " هـ")
        rows.append([city[-1], script_digits(grouped(amount[-1], 2, "٫", "٬"), "٠") + " ر.س", script_digits(day.strftime("%d/%m/%Y"), "٠"), hijri_written[-1]])
    header = ["المدينة", "المبلغ", "التاريخ", "التاريخ الهجري"]
    return Dataset("ar_hijri_lunar", "zakat, Arabic-Indic digits, riyal letters, lunar Hijri dates", [("zakat.csv", csv_bytes(header, rows))], [
        Col("المدينة", ("text",), city),
        Col("المبلغ", ("decimal",), amount, [row[1] for row in rows]),
        Col("التاريخ", ("date",), greg, [row[2] for row in rows]),
        Col("التاريخ الهجري", ("text",), hijri_written),
    ])  # fmt: skip


# ---------------------------------------------------------------- layouts


@dataset
def es_catalog_semicolons() -> Dataset:
    """A product catalogue from Spain: ";" between cells, quoted cells holding ";" and doubled quotes, and a ";" at the
    end of every line, the header's too (a last column with no name and no value)."""
    rnd = random.Random(123)
    things = ['Tornillo; acero "inox"', "Tuerca M8", 'Arandela; 10 mm; "zinc"', "Clavo", "Taco; nylon"]
    rows, ref, desc, price, stock, live = [], [], [], [], [], []
    for n in range(30):
        ref.append(f"A-{n + 1:03d}")
        desc.append(rnd.choice(things))
        price.append(round(rnd.uniform(0.05, 40), 2))
        stock.append(rnd.randint(0, 5000))
        live.append(rnd.random() < 0.6)
    lines = ["Referencia;Descripción;Precio;Stock;Activo;"]
    for r in range(30):
        quoted = '"' + desc[r].replace('"', '""') + '"' if ";" in desc[r] or '"' in desc[r] else desc[r]
        lines.append(f"{ref[r]};{quoted};{grouped(price[r], 2, ',', '.')};{stock[r]};{'sí' if live[r] else 'no'};")
    return Dataset("es_catalog_semicolons", "catalogue, quoted semicolons, trailing delimiter", [("catalogo.csv", ("\r\n".join(lines) + "\r\n").encode("utf-8"))], [
        Col("Referencia", ("text",), ref),
        Col("Descripción", ("text",), desc),
        Col("Precio", ("decimal",), price, [grouped(p, 2, ",", ".") for p in price]),
        Col("Stock", ("int", "decimal"), stock, [str(s) for s in stock]),
        Col("Activo", ("bool",), live, ["sí" if v else "no" for v in live]),
    ])  # fmt: skip


@dataset
def it_fixed_width() -> Dataset:
    """A bank's fixed-width export from Italy (.txt): columns by position, names with spaces in them, numbers aligned
    right, account numbers with leading zeros."""
    rnd = random.Random(124)
    names = ["Anna Maria Rossi", "Giuseppe Verdi", "Luca De Angelis", "Chiara Lo Russo", "Marco Di Stefano"]
    branches = ["Milano Centro", "Roma Eur", "Napoli Porto", "Torino"]
    rows = []
    for n in range(30):
        rows.append((f"{rnd.randint(1, 99_999):07d}", rnd.choice(names), round(rnd.uniform(-5000, 250_000), 2), days(rnd, date(2005, 1, 1), date(2026, 3, 1)), rnd.choice(branches)))
    lines = [f"{'CONTO':<10}{'INTESTATARIO':<22}{'SALDO':>12}  {'APERTURA':<10}  {'FILIALE':<14}"]
    for account, name, balance, opened, branch in rows:
        lines.append(f"{account:<10}{name:<22}{balance:>12.2f}  {opened.isoformat():<10}  {branch:<14}")
    return Dataset("it_fixed_width", "bank export, fixed-width columns", [("conti.txt", ("\n".join(lines) + "\n").encode("utf-8"))], [
        Col("CONTO", ("text",), [row[0] for row in rows]),
        Col("INTESTATARIO", ("text",), [row[1] for row in rows]),
        Col("SALDO", ("decimal",), [row[2] for row in rows], [f"{row[2]:.2f}" for row in rows]),
        Col("APERTURA", ("date",), [row[3] for row in rows], [row[3].isoformat() for row in rows]),
        Col("FILIALE", ("text",), [row[4] for row in rows]),
    ])  # fmt: skip


@dataset
def br_statement_preamble() -> Dataset:
    """A bank statement from Brazil: six lines of bank name, account, period and a blank line before the header on
    line 7; "1.234,56" and "-120,00"; day-first dates."""
    rnd = random.Random(125)
    what = ["PIX recebido", "Tarifa bancária", "Pagamento boleto", "Transferência TED", "Compra débito"]
    lines = ["Banco Exemplo S.A.", "Extrato de conta corrente", "Agência: 1234-5;Conta: 67890-1", "Período: 01/03/2026 a 31/03/2026",
             "Emitido em 01/04/2026 10:15", "", "Data;Histórico;Valor;Saldo"]  # fmt: skip
    balance, rows = 1500.0, []
    for when in sorted(with_late_days(rnd, 30, date(2026, 3, 1), date(2026, 3, 31))):
        value = round(rnd.uniform(-900, 2500), 2)
        balance = round(balance + value, 2)
        rows.append((when, rnd.choice(what), value, balance))
        lines.append(f"{when:%d/%m/%Y};{rows[-1][1]};{grouped(value, 2, ',', '.')};{grouped(balance, 2, ',', '.')}")
    return Dataset("br_statement_preamble", "bank statement, header on line 7", [("extrato.csv", ("\r\n".join(lines) + "\r\n").encode("cp1252"))], [
        Col("Data", ("date",), [row[0] for row in rows], [f"{row[0]:%d/%m/%Y}" for row in rows]),
        Col("Histórico", ("text",), [row[1] for row in rows]),
        Col("Valor", ("decimal",), [row[2] for row in rows], [grouped(row[2], 2, ",", ".") for row in rows]),
        Col("Saldo", ("decimal",), [row[3] for row in rows], [grouped(row[3], 2, ",", ".") for row in rows]),
    ])  # fmt: skip


@dataset
def es_subtotals_xlsx() -> Dataset:
    """Regional sales from Spain in a workbook: a subtotal row after each region ("Subtotal Norte") and a grand
    total ("Total general") at the end; only the product rows are data."""
    rnd = random.Random(126)
    regions = {"Norte": 5, "Sur": 5, "Centro": 4}
    products = ["Aceite", "Vino", "Queso", "Jamón", "Miel"]
    data, layout = [], []
    for region, n in regions.items():
        block = [(region, products[i], rnd.randint(1, 900), round(rnd.uniform(10, 9000), 2)) for i in range(n)]
        data.extend(block)
        layout.extend(block)
        layout.append((f"Subtotal {region}", None, sum(b[2] for b in block), round(sum(b[3] for b in block), 2)))
    layout.append(("Total general", None, sum(d[2] for d in data), round(sum(d[3] for d in data), 2)))

    def fill(book, sheet):
        for c, name in enumerate(["Región", "Producto", "Unidades", "Importe"]):
            sheet.write_string(0, c, name)
        for r, (region, product, units, amount) in enumerate(layout, 1):
            sheet.write_string(r, 0, region)
            if product is not None:
                sheet.write_string(r, 1, product)
            sheet.write_number(r, 2, units)
            sheet.write_number(r, 3, amount)

    return Dataset("es_subtotals_xlsx", "sales, subtotal rows in the middle of a workbook", [("ventas.xlsx", workbook([("Ventas", fill)]))], [
        Col("Región", ("text",), [d[0] for d in data]),
        Col("Producto", ("text",), [d[1] for d in data]),
        Col("Unidades", ("int", "decimal"), [d[2] for d in data]),
        Col("Importe", ("decimal",), [d[3] for d in data]),
    ])  # fmt: skip


@dataset
def de_merged_header_xlsx() -> Dataset:
    """Quarterly branch figures in a workbook whose header is two rows: "Q1 2026" and "Q2 2026" merged over
    "Umsatz" and "Kosten", "Filiale" merged down over both rows."""
    rnd = random.Random(127)
    branches = ["Zürich", "Genf", "Basel", "Bern", "Luzern", "Lugano", "Chur", "Sitten"]
    data = [(b, *(round(rnd.uniform(1000, 99_000), 2) for _ in range(4))) for b in branches]

    def fill(book, sheet):
        middle = book.add_format({"align": "center", "bold": True})
        sheet.merge_range(0, 0, 1, 0, "Filiale", middle)
        sheet.merge_range(0, 1, 0, 2, "Q1 2026", middle)
        sheet.merge_range(0, 3, 0, 4, "Q2 2026", middle)
        for c, name in enumerate(["Umsatz", "Kosten", "Umsatz", "Kosten"], 1):
            sheet.write_string(1, c, name)
        for r, row in enumerate(data, 2):
            sheet.write_string(r, 0, row[0])
            for c in range(1, 5):
                sheet.write_number(r, c, row[c])

    return Dataset("de_merged_header_xlsx", "branches, merged header over two rows", [("quartale.xlsx", workbook([("Quartale", fill)]))], [
        Col("Filiale", ("text",), [d[0] for d in data]),
        Col(("Q1", "Umsatz"), ("decimal",), [d[1] for d in data]),
        Col(("Q1", "Kosten"), ("decimal",), [d[2] for d in data]),
        Col(("Q2", "Umsatz"), ("decimal",), [d[3] for d in data]),
        Col(("Q2", "Kosten"), ("decimal",), [d[4] for d in data]),
    ])  # fmt: skip


@dataset
def many_sheets_500() -> Dataset:
    """One workbook of 500 small sheets (a daily log per site), each a header and three rows."""
    rnd = random.Random(128)
    sheets, kept = [], {}
    for k in range(1, 501):
        rows = [(date(2026, 1, 1) + timedelta(days=rnd.randint(0, 300)), rnd.randint(0, 999), rnd.choice(["Nord", "Süd", "Ost"])) for _ in range(3)]
        kept[k] = rows

        def fill(book, sheet, rows=rows):
            dated = book.add_format({"num_format": "yyyy-mm-dd"})
            for c, name in enumerate(["Tag", "Menge", "Zone"]):
                sheet.write_string(0, c, name)
            for r, (day, qty, zone) in enumerate(rows, 1):
                sheet.write_datetime(r, 0, datetime.combine(day, datetime.min.time()), dated)
                sheet.write_number(r, 1, qty)
                sheet.write_string(r, 2, zone)

        sheets.append((f"T{k:03d}", fill))
    probe = kept[250]
    return Dataset("many_sheets_500", "500 sheets of three rows in one workbook", [("standorte.xlsx", workbook(sheets))], [
        Col("Tag", ("date", "datetime"), [row[0] for row in probe]),
        Col("Menge", ("int", "decimal"), [row[1] for row in probe]),
        Col("Zone", ("text",), [row[2] for row in probe]),
    ], table="T250", tables=500, seconds=30)  # fmt: skip


@dataset
def one_row() -> Dataset:
    """A file of one data row."""
    text = "Produkt,Preis,Datum,Lager\nKäse,12.50,2026-03-15,7\n"
    return Dataset("one_row", "one data row", [("einzeln.csv", text.encode())], [
        Col("Produkt", ("text",), ["Käse"]),
        Col("Preis", ("decimal",), [12.5], ["12.50"]),
        Col("Datum", ("date",), [date(2026, 3, 15)], ["2026-03-15"]),
        Col("Lager", ("int", "decimal"), [7], ["7"]),
    ])  # fmt: skip


@dataset
def one_column() -> Dataset:
    """A file of one column: city names with spaces, one quoted with a comma inside, no delimiter anywhere else."""
    towns = ["São Paulo", "Rio de Janeiro", "Belo Horizonte", "Porto Alegre", "Brasília, DF", "Foz do Iguaçu", "São Luís"]
    text = "Cidade\n" + "\n".join(f'"{t}"' if "," in t else t for t in towns) + "\n"
    return Dataset("one_column", "one column, values with spaces", [("cidades.csv", text.encode())], [Col("Cidade", ("text",), towns)])


@dataset
def empty_files() -> Dataset:
    """A file of no bytes and a file of blank lines and spaces: each refused with a message that names it."""
    return Dataset("empty_files", "nothing in the file", [("leer.csv", b""), ("nur_leerzeilen.csv", b"\r\n\r\n   \r\n\t\r\n")],
                   refused=("leer.csv", "nur_leerzeilen.csv"), stages=("import",))  # fmt: skip


@dataset
def header_only() -> Dataset:
    """A file of a header line and no rows."""
    return Dataset("header_only", "a header and no rows", [("vorlage.csv", "Name;Wert;Datum\r\n".encode())], [
        Col("Name", ("text",), []), Col("Wert", ("text", "int", "decimal"), []), Col("Datum", ("text", "date"), []),
    ], stages=("import", "types", "values", "union", "export", "script"))  # fmt: skip


@dataset
def fr_macroman_cr() -> Dataset:
    """Delivery notes from an old Mac: Mac Roman bytes, CR alone ending each line, notes over two lines inside quotes,
    ";" between cells, amounts with a decimal comma."""
    rnd = random.Random(129)
    notes = ["Livré au client\rsigné à l'accueil", "Colis abîmé", "Reçu par M. Lefèvre\rà 14 h", "Laissé chez le gardien", "Retour à l'expéditeur"]
    rows = []
    for n, when in enumerate(with_late_days(rnd, 24, date(2026, 1, 1), date(2026, 6, 30))):
        rows.append((f"BL-{n + 1:04d}", rnd.choice(notes), round(rnd.uniform(1, 999), 2), when))
    lines = ["Réf;Remarque;Montant;Date"]
    for ref, note, amount, when in rows:
        cell = f'"{note}"' if "\r" in note else note
        lines.append(f"{ref};{cell};{f'{amount:.2f}'.replace('.', ',')};{when:%d/%m/%Y}")
    return Dataset("fr_macroman_cr", "delivery notes, Mac Roman, CR line ends, two-line cells", [("livraisons.csv", ("\r".join(lines) + "\r").encode("mac_roman"))], [
        Col("Réf", ("text",), [row[0] for row in rows]),
        Col("Remarque", ("text",), [row[1] for row in rows]),
        Col("Montant", ("decimal",), [row[2] for row in rows], [f"{row[2]:.2f}".replace(".", ",") for row in rows]),
        Col("Date", ("date",), [row[3] for row in rows], [f"{row[3]:%d/%m/%Y}" for row in rows]),
    ])  # fmt: skip


@dataset
def de_excel_sep_hint() -> Dataset:
    """A CSV saved by Excel with its delimiter hint as the first line ("sep=;", after a byte-order mark): the hint is
    neither a header nor a row."""
    rnd = random.Random(134)
    goods = ["Schrauben", "Dübel", "Muttern", "Scheiben"]
    rows = [(rnd.choice(goods), rnd.randint(1, 900), round(rnd.uniform(0.01, 30), 2)) for _ in range(25)]
    lines = ["\ufeffsep=;", "Artikel;Menge;Preis"] + [f"{a};{m};{f'{p:.2f}'.replace('.', ',')}" for a, m, p in rows]
    return Dataset("de_excel_sep_hint", "Excel's sep=; line above the header", [("bestand.csv", ("\r\n".join(lines) + "\r\n").encode())], [
        Col("Artikel", ("text",), [r[0] for r in rows]),
        Col("Menge", ("int", "decimal"), [r[1] for r in rows], [str(r[1]) for r in rows]),
        Col("Preis", ("decimal",), [r[2] for r in rows], [f"{r[2]:.2f}".replace(".", ",") for r in rows]),
    ])  # fmt: skip


@dataset
def sv_periods() -> Dataset:
    """Monthly figures from Sweden keyed by periods, not days: "2026-03", "03/2026" and "2026 Q1". Read as dates they
    are the first day of the period; kept as text they are as written; never a number or another day."""
    rnd = random.Random(135)
    rows, firsts, quarters = [], [], []
    for n in range(24):
        first = date(2024 + n // 12, n % 12 + 1, 1)
        firsts.append(first)
        quarters.append(date(first.year, (first.month - 1) // 3 * 3 + 1, 1))
        rows.append([first.strftime("%Y-%m"), first.strftime("%m/%Y"), f"{first.year} Q{(first.month - 1) // 3 + 1}", f"{round(rnd.uniform(1, 9999), 2)}".replace(".", ",")])
    header = ["Period", "Månad", "Kvartal", "Försäljning"]
    return Dataset("sv_periods", "months and quarters as periods", [("perioder.csv", csv_bytes(header, rows, ";"))], [
        Col("Period", ("date", "text"), firsts, [r[0] for r in rows]),
        Col("Månad", ("date", "text"), firsts, [r[1] for r in rows]),
        Col("Kvartal", ("date", "text"), quarters, [r[2] for r in rows]),
        Col("Försäljning", ("decimal",), [float(r[3].replace(",", ".")) for r in rows], [r[3] for r in rows]),
    ])  # fmt: skip


@dataset
def mixed_date_forms() -> Dataset:
    """Orders merged from three systems: one date column written 2026-03-15, 15.03.2026 and 03/15/2026 (the slashed
    form only where its day is over 12, so each cell reads one way)."""
    rnd = random.Random(136)
    rows, when = [], []
    for n in range(30):
        day = days(rnd, date(2025, 1, 1), date(2026, 12, 31))
        if n % 3 == 2:
            while day.day <= 12:
                day = days(rnd, date(2025, 1, 1), date(2026, 12, 31))
        when.append(day)
        written = [day.isoformat(), day.strftime("%d.%m.%Y"), day.strftime("%m/%d/%Y")][n % 3]
        rows.append([f"O-{n + 1:04d}", written, str(rnd.randint(1, 99)), ["web", "shop", "phone"][n % 3]])
    header = ["Order", "Date", "Qty", "Channel"]
    return Dataset("mixed_date_forms", "one date column in three forms", [("orders_merged.csv", csv_bytes(header, rows))], [
        Col("Order", ("text",), [r[0] for r in rows]),
        Col("Date", ("date",), when, [r[1] for r in rows]),
        Col("Qty", ("int", "decimal"), [int(r[2]) for r in rows], [r[2] for r in rows]),
        Col("Channel", ("text",), [r[3] for r in rows]),
    ])  # fmt: skip


@dataset
def en_weights_three_places() -> Dataset:
    """Parcel weights in kilograms to the gram ("1.234", "12.500"): three digits after a point in a file that writes
    every other number with a decimal point; they are decimals, not thousands."""
    rnd = random.Random(137)
    rows = []
    for n in range(30):
        kg = round(rnd.uniform(1, 99.999), 3)
        rows.append([f"PK{n + 1:05d}", f"{kg:.3f}", f"{round(rnd.uniform(1, 80), 2):.2f}", str(rnd.randint(1, 9)), rnd.choice(["road", "air", "sea"])])
    header = ["parcel", "weight_kg", "price", "boxes", "carrier"]
    return Dataset("en_weights_three_places", "three decimals after a point", [("parcels.csv", csv_bytes(header, rows))], [
        Col("parcel", ("text",), [r[0] for r in rows]),
        Col("weight_kg", ("decimal",), [float(r[1]) for r in rows], [r[1] for r in rows]),
        Col("price", ("decimal",), [float(r[2]) for r in rows], [r[2] for r in rows]),
        Col("boxes", ("int", "decimal"), [int(r[3]) for r in rows], [r[3] for r in rows]),
        Col("carrier", ("text",), [r[4] for r in rows]),
    ])  # fmt: skip


@dataset
def de_thousands_points() -> Dataset:
    """Stock counts from Germany: thousands marked with a point ("1.234", "12.500") in a file that writes its decimals
    with a comma ("3,50"); they are whole numbers."""
    rnd = random.Random(138)
    rows = []
    for n in range(30):
        pieces = rnd.randint(1_000, 99_999)
        rows.append([f"Artikel {n + 1}", grouped(pieces, 0, ",", "."), f"{rnd.uniform(0.1, 90):.2f}".replace(".", ","), rnd.choice(["Halle 1", "Halle 2"])])
    header = ["Bezeichnung", "Stück", "Preis", "Lager"]
    return Dataset("de_thousands_points", "a point as the thousands mark", [("lager.csv", csv_bytes(header, rows, ";"))], [
        Col("Bezeichnung", ("text",), [r[0] for r in rows]),
        Col("Stück", ("int", "decimal"), [int(r[1].replace(".", "")) for r in rows], [r[1] for r in rows]),
        Col("Preis", ("decimal",), [float(r[2].replace(",", ".")) for r in rows], [r[2] for r in rows]),
        Col("Lager", ("text",), [r[3] for r in rows]),
    ])  # fmt: skip


@dataset
def de_ragged_rows() -> Dataset:
    """A phone list whose rows stop early: the last cells of some rows are missing altogether (no delimiters)."""
    rnd = random.Random(139)
    people = ["Anna Weber", "Jonas Fischer", "Lea Wagner", "Paul Becker", "Mia Hoffmann"]
    teams = ["Einkauf", "Vertrieb", "IT"]
    lines, cells = ["Name,Abteilung,Telefon,Raum,Notiz"], []
    for n in range(30):
        row = [rnd.choice(people), rnd.choice(teams), f"+49 30 {rnd.randint(1000000, 9999999)}", str(rnd.randint(100, 499)), rnd.choice(["Homeoffice", "Teilzeit", "Leitung"])]
        keep = 5 if n % 4 else rnd.choice([2, 3, 4])
        cells.append(row[:keep] + [None] * (5 - keep))
        lines.append(",".join(row[:keep]))
    return Dataset("de_ragged_rows", "rows shorter than the header", [("telefonliste.csv", ("\n".join(lines) + "\n").encode())], [
        Col("Name", ("text",), [c[0] for c in cells]),
        Col("Abteilung", ("text",), [c[1] for c in cells]),
        Col("Telefon", ("text",), [c[2] for c in cells]),
        Col("Raum", ("int", "decimal"), [None if c[3] is None else int(c[3]) for c in cells], [c[3] for c in cells]),
        Col("Notiz", ("text",), [c[4] for c in cells]),
    ])  # fmt: skip


@dataset
def fr_times_h() -> Dataset:
    """Course sessions from France: start times written "15/03/2026 14h30" (h between hours and minutes), lengths
    "1h30" that are durations."""
    rnd = random.Random(140)
    rows, start = [], []
    for when in with_late_days(rnd, 30, date(2026, 1, 1), date(2026, 6, 30)):
        moment = datetime.combine(when, datetime.min.time()) + timedelta(hours=rnd.randint(8, 18), minutes=rnd.choice([0, 15, 30, 45]))
        start.append(moment)
        rows.append([rnd.choice(["Algèbre", "Chimie", "Histoire"]), f"{moment:%d/%m/%Y} {moment.hour}h{moment.minute:02d}", f"{rnd.randint(1, 3)}h{rnd.choice([0, 30]):02d}"])
    header = ["Cours", "Début", "Durée"]
    return Dataset("fr_times_h", "times written 14h30", [("seances.csv", csv_bytes(header, rows, ";"))], [
        Col("Cours", ("text",), [r[0] for r in rows]),
        Col("Début", ("datetime",), start, [r[1] for r in rows]),
        Col("Durée", ("text", "other"), [r[2] for r in rows]),
    ])  # fmt: skip


@dataset
def id_sales_rupiah() -> Dataset:
    """Sales from Indonesia: "Rp 1.250.000" amounts, Indonesian month names ("15 Maret 2026"), Ya / Tidak."""
    rnd = random.Random(141)
    months = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"]
    rows, day, amount, paid = [], [], [], []
    for when in with_late_days(rnd, 30, date(2025, 7, 1), date(2026, 6, 30)):
        day.append(when)
        amount.append(rnd.randint(10, 9_000) * 1_000)
        paid.append(rnd.random() < 0.5)
        rows.append([rnd.choice(["Jakarta", "Surabaya", "Bandung", "Medan"]), f"{when.day} {months[when.month - 1]} {when.year}", "Rp " + grouped(amount[-1], 0, ",", "."), "Ya" if paid[-1] else "Tidak"])
    header = ["Kota", "Tanggal", "Jumlah", "Lunas"]
    return Dataset("id_sales_rupiah", "Indonesian months, rupiah, Ya / Tidak", [("penjualan.csv", csv_bytes(header, rows))], [
        Col("Kota", ("text",), [r[0] for r in rows]),
        Col("Tanggal", ("date",), day, [r[1] for r in rows]),
        Col("Jumlah", ("int", "decimal"), amount, [r[2] for r in rows]),
        Col("Lunas", ("bool",), paid, [r[3] for r in rows]),
    ])  # fmt: skip


@dataset
def ro_cp1250_cedilla() -> Dataset:
    """Invoices from Romania in Windows-1250, which writes ş and ţ with a cedilla (not the comma below of ș ț):
    Romanian month names, "1.234,50 lei", Da / Nu."""
    rnd = random.Random(142)
    months = ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie", "noiembrie", "decembrie"]
    towns = ["Bucureşti", "Timişoara", "Constanţa", "Iaşi", "Braşov"]
    rows, town, day, amount, paid = [], [], [], [], []
    for when in with_late_days(rnd, 30, date(2026, 1, 1), date(2026, 12, 31)):
        town.append(rnd.choice(towns))
        day.append(when)
        amount.append(round(rnd.uniform(5, 90_000), 2))
        paid.append(rnd.random() < 0.5)
        rows.append([town[-1], f"{when.day} {months[when.month - 1]} {when.year}", grouped(amount[-1], 2, ",", ".") + " lei", "Da" if paid[-1] else "Nu"])
    header = ["Oraş", "Data facturii", "Sumă", "Plătită"]
    return Dataset("ro_cp1250_cedilla", "Romanian, cedilla letters, Windows-1250", [("facturi.csv", csv_bytes(header, rows, ";", "cp1250"))], [
        Col("Oraş", ("text",), town),
        Col("Data facturii", ("date",), day, [r[1] for r in rows]),
        Col("Sumă", ("decimal",), amount, [r[2] for r in rows]),
        Col("Plătită", ("bool",), paid, [r[3] for r in rows]),
    ])  # fmt: skip


# ---------------------------------------------------------------- time


@dataset
def de_dst_meter() -> Dataset:
    """Hourly meter readings in Germany across both changes of summer time in 2026 (29 March: 02:00 does not exist;
    25 October: 02:00 comes twice): one column with offsets, one of local clock times as written."""
    berlin = ZoneInfo("Europe/Berlin")
    rnd = random.Random(130)
    rows, meter, utc, local_written, local, kwh = [], [], [], [], [], []
    for first in (datetime(2026, 3, 28, 23, tzinfo=timezone.utc), datetime(2026, 10, 24, 22, tzinfo=timezone.utc)):
        for h in range(7):
            moment = first + timedelta(hours=h)
            here = moment.astimezone(berlin)
            for m in ("Z1", "Z2"):
                meter.append(m)
                utc.append(moment.replace(tzinfo=None))
                local.append(here.replace(tzinfo=None))
                local_written.append(here.strftime("%Y-%m-%d %H:%M"))
                kwh.append(round(rnd.uniform(0.1, 3), 3))
                rows.append([m, here.isoformat(timespec="seconds"), local_written[-1], f"{kwh[-1]}"])
    header = ["Zähler", "Zeit", "Ortszeit", "kWh"]
    return Dataset("de_dst_meter", "meter, summer time changes, offsets", [("zaehler.csv", csv_bytes(header, rows))], [
        Col("Zähler", ("text",), meter),
        Col("Zeit", ("datetime",), utc, [row[1] for row in rows]),
        Col("Ortszeit", ("datetime",), local, local_written),
        Col("kWh", ("decimal",), kwh, [row[3] for row in rows]),
    ])  # fmt: skip


@dataset
def sensor_10ms() -> Dataset:
    """A vibration sensor at 10 ms steps: 30,000 rows of times with milliseconds and three axes."""
    rnd = random.Random(131)
    start = datetime(2026, 3, 15, 8, 0, 0)
    states = ["idle", "run", "stop"]
    t, ax, ay, az, state = [], [], [], [], []
    lines = ["t,ax,ay,az,state"]
    for i in range(30_000):
        moment = start + timedelta(milliseconds=10 * i)
        values = [round(rnd.uniform(-2, 2), 4) for _ in range(3)]
        t.append(moment)
        ax.append(values[0])
        ay.append(values[1])
        az.append(values[2])
        state.append(states[(i // 2500) % 3])
        lines.append(f"{moment:%Y-%m-%d %H:%M:%S}.{moment.microsecond // 1000:03d},{values[0]},{values[1]},{values[2]},{state[-1]}")
    return Dataset("sensor_10ms", "sensor, 10 ms steps, 30,000 rows", [("vibration.csv", ("\n".join(lines) + "\n").encode())], [
        Col("t", ("datetime",), t, [line.split(",")[0] for line in lines[1:]]),
        Col("ax", ("decimal",), ax), Col("ay", ("decimal",), ay), Col("az", ("decimal",), az),
        Col("state", ("text",), state),
    ])  # fmt: skip


# ---------------------------------------------------------------- units and currencies

RATES_EUR = {"EUR": 1.0, "USD": 0.92, "GBP": 1.17, "JPY": 0.0061, "CHF": 1.05}  # what one unit is worth in euros (typed by the user)


@dataset
def de_expenses_codes() -> Dataset:
    """Expense claims from Germany in four currencies written as ISO codes before or after the amount ("USD 12.50",
    "12,50 EUR", "1.234,00 EUR", "JPY 1200"): the column must stay text, and Standardize units with typed rates turns
    it into euros."""
    rnd = random.Random(132)
    people = ["Schmidt", "Öztürk", "Nowak", "Weiß"]
    purposes = ["Hotel", "Taxi", "Essen", "Bahn"]
    rows, written, euros = [], [], []
    for n in range(32):
        code = ["EUR", "USD", "GBP", "JPY", "CHF"][n % 5]
        if code == "JPY":
            amount = float(rnd.randint(300, 90_000))
            cell = f"JPY {int(amount)}"
        elif code == "EUR":
            amount = round(rnd.uniform(1, 3000), 2)
            cell = f"{grouped(amount, 2, ',', '.')} EUR"
        elif code == "USD":
            amount = round(rnd.uniform(1, 900), 2)
            cell = f"USD {amount:.2f}"
        else:
            amount = round(rnd.uniform(1, 900), 2)
            cell = f"{code} {amount:.2f}"
        written.append(cell)
        euros.append(amount * RATES_EUR[code])
        rows.append([rnd.choice(people), rnd.choice(purposes), cell, days(rnd, date(2026, 1, 1), date(2026, 3, 31)).isoformat()])
    header = ["Mitarbeiter", "Zweck", "Betrag", "Datum"]
    return Dataset("de_expenses_codes", "expenses, currency codes before and after", [("spesen.csv", csv_bytes(header, rows, ";"))], [
        Col("Mitarbeiter", ("text",), [row[0] for row in rows]),
        Col("Zweck", ("text",), [row[1] for row in rows]),
        Col("Betrag", ("text",), written),
        Col("Datum", ("date",), [date.fromisoformat(row[3]) for row in rows], [row[3] for row in rows]),
    ], units=[{"col": "Betrag", "to": "EUR", "map": dict(RATES_EUR), "want": euros}])  # fmt: skip


@dataset
def clinic_mixed_units() -> Dataset:
    """Patient measurements from a clinic: heights in cm, m, inches and feet-and-inches ("5 ft 7 in", 5'11"), weights in
    kg and lb, temperatures in °C and °F."""
    rnd = random.Random(133)
    rows, height_cm, weight_kg, temp_c = [], [], [], []
    for n in range(30):
        cm = rnd.randint(150, 200)
        form = n % 5
        if form == 0:
            h = f"{cm} cm"
            height_cm.append(float(cm))
        elif form == 1:
            h = f"{cm / 100:.2f} m"
            height_cm.append(round(cm / 100, 2) * 100)
        elif form == 2:
            inches = round(cm / 2.54)
            h = f"{inches} in"
            height_cm.append(inches * 2.54)
        elif form == 3:
            inches = round(cm / 2.54)
            h = f"{inches // 12} ft {inches % 12} in"
            height_cm.append(inches * 2.54)
        else:
            inches = round(cm / 2.54)
            h = f"{inches // 12}'{inches % 12}\""
            height_cm.append(inches * 2.54)
        kg = round(rnd.uniform(45, 120), 1)
        if n % 2:
            w = f"{kg} kg"
            weight_kg.append(kg)
        else:
            lb = round(kg / 0.45359237)
            w = f"{lb} lb"
            weight_kg.append(lb * 0.45359237)
        c = round(rnd.uniform(36, 39.5), 1)
        if n % 3:
            t = f"{c} °C" if n % 2 else f"{c}°C"
            temp_c.append(c)
        else:
            f = round(c * 9 / 5 + 32, 1)
            t = f"{f} °F"
            temp_c.append((f - 32) * 5 / 9)
        rows.append([f"P{n + 1:02d}", ["Station A", "Station B", "Ambulanz"][n % 3], h, w, t])
    header = ["Patient", "Ward", "Height", "Weight", "Temp"]
    return Dataset("clinic_mixed_units", "clinic, metric and imperial in one column", [("clinic.csv", csv_bytes(header, rows))], [
        Col("Patient", ("text",), [row[0] for row in rows]),
        Col("Ward", ("text",), [row[1] for row in rows]),
        Col("Height", ("text",), [row[2] for row in rows]),
        Col("Weight", ("text",), [row[3] for row in rows]),
        Col("Temp", ("text",), [row[4] for row in rows]),
    ], units=[{"col": "Height", "to": "cm", "want": height_cm}, {"col": "Weight", "to": "kg", "want": weight_kg},
              {"col": "Temp", "to": "°C", "want": temp_c}])  # fmt: skip


def build_all() -> dict[str, Dataset]:
    made = [make() for make in ALL]
    return {ds.name: ds for ds in made}


def describe(value: Any) -> str:
    return repr(value)[:200]
