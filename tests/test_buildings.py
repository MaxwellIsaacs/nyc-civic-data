"""etl/crossover/build_combined.py: condo violations sit on billing lots the roll does not carry."""
import sqlite3
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PROPS = {
    "bbl": "TEXT PRIMARY KEY", "full_address": "TEXT", "borough": "INTEGER", "zip": "TEXT", "taxclass": "TEXT",
    "bldg_class": "TEXT", "property_type": "TEXT", "owner": "TEXT", "units_resolved": "INTEGER", "units_source": "TEXT",
    "year_built": "INTEGER", "market_value": "INTEGER", "taxable_assessed": "INTEGER", "net_tax": "INTEGER",
    "effective_rate": "REAL", "monthly_tax_per_unit": "REAL", "has_j51": "INTEGER", "has_421a": "INTEGER",
    "exempt_assessed": "INTEGER", "total_abatement_amount": "INTEGER", "ct2020": "TEXT", "nta2020": "TEXT",
    "condo_no": "INTEGER",
}


def _prop(bbl, condo, cls, units, source, mv, tax):
    return (bbl, "1 X STREET", 1, "10001", "2", cls, "condo" if condo else "rental", "DOE, JANE", units, source, 1990,
            mv, mv, tax, tax / mv, None, 0, 0, 0, 5, "36061000100", "Somewhere", condo)


def _build(tmp_path):
    tax, hs, out = (tmp_path / n for n in ("tax.sqlite", "hs.sqlite", "out.sqlite"))
    con = sqlite3.connect(tax)
    con.execute("CREATE TABLE properties (%s)" % ", ".join(f"{k} {v}" for k, v in PROPS.items()))
    con.executemany(f"INSERT INTO properties VALUES ({','.join('?' * len(PROPS))})", [
        _prop("1000010001", None, "C1", 10, "pluto", 1000, 50),
        _prop("1000021001", 100002, "R4", 1, "condo_unit", 600, 10),
        _prop("1000021002", 100002, "R4", 1, "condo_unit", 400, 30),
    ])
    for ddl in ("census_tracts (ct2020 TEXT)", "reference_rates (rate_name TEXT, rate_value REAL)", "sales (bbl TEXT)",
                "build_info (key TEXT, value TEXT)", "condo_billing_lots (billing_bbl TEXT, condo_no INTEGER, units_res INTEGER)"):
        con.execute(f"CREATE TABLE {ddl}")
    con.executemany("INSERT INTO condo_billing_lots VALUES (?, ?, ?)", [("1000027501", 100002, 40), ("1000097501", 100009, 3)])
    con.commit()
    con.close()
    con = sqlite3.connect(hs)
    con.execute("CREATE TABLE wml (bbl TEXT, open_bc, open_c, all_viol, litigations, harassment_findings, max_mortgage, last_mortgage_date, filler TEXT)")
    con.executemany("INSERT INTO wml VALUES (?, ?, 0, ?, 0, 0, NULL, NULL, ?)", [
        ("1000010001", 3, 4, "x" * 2000), ("1000027501", 25, 90, ""), ("1000021001", 0, 0, ""), ("1000097501", 7, 7, ""),
    ])
    con.commit()
    con.close()
    subprocess.run([sys.executable, "-I", str(REPO / "etl/crossover/build_combined.py"), "--tax-db", str(tax),
                    "--housing-db", str(hs), "--out", str(out), "--no-harassment-fix"], check=True, capture_output=True)
    con = sqlite3.connect(out)
    con.row_factory = sqlite3.Row
    return con


def test_condo_is_one_building_with_its_billing_lot_violations(tmp_path):
    con = _build(tmp_path)
    rows = {r["building_id"]: dict(r) for r in con.execute("SELECT * FROM buildings JOIN building_housing USING (building_id)")}
    assert set(rows) == {"1000010001", "condo:100002"}
    condo = rows["condo:100002"]
    assert (condo["bbl"], condo["open_bc"], condo["all_viol"], condo["lot_count"]) == ("1000027501", 25, 90, 2)
    assert (condo["units_resolved"], condo["market_value"], condo["net_tax"]) == (40, 1000, 40)
    assert condo["effective_rate"] == 0.04
    assert condo["owner"] is None
    assert rows["1000010001"]["open_bc"] == 3


def test_provenance_reports_what_was_recovered_and_lost(tmp_path):
    prov = dict(_build(tmp_path).execute("SELECT key, value FROM combined_provenance").fetchall())
    assert prov["wml_rows_matched_via_condo_billing_lot"] == "1"
    assert prov["open_bc_recovered_via_condo_billing_lot"] == "25"
    assert prov["open_bc_unmatched"] == "7"
