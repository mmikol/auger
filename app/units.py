"""Units of measure as data, and how a cell that holds a number and a unit is read (SPEC 15.8).

Nothing here looks at a column's name: a unit is found in the cells themselves ("12 kg", "26.4 lb",
"3,5 kg", "12kg", "1.2 t", "500 g") or in a second column the user picks.

Families and units
------------------
Every family has a base unit (factor 1); a unit is `value * factor + offset` of the base (only the
temperatures have an offset). Base units: mass kg, length m, area m2, volume m3, temperature K,
duration s, data size B, speed m/s, energy J, pressure Pa. There are no currencies: a rate is
typed by the user in the step ("map"), never built in. No month or year either: their length varies.

A unit has an id (the value a step stores in `to`, matched exactly), a label (what the page and
the sentence show), a name, `aliases` (matched without regard to case) and `exact` spellings
(matched with case: "B" is a byte and "b" a bit, "m" a metre while "M" is nothing, "K" a kelvin
while "k" is nothing). Spellings in several languages and plurals are listed; `[s]` in a spelling
stands for "with and without": "kilogram[s]" is kilogram and kilograms.

Some spellings name more than one unit of a family and are never guessed: a bare "ton" (short ton,
long ton or metric tonne), "gal" / "gallon" (US or UK), "pt", "qt", "fl oz", and "kb" / "mb" / "gb"
/ "tb" written in small letters (bytes or bits). They stay blank until the user maps them in the
step. Within one family a spelling is never both a unit and ambiguous; across families it may be
("mb" is a millibar in pressure and ambiguous in data size): a step converts within one family, so
the target's family decides.

More units: an optional JSON file named by AUGER_UNITS, read when a step or the form first needs
it and again when the file changes (tables built before keep their numbers until their steps change
or Auger starts again). A file that cannot be used makes every Standardize units step say so:

    {"families": {"angle": {"label": "Angle"}},
     "units": [{"id": "deg", "family": "angle", "factor": 1, "label": "deg", "name": "degree",
                "aliases": ["deg", "degree[s]"], "exact": [], "offset": 0}],
     "aliases": {"kilo": "kg"},
     "ambiguous": {"pfund": ["kg", "lb"]}}

A unit of the file may name an existing family; its factor is relative to that family's base.

How a cell is read
------------------
CELL_PATTERN splits a cell into an optional unit written before the number ("USD 12", "$12"), the
number, and the unit after it ("12 kg", "12kg"). The number is read by app/typeparse.py (thousands
marks, a decimal point or comma). A unit is written in the cell's own spelling and tidied the same
way in SQL and in Python (`token_sql`, `tidy_token`): a few look-alike characters made one ("º" ->
"°", "²" -> "2", "µ" -> "μ", curly quotes -> straight), dots and "^" left out, white space made one
space, none around "/" or after "°".

Public API
----------
    table() -> Table                            every family and unit (built in + AUGER_UNITS)
    tidy_token(text) -> str                     a unit as written, tidied (the SQL of token_sql does the same)
    token_sql(expr) -> SQL                      the same in SQL
    CELL_PATTERN, CELL_GROUPS                   the regular expression that cuts a cell (RE2, for regexp_extract)
    Table.find(token) -> [Match]                every reading of a tidied unit, over all families
    Table.resolve(text, extra) -> Unit          a unit typed by the user (the target): UserError when unknown or ambiguous
    Table.lookup(family, extra) -> Lookup       what a step needs to convert within one family
    read_map(value) -> {token: Unit-or-rate}    the step's "map", checked
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

from app import setting_names
from app.errors import UserError
from app.sqlutil import lit

FILE_SETTING = setting_names.name("UNITS")  # AUGER_UNITS (app/setting_names.py reads its old name too)
RATES = "rates"  # the family made of the rates the user types in a step

# ---------------------------------------------------------------- the families

FAMILIES: dict[str, str] = {
    "mass": "Mass", "length": "Length", "area": "Area", "volume": "Volume", "temperature": "Temperature",
    "duration": "Duration", "data": "Data size", "speed": "Speed", "energy": "Energy", "pressure": "Pressure",
}  # fmt: skip

# (id, family, factor, label, name, aliases (any case), exact spellings (with case), offset)
_LB = Fraction("0.45359237")  # the international pound, exactly
_IN = Fraction("0.0254")  # the international inch, exactly
_US_GAL = 231 * _IN**3  # 3.785411784 litres
_UK_GAL = Fraction("0.00454609")
# Factors are worked out as exact fractions and rounded to the nearest double once, so a square foot
# is 0.09290304 m2 and not 0.0929030399...
_UNITS: tuple[tuple, ...] = (
    # mass (kg)
    ("ug", "mass", 1e-9, "µg", "microgram", "μg|ug|mcg|microgram[s]|microgramme[s]|Mikrogramm"),
    ("mg", "mass", 1e-6, "mg", "milligram",
     "mg|milligram[s]|milligramme[s]|Milligramm|miligramo[s]|milligrammo|milligrammi|miligrama[s]|miligram|miligramy|milligramma|milligrammaa"),
    ("g", "mass", 1e-3, "g", "gram",
     "g|gr|grs|gm|gms|gram[s]|gramme[s]|Gramm|gramo[s]|grammo|grammi|grama[s]|gramy|gramów|gramů|gramma|grammaa|gramu"),
    ("kg", "mass", 1.0, "kg", "kilogram",
     "kg|kgs|kilo[s]|kilogram[s]|kilogramme[s]|Kilogramm|Kilogramme|kilogramo[s]|chilogrammo|chilogrammi|chilo|"
     "quilograma[s]|quilo[s]|kilogramy|kilogramów|kilogramů|kilogramu|kilogramma|kilogrammaa"),
    ("t", "mass", 1000.0, "t", "metric tonne",
     "t|mt|tonne[s]|metric ton[s]|metric tonne[s]|Tonnen|tonelada[s]|tonelada métrica|toneladas métricas|tonnellata|tonnellate|"
     "tona|tony|tuna|tuny|tun|tonni|tonnia"),
    ("short_ton", "mass", 2000 * _LB, "short ton", "short ton", "short ton[s]|US ton[s]|ton (US)|tons (US)|sh tn|tn"),
    ("long_ton", "mass", 2240 * _LB, "long ton", "long ton", "long ton[s]|UK ton[s]|imperial ton[s]|ton (UK)|tons (UK)|long tn"),
    ("lb", "mass", _LB, "lb", "pound", "lb|lbs|lbm|pound[s]|libra[s]|libbra|libbre"),
    ("oz", "mass", _LB / 16, "oz", "ounce", "oz|ozs|ounce[s]|onza[s]|oncia|once|onça[s]|Unze|Unzen|uns"),
    ("st", "mass", 14 * _LB, "st", "stone", "st|stone[s]"),
    ("grain", "mass", _LB / 7000, "grain", "grain", "grain[s]|gn"),
    ("ct", "mass", 2e-4, "ct", "carat", "ct|carat[s]"),
    # length (m)
    ("nm", "length", 1e-9, "nm", "nanometre", "nanometre[s]|nanometer[s]", "nm"),
    ("um", "length", 1e-6, "µm", "micrometre", "μm|um|micron[s]|micrometre[s]|micrometer[s]"),
    ("mm", "length", 1e-3, "mm", "millimetre",
     "mm|millimetre[s]|millimeter[s]|Millimeter|milímetro[s]|millimetro|millimetri|millimètre[s]|milimetr|milimetry|milimetrów|"
     "milímetro|millimetriä|millimetri"),
    ("cm", "length", 1e-2, "cm", "centimetre",
     "cm|cms|centimetre[s]|centimeter[s]|Zentimeter|centímetro[s]|centimetro|centimetri|centimètre[s]|centymetr|centymetry|"
     "centymetrów|centimetr|centimetry|senttimetri|senttimetriä"),
    ("dm", "length", 0.1, "dm", "decimetre", "dm|decimetre[s]|decimeter[s]|Dezimeter"),
    ("m", "length", 1.0, "m", "metre",
     "mtr|mtrs|metre[s]|meter[s]|Meter|metro[s]|metri|mètre[s]|metr|metry|metrów|metrů|metriä", "m"),
    ("km", "length", 1e3, "km", "kilometre",
     "km|kms|kilometre[s]|kilometer[s]|Kilometer|kilómetro[s]|chilometro|chilometri|kilomètre[s]|quilômetro[s]|quilómetro[s]|"
     "kilometr|kilometry|kilometrów|kilometrů|kilometri|kilometriä"),
    ("in", "length", _IN, "in", "inch", 'in|inch|inches|"|pulgada[s]|pollice|pollici|polegada[s]|pouce[s]|Zoll|duim|tum'),
    ("ft", "length", 12 * _IN, "ft", "foot", "ft|feet|foot|'|pie[s]|piede|piedi|pé[s]|pied[s]|Fuß|voet|fot"),
    ("yd", "length", 36 * _IN, "yd", "yard", "yd|yds|yard[s]|yarda[s]|iarda|iarde|jarda[s]"),
    ("mi", "length", 63360 * _IN, "mi", "mile", "mi|mile[s]|milla[s]|miglio|miglia|milha[s]|Meile|Meilen"),
    ("nmi", "length", 1852.0, "nmi", "nautical mile", "nmi|nautical mile[s]|Seemeile[n]|milla náutica|millas náuticas", "NM"),
    # area (m2)
    ("mm2", "area", 1e-6, "mm²", "square millimetre", "mm2|sq mm|square millimetre[s]|square millimeter[s]"),
    ("cm2", "area", 1e-4, "cm²", "square centimetre", "cm2|sq cm|square centimetre[s]|square centimeter[s]"),
    ("m2", "area", 1.0, "m²", "square metre",
     "m2|sqm|sq m|sq meter[s]|sq metre[s]|square metre[s]|square meter[s]|Quadratmeter|qm|metro cuadrado|metros cuadrados|"
     "metro quadrato|metri quadrati|mètre carré|mètres carrés|metro quadrado|metros quadrados"),
    ("ha", "area", 1e4, "ha", "hectare", "ha|hectare[s]|Hektar|hectárea[s]|ettaro|ettari"),
    ("km2", "area", 1e6, "km²", "square kilometre", "km2|sq km|square kilometre[s]|square kilometer[s]|Quadratkilometer"),
    ("in2", "area", _IN**2, "sq in", "square inch", "in2|sq in|square inch|square inches"),
    ("ft2", "area", (12 * _IN) ** 2, "sq ft", "square foot", "ft2|sq ft|sqft|square foot|square feet"),
    ("yd2", "area", (36 * _IN) ** 2, "sq yd", "square yard", "yd2|sq yd|square yard[s]"),
    ("acre", "area", 4840 * (36 * _IN) ** 2, "acre", "acre", "ac|acre[s]"),
    ("mi2", "area", (63360 * _IN) ** 2, "sq mi", "square mile", "mi2|sq mi|square mile[s]"),
    # volume (m3)
    ("ml", "volume", 1e-6, "ml", "millilitre", "ml|mls|millilitre[s]|milliliter[s]|Milliliter|mililitro[s]|millilitro|millilitri|mililitr|mililitry"),
    ("cl", "volume", 1e-5, "cl", "centilitre", "cl|centilitre[s]|centiliter[s]|Zentiliter|centilitro[s]"),
    ("dl", "volume", 1e-4, "dl", "decilitre", "dl|decilitre[s]|deciliter[s]|Deziliter|decilitro[s]"),
    ("l", "volume", 1e-3, "l", "litre",
     "l|lt|ltr|ltrs|litre[s]|liter[s]|Liter|litro[s]|litri|litr|litry|litrów|litrů|litra|litraa"),
    ("hl", "volume", 0.1, "hl", "hectolitre", "hl|hectolitre[s]|hectoliter[s]|Hektoliter|ettolitro|ettolitri"),
    ("cm3", "volume", 1e-6, "cm³", "cubic centimetre", "cm3|cc|ccm|cu cm|cubic centimetre[s]|cubic centimeter[s]"),
    ("m3", "volume", 1.0, "m³", "cubic metre", "m3|cbm|cu m|cubic metre[s]|cubic meter[s]|Kubikmeter|metro cúbico|metros cúbicos"),
    ("in3", "volume", _IN**3, "cu in", "cubic inch", "in3|cu in|cubic inch|cubic inches"),
    ("ft3", "volume", (12 * _IN) ** 3, "cu ft", "cubic foot", "ft3|cu ft|cubic foot|cubic feet"),
    ("us_gal", "volume", _US_GAL, "US gal", "US gallon",
     "US gal|usgal|gal (US)|gal US|US gallon[s]|gallon (US)|gallons (US)|gallon US|gallons US"),
    ("uk_gal", "volume", _UK_GAL, "UK gal", "UK gallon",
     "UK gal|imp gal|gal (UK)|gal (imp)|gal UK|UK gallon[s]|imperial gallon[s]|gallon (UK)|gallons (UK)|gallon UK|gallons UK"),
    ("us_qt", "volume", _US_GAL / 4, "US qt", "US quart", "US qt|qt (US)|US quart[s]"),
    ("uk_qt", "volume", _UK_GAL / 4, "UK qt", "UK quart", "UK qt|imp qt|qt (UK)|UK quart[s]|imperial quart[s]"),
    ("us_pt", "volume", _US_GAL / 8, "US pt", "US pint", "US pt|pt (US)|US pint[s]"),
    ("uk_pt", "volume", _UK_GAL / 8, "UK pt", "UK pint", "UK pt|imp pt|pt (UK)|UK pint[s]|imperial pint[s]"),
    ("us_fl_oz", "volume", _US_GAL / 128, "US fl oz", "US fluid ounce", "US fl oz|fl oz (US)|US fluid ounce[s]"),
    ("uk_fl_oz", "volume", _UK_GAL / 160, "UK fl oz", "UK fluid ounce", "UK fl oz|imp fl oz|fl oz (UK)|UK fluid ounce[s]|imperial fluid ounce[s]"),
    ("bbl", "volume", 42 * _US_GAL, "bbl", "oil barrel", "bbl|bbls|oil barrel[s]"),
    # temperature (K): kelvin = value * factor + offset
    ("degC", "temperature", 1.0, "°C", "degree Celsius",
     "°C|C|degC|deg C|celsius|degree[s] C|degree[s] celsius|grad celsius|grados celsius|gradi celsius|degré[s] celsius|"
     "centigrade|℃", "", 273.15),
    ("degF", "temperature", Fraction(5, 9), "°F", "degree Fahrenheit",
     "°F|F|degF|deg F|fahrenheit|degree[s] F|degree[s] fahrenheit|grad fahrenheit|grados fahrenheit|℉", "", Fraction("459.67") * 5 / 9),
    ("K", "temperature", 1.0, "K", "kelvin", "kelvin[s]|°K|degK", "K"),
    ("degR", "temperature", Fraction(5, 9), "°R", "degree Rankine", "°R|degR|rankine|degree[s] rankine"),
    # duration (s)
    ("ns", "duration", 1e-9, "ns", "nanosecond", "ns|nanosecond[s]"),
    ("us", "duration", 1e-6, "µs", "microsecond", "μs|us|microsecond[s]"),
    ("ms", "duration", 1e-3, "ms", "millisecond",
     "ms|msec|msecs|millisecond[s]|Millisekunde[n]|milisegundo[s]|millisecondo|millisecondi|milliseconde[s]|milisekunda|milisekundy"),
    ("s", "duration", 1.0, "s", "second",
     "s|sec|secs|second[s]|Sekunde[n]|segundo[s]|seg|secondo|secondi|seconde[s]|seconden|sekund|sekunder|sekunda|sekundy|"
     "sekunti|sekuntia|saniye"),
    ("min", "duration", 60.0, "min", "minute",
     "min|mins|minute[s]|Minuten|minuto[s]|minuti|minut|minuter|minuty|minuta|minuten|minuutti|minuuttia|dakika"),
    ("h", "duration", 3600.0, "h", "hour",
     "h|hr|hrs|hour[s]|Stunde[n]|Std|hora[s]|ora|ore|heure[s]|uur|uren|timme|timmar|godzina|godziny|godzin|hodina|hodiny|"
     "hodin|tunti|tuntia|saat"),
    ("d", "duration", 86400.0, "d", "day",
     "d|day[s]|Tag|Tage|Tagen|día[s]|dia[s]|giorno|giorni|jour[s]|dag|dagen|dagar|dzień|dni|den|dny|dní|päivä|päivää|gün"),
    ("wk", "duration", 604800.0, "wk", "week",
     "wk|wks|week[s]|Woche[n]|semana[s]|settimana|settimane|semaine[s]|weken|vecka|veckor|tydzień|tygodnie|tygodni|týden|"
     "týdny|týdnů|viikko|viikkoa|hafta"),
    # data size (B); kB, MB ... are powers of 1000, KiB, MiB ... powers of 1024
    ("bit", "data", 0.125, "bit", "bit", "bit[s]", "b"),
    ("B", "data", 1.0, "B", "byte", "byte[s]|octet[s]|Byte", "B|o"),
    ("kB", "data", 1e3, "kB", "kilobyte", "kilobyte[s]", "kB|KB|Ko|ko"),
    ("MB", "data", 1e6, "MB", "megabyte", "megabyte[s]", "MB|Mo"),
    ("GB", "data", 1e9, "GB", "gigabyte", "gigabyte[s]", "GB|Go"),
    ("TB", "data", 1e12, "TB", "terabyte", "terabyte[s]", "TB|To"),
    ("PB", "data", 1e15, "PB", "petabyte", "petabyte[s]", "PB|Po"),
    ("KiB", "data", 1024.0, "KiB", "kibibyte", "kib|kibibyte[s]"),
    ("MiB", "data", 1024.0**2, "MiB", "mebibyte", "mib|mebibyte[s]"),
    ("GiB", "data", 1024.0**3, "GiB", "gibibyte", "gib|gibibyte[s]"),
    ("TiB", "data", 1024.0**4, "TiB", "tebibyte", "tib|tebibyte[s]"),
    ("kbit", "data", 125.0, "kbit", "kilobit", "kbit|kbits|kilobit[s]", "Kb"),
    ("Mbit", "data", 1.25e5, "Mbit", "megabit", "mbit|mbits|megabit[s]", "Mb"),
    ("Gbit", "data", 1.25e8, "Gbit", "gigabit", "gbit|gbits|gigabit[s]", "Gb"),
    ("Tbit", "data", 1.25e11, "Tbit", "terabit", "tbit|tbits|terabit[s]", "Tb"),
    # speed (m/s)
    ("m_s", "speed", 1.0, "m/s", "metre per second", "m/s|mps|metre[s] per second|meter[s] per second"),
    ("km_h", "speed", Fraction(1000, 3600), "km/h", "kilometre per hour",
     "km/h|kmh|kph|km/hr|kmph|km/std|kilometre[s] per hour|kilometer[s] per hour|Stundenkilometer"),
    ("mph", "speed", 63360 * _IN / 3600, "mph", "mile per hour", "mph|mi/h|mile[s] per hour"),
    ("kn", "speed", Fraction(1852, 3600), "kn", "knot", "kn|kt|kts|knot[s]|Knoten|nudo[s]|nodo|nodi|nœud[s]|noeud[s]"),
    ("ft_s", "speed", 12 * _IN, "ft/s", "foot per second", "ft/s|fps|feet per second|foot per second"),
    # energy (J)
    ("J", "energy", 1.0, "J", "joule", "j|joule[s]"),
    ("kJ", "energy", 1e3, "kJ", "kilojoule", "kj|kilojoule[s]"),
    ("MJ", "energy", 1e6, "MJ", "megajoule", "mj|megajoule[s]"),
    ("GJ", "energy", 1e9, "GJ", "gigajoule", "gj|gigajoule[s]"),
    ("Wh", "energy", 3600.0, "Wh", "watt-hour", "wh|watt hour[s]|watt-hour[s]"),
    ("kWh", "energy", 3.6e6, "kWh", "kilowatt-hour", "kwh|kilowatt hour[s]|kilowatt-hour[s]|kilowattstunde[n]"),
    ("MWh", "energy", 3.6e9, "MWh", "megawatt-hour", "mwh|megawatt hour[s]|megawatt-hour[s]"),
    ("GWh", "energy", 3.6e12, "GWh", "gigawatt-hour", "gwh|gigawatt hour[s]|gigawatt-hour[s]"),
    ("cal", "energy", 4.184, "cal", "calorie", "cal|calorie[s]", ""),
    ("kcal", "energy", 4184.0, "kcal", "kilocalorie", "kcal|kilocalorie[s]|Kilokalorie[n]", "Cal"),
    ("BTU", "energy", 1055.05585262, "BTU", "British thermal unit", "btu|btus|british thermal unit[s]"),
    # pressure (Pa)
    ("Pa", "pressure", 1.0, "Pa", "pascal", "pa|pascal[s]"),
    ("hPa", "pressure", 100.0, "hPa", "hectopascal", "hpa|hectopascal[s]"),
    ("kPa", "pressure", 1e3, "kPa", "kilopascal", "kpa|kilopascal[s]"),
    ("MPa", "pressure", 1e6, "MPa", "megapascal", "mpa|megapascal[s]"),
    ("bar", "pressure", 1e5, "bar", "bar", "bar|bars"),
    ("mbar", "pressure", 100.0, "mbar", "millibar", "mbar|millibar[s]", "mb"),
    ("psi", "pressure", _LB * Fraction("9.80665") / _IN**2, "psi", "pound per square inch", "psi|lbf/in2|lb/in2|pound[s] per square inch"),
    ("atm", "pressure", 101325.0, "atm", "standard atmosphere", "atm|atmosphere[s]|standard atmosphere[s]"),
    ("mmHg", "pressure", 133.322387415, "mmHg", "millimetre of mercury", "mmhg|mm hg|millimetre[s] of mercury|millimeter[s] of mercury"),
    ("Torr", "pressure", Fraction(101325, 760), "Torr", "torr", "torr"),
    ("inHg", "pressure", 3386.389, "inHg", "inch of mercury", "inhg|in hg|inch of mercury|inches of mercury"),
)  # fmt: skip

# Spellings that name more than one unit of a family: blank until the user maps them in the step.
_AMBIGUOUS: dict[str, tuple[str, ...]] = {
    "ton": ("t", "short_ton", "long_ton"), "tons": ("t", "short_ton", "long_ton"),
    "gal": ("us_gal", "uk_gal"), "gals": ("us_gal", "uk_gal"), "gallon": ("us_gal", "uk_gal"), "gallons": ("us_gal", "uk_gal"),
    "Gallone": ("us_gal", "uk_gal"), "Gallonen": ("us_gal", "uk_gal"), "galón": ("us_gal", "uk_gal"), "galones": ("us_gal", "uk_gal"),
    "qt": ("us_qt", "uk_qt"), "quart": ("us_qt", "uk_qt"), "quarts": ("us_qt", "uk_qt"),
    "pt": ("us_pt", "uk_pt"), "pint": ("us_pt", "uk_pt"), "pints": ("us_pt", "uk_pt"),
    "fl oz": ("us_fl_oz", "uk_fl_oz"), "floz": ("us_fl_oz", "uk_fl_oz"), "fluid ounce": ("us_fl_oz", "uk_fl_oz"),
    "fluid ounces": ("us_fl_oz", "uk_fl_oz"),
    "kb": ("kB", "kbit"), "mb": ("MB", "Mbit"), "gb": ("GB", "Gbit"), "tb": ("TB", "Tbit"),
}  # fmt: skip


def exact(number: Any) -> Fraction:
    """A factor as an exact fraction: 0.45359237 is 45359237 / 10^8, not the double nearest to it."""
    return number if isinstance(number, Fraction) else Fraction(str(number))


@dataclass(frozen=True)
class Unit:
    id: str
    family: str
    factor: Fraction  # one of this unit is `factor` of the family's base unit (plus `offset`)
    label: str
    name: str
    offset: Fraction = Fraction(0)

    def as_option(self, rows: int | None = None) -> dict:
        found = {"value": self.id, "label": self.label, "name": self.name}
        return found if rows is None else {**found, "rows": rows}


@dataclass(frozen=True)
class Match:
    """One reading of a tidied unit: a unit, or the units of one family it could be."""

    family: str
    unit: Unit | None
    candidates: tuple[Unit, ...] = ()


@dataclass
class Lookup:
    """What a step needs to convert within one family, as data for its SQL: tidied spelling -> unit id
    (`exact` with case, `folded` in small letters), and unit id -> (factor, offset)."""

    family: str
    exact: dict[str, str] = field(default_factory=dict)
    folded: dict[str, str] = field(default_factory=dict)
    factors: dict[str, tuple[Fraction, Fraction]] = field(default_factory=dict)


# ---------------------------------------------------------------- tidying a spelling

_LOOK_ALIKE_FROM = "º˚²³µ’′″”“.^"
_LOOK_ALIKE_TO = "°°23μ''\"\"\""  # the dot and the caret have no partner: they are left out
_SPACES_CLASS = "[\\t\\n\\f\\r \\x{00A0}\\x{2007}\\x{202F}]"  # RE2: what counts as white space inside a unit
_SPACES_RE = re.compile("[\t\n\f\r    ]+")
_SLASH_RE = re.compile(" ?/ ?")
_TRANSLATE = str.maketrans(_LOOK_ALIKE_FROM[:10], _LOOK_ALIKE_TO, _LOOK_ALIKE_FROM[10:])


def tidy_token(text: str) -> str:
    """A unit as written, tidied the way token_sql tidies it in SQL."""
    text = _SPACES_RE.sub(" ", text.translate(_TRANSLATE))
    return _SLASH_RE.sub("/", text).replace("° ", "°").strip(" ")


def token_sql(expr: str) -> str:
    """SQL of `tidy_token` over a VARCHAR expression (pasted once)."""
    text = f"translate({expr}, {lit(_LOOK_ALIKE_FROM)}, {lit(_LOOK_ALIKE_TO)})"
    text = f"regexp_replace({text}, {lit(_SPACES_CLASS + '+')}, ' ', 'g')"
    text = f"regexp_replace({text}, ' ?/ ?', '/', 'g')"
    return f"trim(replace({text}, '° ', '°'), ' ')"


# A cell: [unit before] number [unit after]. The number is any run of digits with the marks numbers are
# written with (typeparse decides whether it reads as one); a unit before it starts with no digit, sign,
# dot, comma or bracket, a unit after it with no digit.
_NUMBER = "[+\\-\\x{2212}]?[ ]?(?:[0-9](?:[0-9.,' \\x{00A0}\\x{202F}\\x{2019}]*[0-9])?(?:[.,][0-9]*)?|[.,][0-9]+)"
CELL_PATTERN = (
    f"^{_SPACES_CLASS}*(?:([^0-9+\\-\\x{{2212}}.,(\\t\\n\\f\\r ][^0-9]*?){_SPACES_CLASS}*)?({_NUMBER}){_SPACES_CLASS}*"
    f"([^0-9].*?)?{_SPACES_CLASS}*$"
)
CELL_GROUPS = ("pre", "num", "post")
_MULTIPLIERS = frozenset(("k", "K", "M", "MM", "B", "bn", "Bn", "BN"))  # 1.5K, 2M: a number's own ending (typeparse), not a unit


def multipliers_only(tokens: list[str]) -> bool:
    """True when every unit found is a K / M / B ending, which typeparse reads as part of a number."""
    return bool(tokens) and all(token in _MULTIPLIERS for token in tokens)


# ---------------------------------------------------------------- the table


def _expand(spelling: str) -> list[str]:
    """"kilogram[s]" -> ["kilogram", "kilograms"]; a spelling without brackets as it is."""
    if "[" not in spelling:
        return [spelling]
    return [re.sub(r"\[[^\]]*\]", "", spelling), re.sub(r"\[([^\]]*)\]", r"\1", spelling)]


def _spellings(text: str | list | tuple) -> list[str]:
    parts = text.split("|") if isinstance(text, str) else list(text)
    return [tidy_token(found) for part in parts if part for found in _expand(part)]


class Table:
    """Every family and unit, with the spellings that lead to them."""

    def __init__(self) -> None:
        self.families: dict[str, str] = {}
        self.units: dict[str, Unit] = {}
        self.exact: dict[str, dict[str, str]] = {}  # family -> {spelling with case: unit id}
        self.folded: dict[str, dict[str, str]] = {}  # family -> {spelling in small letters: unit id}
        self.ambiguous: dict[str, dict[str, tuple[str, ...]]] = {}  # family -> {spelling in small letters: unit ids}

    # -- building
    def add_family(self, family: str, label: str) -> None:
        self.families.setdefault(family, label)
        for part in (self.exact, self.folded, self.ambiguous):
            part.setdefault(family, {})

    def add_unit(self, unit: Unit, aliases: Any = (), exact: Any = ()) -> None:
        if unit.id in self.units:
            raise ValueError(f'the unit id "{unit.id}" is used twice')
        if unit.family not in self.families:
            raise ValueError(f'the unit "{unit.id}" names the family "{unit.family}", which is not there')
        if not unit.factor > 0:
            raise ValueError(f'the unit "{unit.id}" needs a factor above 0')
        self.units[unit.id] = unit
        self._spell(unit.family, unit.id, [unit.id], exact=True)
        self._spell(unit.family, unit.id, _spellings(exact), exact=True)
        self._spell(unit.family, unit.id, _spellings(aliases), exact=False)

    def add_alias(self, spelling: str, unit_id: str) -> None:
        unit = self.units.get(unit_id)
        if unit is None:
            raise ValueError(f'"{spelling}" names the unit "{unit_id}", which is not there')
        self._spell(unit.family, unit.id, _spellings([spelling]), exact=False)

    def add_ambiguous(self, spelling: str, unit_ids: Any) -> None:
        units = [self.units.get(unit_id) for unit_id in unit_ids]
        if len(units) < 2 or None in units or len({unit.family for unit in units}) != 1:
            raise ValueError(f'"{spelling}" must name two or more units of one family')
        family, key = units[0].family, tidy_token(spelling).lower()
        if key in self.folded[family]:
            raise ValueError(f'"{spelling}" is a unit of {self.families[family].lower()} already')
        self.ambiguous[family][key] = tuple(unit.id for unit in units)

    def _spell(self, family: str, unit_id: str, spellings: list[str], exact: bool) -> None:
        for spelling in spellings:
            key = spelling if exact else spelling.lower()
            if not key and not exact:
                raise ValueError(f'the unit "{unit_id}" has an empty spelling')
            place = self.exact[family] if exact else self.folded[family]
            if place.get(key, unit_id) != unit_id:
                raise ValueError(f'"{spelling}" names two units of {self.families[family].lower()}: {place[key]} and {unit_id}')
            if not exact and key in self.ambiguous[family]:
                raise ValueError(f'"{spelling}" is listed as naming several units of {self.families[family].lower()}')
            place[key] = unit_id

    # -- reading
    def match_in(self, family: str, token: str) -> Match | None:
        """The unit (or the candidates) a tidied spelling names in one family; None when it names none."""
        unit_id = self.exact[family].get(token) or self.folded[family].get(token.lower())
        if unit_id:
            return Match(family, self.units[unit_id])
        candidates = self.ambiguous[family].get(token.lower())
        return Match(family, None, tuple(self.units[i] for i in candidates)) if candidates else None

    def find(self, token: str) -> list[Match]:
        """Every reading of a tidied spelling, family by family in the table's order."""
        return [found for family in self.families if (found := self.match_in(family, token)) is not None]

    def resolve(self, text: Any, extra: dict | None = None) -> Unit:
        """The unit a user typed or picked (a step's target, the right side of its map). UserError when
        it is no unit, names several, or (a spelling in small letters) is a unit of several kinds."""
        if not isinstance(text, str) or not text.strip():
            raise UserError("Pick the target unit.")
        token = tidy_token(text)
        if extra and token.lower() in extra:
            return extra[token.lower()]
        if token in self.units:
            return self.units[token]
        found = self.find(token)
        exact = [match.unit for match in found if match.unit is not None and token in self.exact[match.family]]
        if len(exact) == 1:
            return exact[0]
        could = [match.unit for match in found if match.unit is not None] + [unit for match in found for unit in match.candidates]
        if len(could) == 1:
            return could[0]
        if could:
            labels = ", ".join(f"{unit.label} ({self.families[unit.family].lower()})" for unit in could)
            raise UserError(f'"{text.strip()}" can be {labels}.', "Pick one of them.")
        raise UserError(f'"{text.strip()}" is not a known unit.', f"Add it to the step's unit map or to {FILE_SETTING}.")

    def options(self, family: str) -> list[Unit]:
        return [unit for unit in self.units.values() if unit.family == family]

    def lookup(self, family: str, extra: dict | None = None) -> Lookup:
        """The spellings and factors of one family, with the user's map first: a spelling the user
        mapped to a unit of another family (or to a rate, when the family is not "rates") is left out
        of the factors, so it gives a blank."""
        found = Lookup(family)
        if family != RATES:
            found.exact = dict(self.exact[family])
            found.folded = dict(self.folded[family])
            found.factors = {unit.id: (unit.factor, unit.offset) for unit in self.options(family)}
        for token, target in (extra or {}).items():
            found.folded[token] = target.id
            if target.family == family == RATES:
                found.factors[target.id] = (target.factor, Fraction(0))
            for key in [key for key in found.exact if key.lower() == token]:
                del found.exact[key]  # the user's map wins over a spelling with case that would be read first
        return found


def _built_in() -> Table:
    table = Table()
    for family, label in FAMILIES.items():
        table.add_family(family, label)
    for unit_id, family, factor, label, name, aliases, *more in _UNITS:
        exact_spellings = more[0] if more else ""
        offset = more[1] if len(more) > 1 else 0
        table.add_unit(Unit(unit_id, family, exact(factor), label, name, exact(offset)), aliases, exact_spellings)
    table.add_alias("Tonne", "t")
    for spelling, unit_ids in _AMBIGUOUS.items():
        table.add_ambiguous(spelling, unit_ids)
    return table


def _with_file(path: Path) -> Table:
    """The built-in table with the units of the user's file added."""
    table = _built_in()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or set(data) - {"families", "units", "aliases", "ambiguous"}:
            raise ValueError('it must hold an object with "families", "units", "aliases" and "ambiguous" (each optional)')
        for family, entry in (data.get("families") or {}).items():
            if not isinstance(family, str) or not family or not isinstance(entry, dict) or not isinstance(entry.get("label", family), str):
                raise ValueError(f'the family "{family}" needs a label')
            table.add_family(family, entry.get("label") or family)
        for entry in data.get("units") or []:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"]:
                raise ValueError("every unit needs an id")
            factor, offset = entry.get("factor"), entry.get("offset", 0)
            if not all(isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n) for n in (factor, offset)):
                raise ValueError(f'the unit "{entry["id"]}" needs a number as its factor')
            unit = Unit(
                entry["id"], str(entry.get("family", "")), exact(factor), str(entry.get("label") or entry["id"]),
                str(entry.get("name") or entry.get("label") or entry["id"]), exact(offset),
            )
            spellings = [entry.get("aliases") or [], entry.get("exact") or []]
            if not all(isinstance(part, list) and all(isinstance(text, str) for text in part) for part in spellings):
                raise ValueError(f'the spellings of the unit "{entry["id"]}" must be lists of text')
            table.add_unit(unit, *spellings)
        for spelling, unit_id in (data.get("aliases") or {}).items():
            table.add_alias(spelling, str(unit_id))
        for spelling, unit_ids in (data.get("ambiguous") or {}).items():
            table.add_ambiguous(spelling, unit_ids if isinstance(unit_ids, list) else [])
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError, AttributeError) as exc:
        named = setting_names.said("UNITS")
        raise UserError(f"{named} ({path}) cannot be used: {exc}.", f"Fix the file or unset {named}.") from None
    return table


_CACHE: dict[Any, Table] = {}


def table() -> Table:
    """The table of units: built in, plus the file named by AUGER_UNITS (read again when it changes)."""
    name = (setting_names.get("UNITS") or "").strip()
    if not name:
        key: Any = None
    else:
        path = Path(name).expanduser()
        try:
            found = path.stat()
            key = (str(path), found.st_mtime_ns, found.st_size)
        except OSError:
            named = setting_names.said("UNITS")
            raise UserError(f"{named} ({path}) is not there.", f"Fix the file name or unset {named}.") from None
    if key not in _CACHE:
        _CACHE.clear()
        _CACHE[key] = _built_in() if key is None else _with_file(Path(key[0]))
    return _CACHE[key]


# ---------------------------------------------------------------- the step's map


def _rate(value: Any) -> float | None:
    """A rate typed into the map: a number above 0 (also as text, with a point or a comma); None for text that is no number."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str) and re.fullmatch(r"\s*[0-9]+(?:[.,][0-9]+)?\s*|\s*[.,][0-9]+\s*", value):
        number = float(value.strip().replace(",", "."))
    else:
        return None
    if not math.isfinite(number) or number <= 0:
        raise UserError("A rate in the unit map must be a number above 0.")
    return number


def read_map(value: Any, units: Table, most: int, said: str) -> dict[str, Unit]:
    """The step's map, checked: {tidied spelling in small letters ("" = no unit written): a Unit}. A
    rate becomes a unit of the family "rates" whose id is the spelling itself. `most` is the most
    spellings a map may list, `said` that limit in words."""
    if value is None or value == {}:
        return {}
    if not isinstance(value, dict):
        raise UserError("The unit map must list a unit or a rate for each spelling.")
    if len(value) > most:
        raise UserError(f"The unit map lists {len(value):,} spellings; a step takes at most {said}.")
    found: dict[str, Unit] = {}
    for spelling, target in value.items():
        if not isinstance(spelling, str):
            raise UserError("The unit map must list a unit or a rate for each spelling.")
        key = tidy_token(spelling).lower()
        if target is None or (isinstance(target, str) and not target.strip()):
            continue  # a row of the map left empty
        rate = _rate(target)
        if rate is not None:
            label = tidy_token(spelling) or "(none)"
            found[key] = Unit(key, RATES, exact(rate), label, label)
            continue
        if not isinstance(target, str):
            raise UserError(f'Type a unit or a rate for "{spelling}".')
        try:
            found[key] = units.resolve(target)
        except UserError as exc:
            raise UserError(f'The unit map: {exc.message}', exc.hint) from None
    return found
