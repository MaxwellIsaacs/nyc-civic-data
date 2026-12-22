"""etl/crossover/build_combined.py: condo violations sit on billing lots the roll does not carry."""
import gzip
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
    tax, hpd, out = (tmp_path / n for n in ("tax.sqlite", "hpd_counts.csv.gz", "out.sqlite"))
    con = sqlite3.connect(tax)
    con.execute("CREATE TABLE properties (%s)" % ", ".join(f"{k} {v}" for k, v in PROPS.items()))
    con.executemany(f"INSERT INTO properties VALUES ({','.join('?' * len(PROPS))})", [
        _prop("1000010001", None, "C1", 10, "pluto", 1000, 50),
        _prop("1000030001", None, "C1", 6, "pluto", 1000, 50),
        _prop("1000040001", None, "V0", 0, "pluto", 1000, 50),
        _prop("1000021001", 100002, "R4", 1, "condo_unit", 600, 10),
        _prop("1000021002", 100002, "R4", 1, "condo_unit", 400, 30),
    ])
    for ddl in ("census_tracts (ct2020 TEXT)", "reference_rates (rate_name TEXT, rate_value REAL)", "sales (bbl TEXT)",
                "build_info (key TEXT, value TEXT)", "condo_billing_lots (billing_bbl TEXT, condo_no INTEGER, units_res INTEGER)"):
        con.execute(f"CREATE TABLE {ddl}")
    con.executemany("INSERT INTO condo_billing_lots VALUES (?, ?, ?)", [("1000027501", 100002, 40), ("1000097501", 100009, 3)])
    con.commit()
    con.close()
    with gzip.open(hpd, "wt") as f:
        f.write("bbl,alt_bbl,open_bc,open_c,all_viol,litigations,harassment_findings\n"
                "1000010001,,3,0,4,0,0\n"          # a lot on the roll
                "1000019999,1000010001,2,0,2,1,0\n"  # HPD's lot is gone, the geocoded one is on the roll
                "1000027501,,25,5,90,0,1\n"        # a condo's billing lot
                "1000097501,,7,0,7,0,0\n")          # a condo that is not on the roll
    subprocess.run([sys.executable, "-I", str(REPO / "etl/crossover/build_combined.py"), "--tax-db", str(tax),
                    "--hpd-counts", str(hpd), "--out", str(out)], check=True, capture_output=True)
    con = sqlite3.connect(out)
    con.row_factory = sqlite3.Row
    return con


def test_condo_is_one_building_with_its_billing_lot_violations(tmp_path):
    con = _build(tmp_path)
    rows = {r["building_id"]: dict(r) for r in con.execute("SELECT * FROM buildings JOIN building_housing USING (building_id)")}
    assert set(rows) == {"1000010001", "1000030001", "condo:100002"}  # the vacant lot has no homes and no record
    condo = rows["condo:100002"]
    assert (condo["bbl"], condo["open_bc"], condo["all_viol"], condo["lot_count"]) == ("1000027501", 25, 90, 2)
    assert (condo["units_resolved"], condo["market_value"], condo["net_tax"]) == (40, 1000, 40)
    assert condo["effective_rate"] == 0.04
    assert condo["owner"] is None
    assert (rows["1000010001"]["open_bc"], rows["1000010001"]["litigations"]) == (5, 1)
    assert rows["1000030001"]["open_bc"] == 0


def test_provenance_reports_what_was_recovered_and_lost(tmp_path):
    prov = dict(_build(tmp_path).execute("SELECT key, value FROM combined_provenance").fetchall())
    assert (prov["hpd_rows"], prov["hpd_rows_matched"]) == ("4", "3")
    assert (prov["open_bc"], prov["open_bc_matched"]) == ("37", "30")
    assert prov["open_bc_matched_via_condo_billing_lot"] == "25"


def test_hpd_keys_and_totals():
    sys.path.insert(0, str(REPO / "etl/crossover"))
    from fetch_hpd import merge
    v = {"open_bc": "2", "open_c": "1", "all_viol": "9"}
    got = merge({
        "violations": [{"boroid": "3", "block": "12", "lot": "7", "bbl": "3000120007", **v},
                       {"boroid": "1", "block": "0", "lot": "0", "bbl": "1003410070", **v},
                       {"boroid": "3", "block": "12", "lot": "7", "bbl": "0", **v}],
        "litigations": [{"boroid": "3", "block": "12", "lot": "7", "bbl": "", "litigations": "4", "harassment_findings": "1"}],
    })
    assert set(got) == {("3000120007", ""), ("", "1003410070")}
    assert got["3000120007", ""] == {"open_bc": 4, "open_c": 2, "all_viol": 18, "litigations": 4, "harassment_findings": 1}
