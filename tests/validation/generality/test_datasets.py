"""The generator itself: enough datasets of different domains, the same bytes every time, and
expectations that are complete (a value and a cell for every row of every column)."""

from __future__ import annotations

import pytest

from tests.validation.generality.datasets import NAMES, build


def test_there_are_at_least_fifteen_datasets_of_different_domains() -> None:
    domains = {build(name).domain for name in NAMES}
    assert len(NAMES) >= 15 and len(domains) >= 15, (len(NAMES), len(domains))


@pytest.mark.parametrize("name", NAMES)
def test_a_dataset_is_the_same_every_time_and_complete(name: str) -> None:
    one, two = build(name), build(name)
    steady = [(file, content) for file, content in one.files if not file.endswith(".numbers")]  # numbers-parser stamps each save
    assert steady == [(file, content) for file, content in two.files if not file.endswith(".numbers")]
    assert [[col.values for col in t.cols] for t in one.tables] == [[col.values for col in t.cols] for t in two.tables]
    assert one.tables and 0 <= one.main < len(one.tables)
    for table in one.tables:
        assert table.cols
        for col in table.cols:
            assert len(col.texts) == len(col.values) == table.rows, (col.header, len(col.texts), len(col.values))
            assert col.fams, col.header
