"""Stages of the second blind battery that fail today, each marked xfail(strict=True) with its finding id in
.build/generality-blind2.md. A fix removes its line here: a stage that passes while marked fails the run (strict).
Two ids on one stage: both must be fixed before the stage passes."""

KNOWN: dict[tuple[str, str], str] = {
    ("ch_payroll_xlsx", "values"): "H01",  # Swiss "CHF 4'000.–" (no cents) read as -4000
    ("mixed_date_forms", "values"): "H02",  # a dotted 01.02.2025 read month first in a column that also writes 03/15/2025
    ("es_subtotals_xlsx", "import"): "H03",  # subtotal rows in the middle (and so the grand total) stay data
    ("es_subtotals_xlsx", "values"): "H03",
    ("it_fixed_width", "import"): "H04",  # a fixed-width .txt is one column, its header a data row
    ("it_fixed_width", "types"): "H04",
    ("it_fixed_width", "values"): "H04",
    ("it_fixed_width", "pivot"): "H04",
    ("many_sheets_500", "import"): "H05",  # 500 sheets of 3 rows take about 2 minutes (each table hashes the whole workbook)
    ("vi_cp1258", "script"): "H06",  # script.py: Windows-1258 read without composing the tone marks
    ("fr_macroman_cr", "script"): "H06",  # script.py: a CR inside a quoted cell stays CR, the app makes it LF
    ("he_cp1255", "types"): "H07",  # a right-to-left mark before an amount keeps the column text
    ("de_lab_scientific", "types"): "H08",  # 1.5e3 / 3E5 not numbers; E+11 and up: "digits lost"
    ("uk_koi8u", "types"): "H09",  # "грн"
    ("ar_hijri_lunar", "types"): "H09",  # "ر.س"
    ("ja_sjis_era", "types"): "H09, H10",  # "円" after the number; Reiwa era dates
    ("zh_big5_roc", "types"): "H09, H10",  # "NT$"; Minguo years
    ("fa_jalali", "types"): "H10, H11",  # Solar Hijri dates; بله / خیر
    ("th_buddhist", "types"): "H10",  # Buddhist-era years
    ("pl_check_marks", "types"): "H11",  # ✓ / ✗ and ✔ / ✘
    ("cs_roman_months", "types"): "H12",  # 15.III.2026
    ("ko_shift_ampm", "types"): "H12",  # 오전 / 오후 before the time
    ("fr_times_h", "types"): "H12",  # 14h30
    ("clinic_mixed_units", "units_1"): "H13",  # "5 ft 7 in" and 5'11" left blank
}
