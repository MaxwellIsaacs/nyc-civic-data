"""Release consistency: versions, README headline numbers, crossover tax columns vs the parcel DB."""
import csv
import os
import re
import sqlite3
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
ROOT = Path(os.environ.get("NYC_CIVIC_ROOT", REPO))  # datasets and catalog tree (a refresh bundle in CI)


def test_versions_consistent():
    cff = re.search(r'^version:\s*"([^"]+)"', (REPO / "CITATION.cff").read_text(), re.M).group(1)
    py = re.search(r'^version\s*=\s*"([^"]+)"', (REPO / "pyproject.toml").read_text(), re.M).group(1)
    log = re.search(r"^## (\S+)", (REPO / "CHANGELOG.md").read_text(), re.M).group(1)
    assert cff == py == log


def _db():
    path = Path(os.environ.get("NYC_MODULE3_SQLITE", REPO / "module3.sqlite"))
    if not path.exists() or path.stat().st_size < 1024:
        pytest.skip("module3.sqlite not hydrated; set NYC_MODULE3_SQLITE")
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def test_readme_headline_class_rates():
    conn = _db()
    rates = {}
    for c, nt, mv in conn.execute(
        "SELECT substr(taxclass,1,1), SUM(net_tax), SUM(market_value) FROM properties "
        "WHERE taxable_assessed > 0 AND substr(taxclass,1,1) IN ('1','2') GROUP BY 1"
    ):
        rates[c] = nt / mv
    assert round(rates["1"] * 100, 2) == 0.68
    assert round(rates["2"] * 100, 2) == 3.56
    assert round(rates["2"] / rates["1"], 1) == 5.3
    readme = (REPO / "README.md").read_text()
    assert "**0.68%**" in readme and "**3.56%**" in readme and "about **5.3**" in readme


def test_crossover_tax_columns_come_from_parcel_db():
    conn = _db()
    for name in ("abated_high_violation_buildings.csv", "harassment_abated_buildings.csv"):
        with open(ROOT / "datasets/crossover" / name, newline="") as f:
            rows = list(csv.DictReader(f))
        for r in rows[::10]:
            # A condo row is the whole building, keyed by its billing lot
            where = ("condo_no = (SELECT condo_no FROM condo_billing_lots WHERE billing_bbl=?)"
                     if r["property_type"] == "condo" else "bbl=?")
            nt, mv, ab = conn.execute(
                f"SELECT SUM(net_tax), SUM(market_value), SUM(total_abatement_amount) FROM properties WHERE {where}", (r["bbl"],)
            ).fetchone()
            assert (int(r["net_tax"]), int(r["market_value"]), int(r["total_abatement_amount"])) == (nt, mv, ab), r["bbl"]


def test_condo_violations_are_counted():
    """HPD files condo violations on billing lots. A BBL-only join published zero for every condo."""
    with open(ROOT / "datasets/crossover/abated_high_violation_buildings.csv", newline="") as f:
        assert sum(r["property_type"] == "condo" for r in csv.DictReader(f)) > 50


def test_violation_table_is_split_by_exemption():
    with open(ROOT / "datasets/crossover/violation_load_vs_tax_rate.csv", newline="") as f:
        rows = list(csv.DictReader(f))
    count = {}
    for r in rows:
        key = (r["building_size"], r["exemption_group"])
        count[key] = count.get(key, 0) + int(r["building_count"])
    for size in ("large", "small"):
        assert count[size, "all"] == count[size, "none"] + count[size, "421a"] + count[size, "other"] > 10_000


def test_housing_summary_within_parcel_count():
    conn = _db()
    n = conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
    with open(ROOT / "datasets/housing/borough_housing_summary.csv", newline="") as f:
        assert sum(int(r["matched_buildings"]) for r in csv.DictReader(f)) <= n
