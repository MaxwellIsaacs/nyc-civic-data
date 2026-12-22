"""Nothing published may be silently empty. Each check here is a defect that once shipped.

0.1.0rc1 had `has_421a` at 0 and `nta2020` empty on every row, and showed no violations on any condo.
"""
import csv
import os
import re
import sqlite3
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
ROOT = Path(os.environ.get("NYC_CIVIC_ROOT", REPO))
CSVS = sorted((ROOT / "datasets").rglob("*.csv"))

# Lowest acceptable share of rows that are filled and, for numbers, not zero. Set a little under
# the FY2026 build, so a broken join fails and normal year-to-year movement does not.
MIN_FILLED = {
    "full_address": 0.98, "zip": 0.95, "taxclass": 1.0, "bldg_class": 0.99, "owner": 0.95,
    "market_value": 0.95, "assessed_value": 0.95, "taxable_assessed": 0.90, "net_tax": 0.90, "effective_rate": 0.90,
    "units_resolved": 0.85, "year_built": 0.85, "latitude": 0.98, "longitude": 0.98, "ct2020": 0.98, "nta2020": 0.98,
    "community_district": 0.98, "council_district": 0.98, "zoning_district": 0.95,
    "exempt_assessed": 0.30, "exemption_codes": 0.16, "total_abatement_amount": 0.09, "abatement_types": 0.09,
    "condo_no": 0.20, "has_421a": 0.03, "has_j51": 0.005, "sale_price": 0.03,
}


def is_blank(v):
    return v is None or str(v).strip() == "" or re.fullmatch(r"-?0+(\.0+)?", str(v).strip()) is not None


@pytest.mark.parametrize("path", CSVS, ids=lambda p: p.name)
def test_no_csv_column_is_empty_or_all_zero(path):
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows
    dead = [c for c in rows[0] if all(is_blank(r[c]) for r in rows)]
    assert not dead, f"{path.name}: {dead}"


@pytest.fixture(scope="module")
def db():
    path = Path(os.environ.get("NYC_MODULE3_SQLITE", REPO / "module3.sqlite"))
    if not path.exists() or path.stat().st_size < 1024:
        pytest.skip("module3.sqlite not hydrated; run git lfs pull or set NYC_MODULE3_SQLITE")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    yield con
    con.close()


def test_every_parcel_column_is_filled(db):
    cols = [r[1] for r in db.execute("PRAGMA table_info(properties)")]
    assert set(MIN_FILLED) <= set(cols)
    n, *filled = db.execute(
        "SELECT COUNT(*), " + ", ".join(f"SUM({c} IS NOT NULL AND {c} <> '' AND {c} <> 0)" for c in cols) + " FROM properties"
    ).fetchone()
    share = {c: (v or 0) / n for c, v in zip(cols, filled)}
    low = {c: round(share[c], 4) for c in cols if share[c] < MIN_FILLED.get(c, 0.001)}
    assert not low, f"columns emptier than expected: {low}"


def test_every_table_has_rows_and_joins(db):
    for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        assert db.execute(f"SELECT EXISTS (SELECT 1 FROM {t})").fetchone()[0], t
    n, joined = db.execute("SELECT COUNT(*), COUNT(p.bbl) FROM sales s LEFT JOIN properties p USING (bbl)").fetchone()
    assert joined / n > 0.93  # the rest are lots created after the roll, mostly new condo units
    n, joined = db.execute(
        "SELECT COUNT(*), SUM(condo_no IN (SELECT condo_no FROM properties)) FROM condo_billing_lots").fetchone()
    assert joined / n > 0.90
    n, joined = db.execute(
        "SELECT COUNT(*), SUM(ct2020 IN (SELECT ct2020 FROM census_tracts)) FROM properties WHERE ct2020 IS NOT NULL").fetchone()
    assert joined / n > 0.95


def test_bill_check_still_ties_to_dof():
    """Share of lots whose computed tax is within $25 of the bill, per class (etl/tax_roll/check_bills.py)."""
    with open(ROOT / "datasets/tax_and_budget/bill_check.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    for cls, floor in {"1": 0.90, "2": 0.83, "3": 0.99, "4": 0.90}.items():
        lots = {r["outcome"]: int(r["lots"]) for r in rows if r["taxclass"] == cls}
        assert (lots["exact"] + lots["within_25"]) / sum(lots.values()) > floor, cls
