"""Failures of the blind battery, each a finding of .build/generality-blind.md (Gnn).

KNOWN[(dataset, stage)] = "Gnn" (or several, "G03, G06"): the test is marked
xfail(strict=True, reason=...); a fix that makes it pass turns the run red until its line goes.
Datasets wide_3000 and thin_3m are in test_heavy.py.
"""

KNOWN: dict[tuple[str, str], str] = {
    # G01 (code pages) and G02 (the header repeated inside the data) fixed by agent readers (wave 16)
    # G03-G07 (dates, digits and words of other scripts and languages) fixed by agent scripts (wave 16, SPEC 48)
    # G09 (Parquet maps in script.py), G10 (code runs of wide tables), G11 (script.py memory) fixed by agent memory (wave 16)
}
