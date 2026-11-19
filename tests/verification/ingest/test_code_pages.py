"""Text files in code pages other than UTF-8 (agent readers, generality-blind G01): app/code_pages.py and the reader.

Every file is made here, in a language and the code page that language's computers write: words of my own (weekdays,
colours, goods, notes, people's names, towns), never the blind battery's. A file is right when its column names and
every cell come back as the text that was encoded, compared with the text itself (NFC), and when the encoding the
receipt names decodes the file's bytes to that same text (two code pages that give the same text are the same
reading). Short files have 5 rows, long ones 300; a few one-row files of scripts that leave no doubt.
"""

from __future__ import annotations

import codecs
import random
import time
import unicodedata

import pytest

from app import code_pages, config, readers
from app.errors import UserError
from tests.verification.ingest import make_fixtures as fx

# language: (header, then the words of each column); the last column is a whole number made per row
WORDS: dict[str, tuple[list[str], ...]] = {
    "cs": (["Den", "Barva", "Zboží", "Jméno", "Město"], ["pondělí", "úterý", "středa", "čtvrtek", "pátek"], ["zelená", "bílá", "černá", "žlutá", "červená"],
           ["lednička", "žehlička", "šroubovák", "rychlovarná konvice", "myčka nádobí"], ["Jiří", "Kateřina", "Tomáš", "Věra", "Ondřej"],
           ["Plzeň", "Ústí nad Labem", "České Budějovice", "Hradec Králové", "Třebíč"]),
    "pl": (["Dzień", "Kolor", "Towar", "Imię", "Miasto"], ["poniedziałek", "wtorek", "środa", "czwartek", "piątek"], ["zielony", "biały", "czarny", "żółty", "czerwony"],
           ["lodówka", "żelazko", "śrubokręt", "czajnik elektryczny", "zmywarka"], ["Łukasz", "Małgorzata", "Paweł", "Józef", "Michał"],
           ["Łódź", "Wrocław", "Gdańsk", "Białystok", "Częstochowa"]),
    "hu": (["Nap", "Szín", "Áru", "Név", "Város"], ["hétfő", "kedd", "szerda", "csütörtök", "péntek"], ["zöld", "fehér", "fekete", "sárga", "piros"],
           ["hűtőszekrény", "vasaló", "csavarhúzó", "vízforraló", "mosogatógép"], ["Ödön", "Erzsébet", "Győző", "Lőrinc", "Ildikó"],
           ["Pécs", "Győr", "Nyíregyháza", "Kecskemét", "Székesfehérvár"]),
    "ru": (["День", "Цвет", "Товар", "Имя", "Город"], ["понедельник", "вторник", "среда", "четверг", "пятница"], ["зелёный", "белый", "чёрный", "жёлтый", "красный"],
           ["холодильник", "утюг", "отвёртка", "электрочайник", "посудомоечная машина"], ["Алексей", "Мария", "Дмитрий", "Юрий", "Наталья"],
           ["Новосибирск", "Екатеринбург", "Нижний Новгород", "Челябинск", "Ростов-на-Дону"]),
    "uk": (["День", "Колір", "Товар", "Ім'я", "Місто"], ["понеділок", "вівторок", "середа", "четвер", "п'ятниця"], ["зелений", "білий", "чорний", "жовтий", "червоний"],
           ["холодильник", "праска", "викрутка", "електрочайник", "посудомийна машина"], ["Олександр", "Євген", "Ірина", "Галина", "Віталій"],
           ["Київ", "Харків", "Запоріжжя", "Івано-Франківськ", "Тернопіль"]),
    "el": (["Ημέρα", "Χρώμα", "Είδος", "Όνομα", "Πόλη"], ["Δευτέρα", "Τρίτη", "Τετάρτη", "Πέμπτη", "Παρασκευή"], ["πράσινο", "λευκό", "μαύρο", "κίτρινο", "κόκκινο"],
           ["ψυγείο", "σίδερο", "κατσαβίδι", "βραστήρας", "πλυντήριο πιάτων"], ["Γιώργος", "Ελένη", "Δημήτρης", "Σοφία", "Αικατερίνη"],
           ["Θεσσαλονίκη", "Ηράκλειο", "Λάρισα", "Ιωάννινα", "Καβάλα"]),
    "tr": (["Gün", "Renk", "Ürün", "Ad", "Şehir"], ["pazartesi", "salı", "çarşamba", "perşembe", "cuma"], ["yeşil", "beyaz", "siyah", "sarı", "kırmızı"],
           ["buzdolabı", "ütü", "tornavida", "su ısıtıcısı", "bulaşık makinesi"], ["Ayşe", "Gülşen", "İbrahim", "Çağrı", "Şükrü"],
           ["İstanbul", "İzmir", "Diyarbakır", "Eskişehir", "Muğla"]),
    "he": (["יום", "צבע", "פריט", "שם", "עיר"], ["ראשון", "שני", "שלישי", "רביעי", "חמישי"], ["ירוק", "לבן", "שחור", "צהוב", "אדום"],
           ["מקרר", "מגהץ", "מברג", "קומקום חשמלי", "מדיח כלים"], ["יוסי", "מיכל", "נועה", "שירה", "יעקב"],
           ["ירושלים", "חיפה", "באר שבע", "נתניה", "פתח תקווה"]),
    "ar": (["اليوم", "اللون", "الصنف", "الاسم", "المدينة"], ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة"], ["أخضر", "أبيض", "أسود", "أصفر", "أحمر"],
           ["ثلاجة", "مكواة", "مفك براغي", "غلاية كهربائية", "غسالة صحون"], ["محمد", "فاطمة", "عائشة", "مريم", "يوسف"],
           ["القاهرة", "الرياض", "بيروت", "بغداد", "دمشق"]),
    "lt": (["Diena", "Spalva", "Prekė", "Vardas", "Miestas"], ["pirmadienis", "antradienis", "trečiadienis", "ketvirtadienis", "penktadienis"],
           ["žalia", "balta", "juoda", "geltona", "raudona"], ["šaldytuvas", "lygintuvas", "atsuktuvas", "virdulys", "indaplovė"],
           ["Rūta", "Žydrūnas", "Aušra", "Eglė", "Gintarė"], ["Klaipėda", "Šiauliai", "Panevėžys", "Marijampolė", "Mažeikiai"]),
    "vi": (["Ngày", "Màu", "Hàng", "Họ tên", "Thành phố"], ["thứ hai", "thứ ba", "thứ tư", "thứ năm", "thứ sáu"], ["xanh lá", "trắng", "đen", "vàng", "đỏ"],
           ["tủ lạnh", "bàn là", "tua vít", "ấm siêu tốc", "máy rửa bát"], ["Nguyễn Văn An", "Trần Thị Bình", "Hoàng Minh Đức", "Vũ Thị Hương", "Đỗ Văn Minh"],
           ["Hà Nội", "Đà Nẵng", "Hải Phòng", "Cần Thơ", "Biên Hòa"]),
    "th": (["วัน", "สี", "สินค้า", "ชื่อ", "เมือง"], ["วันจันทร์", "วันอังคาร", "วันพุธ", "วันพฤหัสบดี", "วันศุกร์"], ["เขียว", "ขาว", "ดำ", "เหลือง", "แดง"],
           ["ตู้เย็น", "เตารีด", "ไขควง", "กาต้มน้ำไฟฟ้า", "เครื่องล้างจาน"], ["สมชาย", "สมหญิง", "ประเสริฐ", "วิไล", "กาญจนา"],
           ["เชียงใหม่", "ภูเก็ต", "ขอนแก่น", "หาดใหญ่", "นครราชสีมา"]),
    "zh": (["星期", "颜色", "商品", "姓名", "城市"], ["星期一", "星期二", "星期三", "星期四", "星期五"], ["绿色", "白色", "黑色", "黄色", "红色"],
           ["冰箱", "熨斗", "螺丝刀", "电热水壶", "洗碗机"], ["王伟", "李娜", "刘洋", "陈静", "赵丽"], ["广州", "深圳", "成都", "杭州", "武汉"]),
    "zh_tw": (["星期", "顏色", "商品", "姓名", "城市"], ["星期一", "星期二", "星期三", "星期四", "星期五"], ["綠色", "白色", "黑色", "黃色", "紅色"],
              ["冰箱", "熨斗", "螺絲起子", "電熱水壺", "洗碗機"], ["陳志明", "林淑芬", "黃建國", "張美玲", "王雅婷"], ["臺北", "高雄", "臺中", "新竹", "嘉義"]),
    "ja": (["曜日", "色", "商品", "氏名", "都市"], ["月曜日", "火曜日", "水曜日", "木曜日", "金曜日"], ["緑", "白", "黒", "黄色", "赤"],
           ["冷蔵庫", "アイロン", "ドライバー", "電気ケトル", "食器洗い機"], ["佐藤太郎", "鈴木花子", "高橋健一", "渡辺さくら", "加藤ゆき"],
           ["札幌", "福岡", "横浜", "神戸", "仙台"]),
    "ko": (["요일", "색상", "상품", "이름", "도시"], ["월요일", "화요일", "수요일", "목요일", "금요일"], ["초록", "흰색", "검정", "노랑", "빨강"],
           ["냉장고", "다리미", "드라이버", "전기주전자", "식기세척기"], ["김민준", "이서연", "박지훈", "최수빈", "윤지아"], ["부산", "인천", "대구", "대전", "광주"]),
    "de": (["Wochentag", "Farbe", "Ware", "Name", "Stadt"], ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag"], ["grün", "weiß", "schwarz", "gelb", "rot"],
           ["Kühlschrank", "Bügeleisen", "Schraubenzieher", "Küchenwaage", "Spülmaschine"], ["Jürgen", "Sören", "Bärbel", "Günther", "Dörte"],
           ["München", "Köln", "Düsseldorf", "Nürnberg", "Göttingen"]),
    "fr": (["Jour", "Couleur", "Article", "Prénom", "Ville"], ["lundi", "mardi", "mercredi", "jeudi", "vendredi"], ["vert", "blanc", "noir", "jaune", "rouge"],
           ["réfrigérateur", "fer à repasser", "tournevis", "bouilloire électrique", "lave-vaisselle"], ["Hélène", "François", "Jérôme", "Cécile", "Loïc"],
           ["Orléans", "Besançon", "Nîmes", "Saint-Étienne", "Angoulême"]),
    "es": (["Día", "Color", "Artículo", "Nombre", "Ciudad"], ["lunes", "martes", "miércoles", "jueves", "viernes"], ["verde", "blanco", "negro", "amarillo", "marrón"],
           ["frigorífico", "plancha", "destornillador", "cafetera eléctrica", "lavavajillas"], ["José", "Íñigo", "Begoña", "Joaquín", "Mónica"],
           ["Málaga", "Córdoba", "Logroño", "Ávila", "Almería"]),
}

# (language, Python codec): at least one file per Windows code page 1250-1258, several ISO-8859 parts, KOI8, the East
# Asian ones, Windows-874 and Mac Roman
CASES = [
    ("cs", "cp1250"), ("pl", "cp1250"), ("hu", "iso8859_2"), ("pl", "iso8859_2"), ("ru", "cp1251"), ("ru", "koi8_r"),
    ("ru", "iso8859_5"), ("uk", "cp1251"), ("uk", "koi8_u"), ("el", "cp1253"), ("el", "iso8859_7"), ("tr", "cp1254"),
    ("tr", "iso8859_9"), ("he", "cp1255"), ("ar", "cp1256"), ("lt", "cp1257"), ("vi", "cp1258"), ("th", "cp874"),
    ("zh", "gbk"), ("zh", "gb18030"), ("zh_tw", "big5"), ("ja", "shift_jis"), ("ja", "euc_jp"), ("ko", "euc_kr"),
    ("fr", "mac_roman"), ("de", "mac_roman"), ("fr", "iso8859_15"),
]  # fmt: skip
ONE_ROW = [("ru", "cp1251"), ("el", "cp1253"), ("he", "cp1255"), ("ar", "cp1256"), ("th", "cp874"), ("zh", "gbk"), ("ja", "shift_jis"), ("ko", "euc_kr")]


def legacy(text: str, codec: str) -> bytes:
    """`text` as `codec` writes it; Windows-1258 writes Vietnamese tone marks as marks of their own, after the letter."""
    if codec != "cp1258":
        return text.encode(codec)
    out = []
    for ch in unicodedata.normalize("NFC", text):
        try:
            out.append(ch.encode(codec))
            continue
        except UnicodeEncodeError:
            pass
        base, *marks = unicodedata.normalize("NFD", ch)
        joined = True
        while joined:  # put back into the letter what the code page has a letter for (ê, ơ, ư, ă ...)
            joined = False
            for k, mark in enumerate(marks):
                one = unicodedata.normalize("NFC", base + mark)
                if len(one) == 1:
                    try:
                        one.encode(codec)
                    except UnicodeEncodeError:
                        continue
                    base, marks, joined = one, marks[:k] + marks[k + 1 :], True
                    break
        out.append((base + "".join(marks)).encode(codec))
    return b"".join(out)


def made(lang: str, rows: int, seed: int = 0, delimiter: str = ";") -> tuple[list[str], list[list[str]], str]:
    """(header, rows, the file's text) of a made-up file."""
    header, *columns = WORDS[lang]
    rng = random.Random(f"{lang}-{rows}-{seed}")
    body = [[rng.choice(column) for column in columns] + [str(rng.randint(1, 9999))] for _ in range(rows)]
    names = [*header, "Nr"]
    text = "\r\n".join(delimiter.join(line) for line in [names, *body]) + "\r\n"
    return names, body, text


@pytest.fixture()
def cur():
    con = fx.connect()
    yield con.cursor()
    con.close()


def read(cur, tmp_path, data: bytes, name: str = "file.csv", **options) -> tuple[dict, list[list]]:
    path = tmp_path / name
    path.write_bytes(data)
    (sheet,) = readers.load_file(cur, path, name, lambda index: f"raw_{index}", **options)
    return sheet, [row[1:] for row in fx.table_rows(cur, sheet["table"])]


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def check(sheet: dict, cells: list[list], data: bytes, names: list[str], body: list[list[str]], text: str) -> None:
    said = sheet["receipt"]["encoding"]
    assert said not in (None, "UTF-8"), said
    assert nfc(data.decode(code_pages.codec(said))) == nfc(text), f"read as {said}"
    assert sheet["guess"]["columns"] == names
    assert cells == [names, *body]


@pytest.mark.parametrize("rows", [5, 300])
@pytest.mark.parametrize(("lang", "codec"), CASES, ids=[f"{lang}-{codec}" for lang, codec in CASES])
def test_a_file_in_a_code_page_reads_as_written(cur, tmp_path, lang, codec, rows) -> None:
    names, body, text = made(lang, rows)
    data = legacy(text, codec)
    assert not data.isascii() and data != text.encode("utf-8")
    sheet, cells = read(cur, tmp_path, data)
    check(sheet, cells, data, names, body, text)
    assert sheet["receipt"]["lost_bytes"] == 0 and not any("�" in str(cell) for row in cells for cell in row)


@pytest.mark.parametrize(("lang", "codec"), ONE_ROW, ids=[f"{lang}-{codec}" for lang, codec in ONE_ROW])
def test_one_row_of_a_script_of_its_own_is_enough(cur, tmp_path, lang, codec) -> None:
    for seed in range(3):
        names, body, text = made(lang, 1, seed)
        data = legacy(text, codec)
        sheet, cells = read(cur, tmp_path, data)
        check(sheet, cells, data, names, body, text)


def test_the_label_is_the_code_page_of_the_file(cur, tmp_path) -> None:
    for lang, codec, label in [("cs", "cp1250", "Windows-1250"), ("ru", "koi8_r", "KOI8-R"), ("th", "cp874", "Windows-874"),
                               ("tr", "cp1254", "Windows-1254"), ("he", "cp1255", "Windows-1255"), ("vi", "cp1258", "Windows-1258")]:
        _, _, text = made(lang, 40)
        sheet, _ = read(cur, tmp_path, legacy(text, codec))
        assert sheet["receipt"]["encoding"] == label, (lang, codec)


def test_windows_1252_and_the_unicode_encodings_stay_as_they_were(cur, tmp_path) -> None:
    for lang in ("de", "fr", "es"):
        names, body, text = made(lang, 30)
        sheet, cells = read(cur, tmp_path, text.encode("cp1252"))
        assert sheet["receipt"]["encoding"] == "Windows-1252" and cells == [names, *body]
    names, body, text = made("ru", 30, delimiter="\t")
    for data, label in [
        (codecs.BOM_UTF16_LE + text.encode("utf-16-le"), "UTF-16 LE"),
        (codecs.BOM_UTF16_BE + text.encode("utf-16-be"), "UTF-16 BE"),
        (text.encode("utf-16-le"), "UTF-16 LE"),
        (codecs.BOM_UTF8 + text.encode("utf-8"), "UTF-8"),
        (text.encode("utf-8"), "UTF-8"),
    ]:
        sheet, cells = read(cur, tmp_path, data)
        assert sheet["receipt"]["encoding"] == label and cells == [names, *body], label


def test_plain_ascii_is_utf_8_and_nothing_is_said(cur, tmp_path) -> None:
    sheet, cells = read(cur, tmp_path, b"code,qty\nAB-1,3\nCD-2,4\n")
    assert sheet["receipt"]["encoding"] == "UTF-8" and sheet["receipt"]["lost_bytes"] == 0
    assert not any("UTF" in warning or "encoding" in warning.lower() for warning in sheet["warnings"])
    assert cells == [["code", "qty"], ["AB-1", "3"], ["CD-2", "4"]]


def test_utf_8_with_a_stray_byte_stays_utf_8_and_the_byte_is_counted(cur, tmp_path) -> None:
    names, body, text = made("pl", 200, delimiter=",")
    data = text.encode("utf-8") + b"Zielona G\xf3ra,1\r\n"  # the last line written by another program, in ISO-8859-2
    sheet, cells = read(cur, tmp_path, data)
    assert sheet["receipt"]["encoding"] == "UTF-8"
    assert cells[:-1] == [names, *body] and cells[-1][:2] == ["Zielona G�ra", "1"]
    assert sheet["receipt"]["lost_bytes"] == 1
    assert "1 byte not UTF-8: shown as �." in sheet["warnings"]


def test_vietnamese_marks_come_back_composed(cur, tmp_path) -> None:
    names, body, text = made("vi", 60)
    data = legacy(text, "cp1258")
    assert unicodedata.normalize("NFC", data.decode("cp1258")) != data.decode("cp1258")  # the file holds marks of their own
    sheet, cells = read(cur, tmp_path, data)
    assert sheet["receipt"]["encoding"] == "Windows-1258"
    assert cells == [names, *body]
    assert all(unicodedata.is_normalized("NFC", cell) for row in cells for cell in row)


def test_a_picked_encoding_is_read_as_picked(cur, tmp_path) -> None:
    names, body, text = made("cs", 20)
    data = legacy(text, "cp1250")
    sheet, cells = read(cur, tmp_path, data, encoding="Windows-1252")
    assert sheet["receipt"]["encoding"] == "Windows-1252"
    assert cells == [line.split(";") for line in data.decode("cp1252").splitlines()]
    sheet, cells = read(cur, tmp_path, data, encoding="ISO-8859-2")
    assert cells == [line.split(";") for line in data.decode("iso8859_2").splitlines()]
    with pytest.raises(UserError) as caught:
        read(cur, tmp_path, data, encoding="EBCDIC-37")
    assert "EBCDIC-37" in caught.value.sentence() and "UTF-8" in caught.value.sentence()


def test_bytes_a_picked_code_page_has_no_character_for_are_counted(cur, tmp_path) -> None:
    data = "a;b\r\n1;€\r\n".encode("cp1252") + b"2;\x81\r\n"  # 0x81 is no character of Windows-1252
    sheet, cells = read(cur, tmp_path, data, encoding="Windows-1252")
    assert cells == [["a", "b"], ["1", "€"], ["2", "�"]] and sheet["receipt"]["lost_bytes"] == 1
    assert "1 byte not Windows-1252: shown as �." in sheet["warnings"]


def test_the_candidates_are_a_setting(monkeypatch, cur, tmp_path) -> None:
    names, body, text = made("ru", 30)
    data = text.encode("koi8_r")
    monkeypatch.setattr(config, "CODE_PAGES", "windows-1252, windows-1251")  # KOI8-R left out on purpose
    assert code_pages.candidates() == ["Windows-1252", "Windows-1251"]
    assert code_pages.options() == ["UTF-8", "UTF-16 LE", "UTF-16 BE", "UTF-32", "Windows-1252", "Windows-1251"]
    sheet, _ = read(cur, tmp_path, data)
    assert sheet["receipt"]["encoding"] in ("Windows-1252", "Windows-1251")
    monkeypatch.setattr(config, "CODE_PAGES", "koi8-r, windows-1251")
    sheet, cells = read(cur, tmp_path, data)
    assert sheet["receipt"]["encoding"] == "KOI8-R" and cells == [names, *body]


def test_a_name_python_does_not_know_stops_the_start_naming_the_setting() -> None:
    with pytest.raises(config.BadSetting) as caught:
        config._code_pages("windows-1250, klingon-1, utf-16")
    said = str(caught.value)
    assert "AUGER_CODE_PAGES" in said and "klingon-1" in said and "utf-16" in said
    assert config._code_pages("cp1250,koi8-u") == "cp1250,koi8-u"
    assert code_pages.label("windows-1250") == code_pages.label("cp1250") == "Windows-1250"
    assert code_pages.label("iso-8859-2") == "ISO-8859-2" and code_pages.codec("ISO-8859-2") == "iso8859-2"


def test_the_sample_holds_only_lines_beyond_ascii_up_to_the_setting(monkeypatch, tmp_path) -> None:
    path = tmp_path / "f.csv"
    path.write_bytes(b"a,b\n" + b"plain,1\n" * 1000 + "čisté,2\n".encode("cp1250") * 2000)
    monkeypatch.setattr(config.limits, "CODE_PAGE_SAMPLE_KB", 1)
    found = code_pages.sample(path)
    assert 900 <= len(found) <= 1024 and b"plain" not in found
    assert all(line == "čisté,2".encode("cp1250") for line in found.split(b"\n")[:-1])


def test_a_large_file_is_told_quickly(cur, tmp_path) -> None:
    names, body, text = made("uk", 30_000)
    data = text.encode("cp1251")
    assert len(data) > 1_500_000
    started = time.perf_counter()
    sheet, _ = read(cur, tmp_path, data)
    assert sheet["receipt"]["encoding"] == "Windows-1251" and sheet["rows"] == 30_001
    assert time.perf_counter() - started < 15


def test_ranking_names_every_reading_once(cur) -> None:
    _, _, text = made("de", 30)
    ranked = code_pages.ranking(text.encode("cp1252"))
    labels = [label for _, label in ranked]
    assert labels[0] == "Windows-1252" and len(labels) == len(set(labels))
    # German letters are the same in Windows-1250 and ISO-8859-1: those readings give the same text, listed once
    assert "ISO-8859-1" not in labels


def test_the_users_own_alphabets_help(tmp_path) -> None:
    """A language without an alphabet here (Northern Sami: ŋ, ŧ, đ) reads better once the user's words file names its
    letters; every other part of the guess stays as it was."""
    from app import locale_words

    text = "Báiki;Ássi\r\nGuovdageaidnu;Čázádat\r\nKárášjohka;Ŋuorra\r\nUnjárga;Ŧeahkka\r\nOhcejohka;Đuolba\r\n"
    data = text.encode("iso8859_4")
    before = dict((label, score) for score, label in code_pages.ranking(data))["ISO-8859-4"]
    words = tmp_path / "words.json"
    words.write_text('{"letters": ["áčđŋšŧž"]}', encoding="utf-8")
    try:
        assert locale_words.reload(words).letters == ("áčđŋšŧž",)
        after = dict((label, score) for score, label in code_pages.ranking(data))["ISO-8859-4"]
        assert after < before
        assert code_pages.guess(data) == "ISO-8859-4"
    finally:
        locale_words.reload(None)
    assert locale_words.table().letters == ()
