"""One name spelled several ways, names that are probably the same, and placeholder words
(SPEC 6, kinds spellings and blank_words)."""

from __future__ import annotations

import time

from tests.verification.checks.test_checks_kit import (
    apply_fix,
    cur,  # noqa: F401 - fixture
    find,
    ids,
    make,
    make_from,
    run,
    scalar,
    shown,
    well_formed,
)

SITES = {"load_id": "VARCHAR", "site": "VARCHAR", "units": "BIGINT"}


def _table(cur, counts: dict[str | None, int], name: str = "loads") -> None:
    """A table whose site column holds each given spelling on that many rows; every row has 2 units."""
    labels = [label for label, times in counts.items() for _ in range(times)]
    make(cur, name, SITES, [(f"L{i:04d}", label, 2) for i, label in enumerate(labels)])


# ---------------------------------------------------------------- the same name, written differently


def test_capitals_punctuation_accents_spaces_and_word_order_are_one_name(cur):
    spellings = {"Reno, NV": 40, "Reno NV": 6, "RENO NV": 3, "NV Reno": 2, "Réno-NV": 1, "Dallas TX": 30, "Memphis TN": 20}
    _table(cur, spellings)
    result = run(cur, "loads")
    check = find(result, "spellings:site")
    assert check["level"] == "amber" and check["rows"] == 12 and check["columns"] == ["site"]
    assert check["title"] == 'site: 5 spellings of "Reno, NV"'
    assert check["says"] == '"Reno, NV" 40, "Reno NV" 6, "RENO NV" 3, "NV Reno" 2 and "Réno-NV" 1'
    assert check["impact"] == {"measure": "units", "share": round(12 / 102, 6), "text": "12% of units"}
    assert check["examples"][0] == '"Reno NV" -> "Reno, NV"'
    assert shown(cur, "loads", check) == 12
    fix = check["fixes"][0]
    assert fix["label"] == "Merge spellings" and len(check["fixes"]) == 1
    assert fix["step"] == {
        "op": "map_values",
        "params": {"col": "site", "map": {name: "Reno, NV" for name in ("Reno NV", "RENO NV", "NV Reno", "Réno-NV")}},
    }
    assert fix["assumption"] == "Merged 4 spellings in site into the commonest spelling (12 cells changed)"
    well_formed(cur, "loads", result)
    apply_fix(cur, "loads", check)
    assert dict(cur.execute("SELECT site, count(*) FROM loads GROUP BY 1").fetchall()) == {
        "Reno, NV": 52,
        "Dallas TX": 30,
        "Memphis TN": 20,
    }
    assert not ids(run(cur, "loads"), "spellings")


def test_several_names_with_variants_are_one_check_with_one_map(cur):
    _table(cur, {"Reno NV": 40, "reno nv": 4, "Dallas TX": 30, "DALLAS TX": 3, "Dallas, TX": 2, "Memphis TN": 20})
    check = find(run(cur, "loads"), "spellings:site")
    assert check["title"] == "site: 2 values spelled several ways"
    assert check["says"].startswith('"Reno NV" 40 and "reno nv" 4; "Dallas TX" 30, ')
    assert check["fixes"][-1]["step"]["params"]["map"] == {
        "reno nv": "Reno NV",
        "DALLAS TX": "Dallas TX",
        "Dallas, TX": "Dallas TX",
    }
    assert check["rows"] == 9


def test_spellings_that_differ_only_in_spaces_offer_to_tidy_the_spaces_first(cur):
    _table(cur, {"Reno NV": 40, "Reno  NV": 3, " Reno NV": 2, "Reno NV ": 1, "Dallas TX": 30})
    check = find(run(cur, "loads"), "spellings:site")
    assert [fix["label"] for fix in check["fixes"]] == ["Remove extra spaces", "Merge spellings"]
    assert check["fixes"][0]["step"] == {"op": "text", "params": {"cols": ["site"], "fn": "clean"}}
    assert check["fixes"][0]["assumption"] == "Removed extra spaces in site (6 cells changed)"
    apply_fix(cur, "loads", check)
    assert scalar(cur, "SELECT count(DISTINCT site) FROM loads") == 2
    assert not ids(run(cur, "loads"), "spellings")


def test_names_whose_digits_differ_are_never_the_same(cur):
    _table(cur, {"DC 1": 50, "DC 2": 5, "DC 11": 3, "DC 12": 2, "Store 7": 40, "Store 17": 4, "Gate 3A": 30, "Gate 3B": 3})
    assert not ids(run(cur, "loads"), "spellings")


# ---------------------------------------------------------------- probably the same name


def test_a_typing_slip_is_reported_apart_and_worded_as_a_guess(cur):
    _table(cur, {"Kestrel Logistics": 60, "Kestrel Logisitcs": 4, "KESTREL LOGISTICS": 5, "Summit Parcel": 40})
    result = run(cur, "loads")
    same, close = find(result, "spellings:site"), find(result, "spellings:site:close")
    assert same["fixes"][-1]["step"]["params"]["map"] == {"KESTREL LOGISTICS": "Kestrel Logistics"}
    assert close["level"] == "amber" and close["rows"] == 4
    assert close["title"] == 'site: "Kestrel Logisitcs" is probably "Kestrel Logistics"'
    assert close["says"] == "4 rows vs 65"
    assert close["fixes"][0]["label"] == 'Merge into "Kestrel Logistics"'
    assert close["fixes"][0]["step"] == {
        "op": "map_values",
        "params": {"col": "site", "map": {"Kestrel Logisitcs": "Kestrel Logistics"}},
    }
    assert close["fixes"][0]["assumption"] == 'Treated "Kestrel Logisitcs" as "Kestrel Logistics" in site (4 rows)'
    well_formed(cur, "loads", result)
    apply_fix(cur, "loads", close)
    assert ids(run(cur, "loads"), "spellings") == ["spellings:site"]


def test_a_short_name_found_in_exactly_one_longer_name_is_probably_that_name(cur):
    _table(cur, {"Reno NV": 50, "RENO": 3, "Dallas TX": 30})
    close = find(run(cur, "loads"), "spellings:site:close")
    assert close["fixes"][0]["step"]["params"]["map"] == {"RENO": "Reno NV"} and close["rows"] == 3
    apply_fix(cur, "loads", close)
    assert not ids(run(cur, "loads"), "spellings")
    _table(cur, {"Reno NV": 50, "Reno CA": 40, "RENO": 3})
    assert not ids(run(cur, "loads"), "spellings"), "RENO could be either Reno: no guess"


def test_different_names_that_look_alike_are_left_alone(cur):
    names = {"Warehouse North": 50, "Warehouse South": 5, "Plan A": 50, "Plan B": 5, "Dallas TX": 50, "Dallas TN": 4}
    names |= {"Fifiqua Solren": 60, "Fimiqua Vasolren": 5}  # a letter here, two letters there: another name
    _table(cur, {**names, "Phase One": 50, "Phase Two": 6, "Jonathon Smith": 20, "Jonathan Smith": 18})
    assert not ids(run(cur, "loads"), "spellings"), "one is not rare next to the other, or they differ by a word"


def test_a_column_with_nearly_2000_names_is_compared_quickly_and_finds_the_one_slip(cur):
    first = ["Ada", "Bruno", "Chloe", "Dmitri", "Elif", "Farid", "Greta", "Hiro", "Ines", "Jamal", "Keiko", "Lars", "Mona",
             "Nuno", "Olga", "Pablo", "Quinn", "Rosa", "Sven", "Tara", "Umar", "Vera", "Wim", "Xena", "Yusuf", "Zoe",
             "Anouk", "Bashir", "Cosima", "Darius", "Esther", "Fabian", "Gwen", "Hakon", "Ilse", "Jorge", "Katja", "Leon"]  # fmt: skip
    last = ["Abbott", "Brandt", "Castillo", "Dubois", "Eriksen", "Fontaine", "Grimaldi", "Hoffmann", "Ivanov", "Jansen",
            "Kowalski", "Lindqvist", "Moreau", "Nakamura", "Okafor", "Petrov", "Quintero", "Rossi", "Schmidt", "Tanaka",
            "Ulloa", "Vasquez", "Weber", "Xu", "Yamamoto", "Zielinski", "Achebe", "Bianchi", "Cohen", "Demir",
            "Engel", "Farouk", "Garcia", "Haddad", "Iyer", "Joshi", "Khan", "Lopez", "Mbeki", "Novak",
            "Ortiz", "Popov", "Reyes", "Silva", "Torres", "Usman", "Varga", "Wong", "Young", "Zhang"]  # fmt: skip
    people = [f"{a} {b}" for a in first for b in last]
    assert len(people) == 1900
    cur.execute("CREATE TABLE people AS SELECT unnest(?::VARCHAR[]) AS name", [people])
    make_from(
        cur,
        "visits",
        "SELECT name AS customer, 1 AS units FROM people, range(3) UNION ALL "
        "SELECT 'Kestrel Logistics', 1 FROM range(60) UNION ALL SELECT 'Kestrel Logisitcs', 1 FROM range(4)",
    )
    started = time.perf_counter()
    result = run(cur, "visits")
    assert time.perf_counter() - started < 1.0
    assert ids(result, "spellings") == ["spellings:customer:close"]
    assert find(result, "spellings:customer:close")["fixes"][0]["step"]["params"]["map"] == {
        "Kestrel Logisitcs": "Kestrel Logistics"
    }


def test_several_slips_are_one_check(cur):
    names = {"Kestrel Logistics": 60, "Kestrel Logisitcs": 4, "Summit Parcel": 50, "Sumit Parcel": 2, "Summit Parcell": 1}
    _table(cur, {**names, "Ironwood Freight": 40, "Ironwood Frieght": 3, "BlueLine Express": 30, "Blue Line Express": 2})
    close = find(run(cur, "loads"), "spellings:site:close")
    assert close["title"] == "site: 5 probable misspellings" and close["rows"] == 12
    assert close["fixes"][0]["step"]["params"]["map"] == {
        "Kestrel Logisitcs": "Kestrel Logistics",
        "Ironwood Frieght": "Ironwood Freight",
        "Blue Line Express": "BlueLine Express",
        "Sumit Parcel": "Summit Parcel",
        "Summit Parcell": "Summit Parcel",
    }
    assert close["says"].endswith("; and 2 more")
    apply_fix(cur, "loads", close)
    assert not ids(run(cur, "loads"), "spellings")


def test_columns_that_identify_rows_and_columns_with_too_many_names_are_not_compared(cur):
    make(cur, "t", {"code": "VARCHAR", "n": "BIGINT"}, [(f"AB-{1000 + i}", i % 5) for i in range(200)])
    assert not ids(run(cur, "t"), "spellings")
    many = (  # every customer on three rows, one of them in capitals
        "SELECT CASE WHEN i % 3 = 0 THEN upper(name) ELSE name END AS customer, 1 AS units "
        "FROM (SELECT i, 'Customer ' || lpad(CAST(i // 3 AS VARCHAR), 5, '0') AS name FROM range({n}) r(i))"
    )
    make_from(cur, "few", many.format(n=3 * 800))
    assert ids(run(cur, "few"), "spellings") == ["spellings:customer"]
    make_from(cur, "lots", many.format(n=3 * 1100))
    assert scalar(cur, "SELECT count(DISTINCT customer) FROM lots") > 2000
    assert not ids(run(cur, "lots"), "spellings"), "beyond 2,000 different values a column is not a list of names"


# ---------------------------------------------------------------- placeholder words


def test_placeholder_words_in_a_text_column_are_a_note_with_a_fix(cur):
    _table(cur, {"Reno NV": 40, "Dallas TX": 30, "N/A": 3, "n/a": 1, "-": 2, "none": 1, "?": 1, None: 2})
    result = run(cur, "loads")
    check = find(result, "blank_words:site")
    assert check["level"] == "note" and check["rows"] == 8 and check["columns"] == ["site"]
    assert check["says"].startswith('"N/A" x3, "-" x2, ') and check["says"].endswith(": counted as a value, not as blank")
    assert shown(cur, "loads", check) == 8
    assert check["fixes"][0]["step"] == {
        "op": "map_values",
        "params": {"col": "site", "map": {"N/A": "", "-": "", "?": "", "n/a": "", "none": ""}},
    }
    assert not ids(result, "spellings"), "N/A and n/a are placeholders, not two spellings of a name"
    assert result["checks"][-1]["level"] == "note"
    well_formed(cur, "loads", result)
    apply_fix(cur, "loads", check)
    assert scalar(cur, "SELECT count(*) FROM loads WHERE site IS NULL") == 10
    assert not ids(run(cur, "loads"), "blank_words")


def test_names_that_only_contain_a_placeholder_word_are_names(cur):
    _table(cur, {"None Inc": 10, "NA Logistics": 10, "-5": 10, "N/A Freight": 10, "Null Island": 10})
    assert not ids(run(cur, "loads"), "blank_words")
