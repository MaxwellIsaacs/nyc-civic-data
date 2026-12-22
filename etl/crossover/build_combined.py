#!/usr/bin/env python3
"""Build the combined tax + housing SQLite database used by build_subsets.py.

Inputs (both opened read-only):
  --tax-db      the parcel database (module3.sqlite or module3.fy2026.sqlite):
                every table is copied verbatim.
  --housing-db  a database with a `wml` table of housing-enforcement counts per BBL
                (the wpt-wml-maps join, snapshot Aug 2026).

Output (--out): a new SQLite file with
  properties, sales, condo_billing_lots, ...   copied from --tax-db
  wml                                          housing facts only, keyed by BBL, restricted to
                                               lots that belong to a building on the roll
  buildings                                    one row per building (see BUILDINGS_SQL)
  building_housing                             wml summed per building
  combined_provenance                          key/value build record (hashes, counts, dates)

Condos: HPD files violations and litigation for a condo building under its billing lot
(lots 7501 and up). The assessment roll has no billing lots, only the unit lots. Joining
on BBL alone therefore dropped every condo violation and showed zero on 234,898 condo
unit lots. `condo_billing_lots` maps the billing lot to the roll's condo number, and all
lots of a condo collapse to one row in `buildings`.

Every tax figure downstream (net tax, market value, effective rate, units,
abatements) therefore comes from the new `properties` table. The housing
table contributes only counts of violations, litigations and harassment
findings, plus ACRIS mortgage facts. Columns the source `wml` carries that are
NOT housing facts or are known-broken are dropped:
  heat_complaints, complaints_311   zero on every row (the 311 join matched nothing)
Rows whose BBL is not a 10-digit borough-block-lot (the source has 2 blank-padded
keys) cannot be joined and are counted as unmatched.

Harassment correction: the source `wml.harassment_findings` counts every HPD litigation
with a non-empty `findingofharassment`, including "No Harassment" outcomes (7,620 counted
in the matched table, against 330 real findings on 320 BBLs). When
etl/crossover/harassment_findings.csv exists (exported from the rml Postgres by
export_rml.py, After Inquest / After Trial only) the column is replaced from it: the
CSV count where present, otherwise 0. Pass --no-harassment-fix to keep the raw source column.

Housing snapshot date: Aug 2026 (file mtime of the source combined.sqlite;
override with --housing-date).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import re
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BBL_RE = re.compile(r"^[1-5][0-9]{9}$")
WML_COLUMNS = [
    ("bbl", "TEXT PRIMARY KEY"),
    ("open_bc", "INTEGER"),
    ("open_c", "INTEGER"),
    ("all_viol", "INTEGER"),
    ("litigations", "INTEGER"),
    ("harassment_findings", "INTEGER"),
    ("max_mortgage", "REAL"),
    ("last_mortgage_date", "TEXT"),
]
COPY_TABLES = ("properties", "census_tracts", "reference_rates", "sales", "condo_billing_lots", "build_info")

# A building is a lot, except that all lots sharing a condo number are one building.
# building_id is the BBL, or "condo:<condo_no>".
# Condo rows: bbl is the billing lot (the lowest one if there are several), taxclass and
# bldg_class come from the lot class with the most market value, units are the larger of
# PLUTO's count and the number of apartment lots, owner is null (many owners).
BUILDINGS_SQL = """
CREATE TABLE buildings AS
WITH lots AS (
    SELECT * FROM properties WHERE condo_no IS NOT NULL
), billing AS (
    SELECT condo_no, MIN(billing_bbl) AS billing_bbl, SUM(COALESCE(units_res, 0)) AS units
    FROM condo_billing_lots GROUP BY condo_no
), class_rank AS (
    SELECT condo_no, taxclass, bldg_class,
           ROW_NUMBER() OVER (PARTITION BY condo_no ORDER BY SUM(market_value) DESC, taxclass, bldg_class) AS rn
    FROM lots GROUP BY condo_no, taxclass, bldg_class
), condo AS (
    SELECT condo_no, MIN(bbl) AS first_bbl, COUNT(*) AS lot_count,
           SUM(units_source = 'condo_unit') AS unit_lots,
           MAX(year_built) AS year_built, SUM(market_value) AS market_value,
           SUM(taxable_assessed) AS taxable_assessed, SUM(net_tax) AS net_tax,
           MAX(has_j51) AS has_j51, MAX(has_421a) AS has_421a,
           SUM(exempt_assessed) AS exempt_assessed,
           SUM(total_abatement_amount) AS total_abatement_amount
    FROM lots GROUP BY condo_no
)
SELECT p.bbl AS building_id, p.bbl, p.full_address, p.borough, p.zip, p.taxclass, p.bldg_class,
       p.property_type, p.owner, p.units_resolved, p.year_built, p.market_value,
       p.taxable_assessed, p.net_tax, p.effective_rate, p.monthly_tax_per_unit, p.has_j51,
       p.has_421a, p.exempt_assessed, p.total_abatement_amount, p.ct2020, p.nta2020,
       1 AS lot_count
FROM properties p WHERE p.condo_no IS NULL
UNION ALL
SELECT 'condo:' || c.condo_no, COALESCE(b.billing_bbl, c.first_bbl), f.full_address, f.borough, f.zip,
       k.taxclass, k.bldg_class, 'condo', NULL,
       NULLIF(MAX(COALESCE(b.units, 0), c.unit_lots), 0), c.year_built, c.market_value,
       c.taxable_assessed, c.net_tax,
       CASE WHEN c.market_value > 0 THEN 1.0 * c.net_tax / c.market_value END, NULL, c.has_j51,
       c.has_421a, c.exempt_assessed, c.total_abatement_amount, f.ct2020, f.nta2020, c.lot_count
FROM condo c
JOIN properties f ON f.bbl = c.first_bbl
JOIN class_rank k ON k.condo_no = c.condo_no AND k.rn = 1
LEFT JOIN billing b ON b.condo_no = c.condo_no
"""


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ro(path: Path) -> str:
    return f"file:{path.resolve()}?mode=ro&immutable=1"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tax-db", type=Path, default=REPO_ROOT / "module3.sqlite")
    ap.add_argument("--housing-db", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--harassment-csv", type=Path, default=REPO_ROOT / "etl" / "crossover" / "harassment_findings.csv")
    ap.add_argument("--no-harassment-fix", action="store_true")
    ap.add_argument("--housing-date", default=None, help="Snapshot label, default: YYYY-MM of the housing file mtime")
    args = ap.parse_args()

    for p in (args.tax_db, args.housing_db):
        if not p.exists() or p.stat().st_size < 1024:
            sys.exit(f"missing or LFS pointer: {p}")
    if args.out.exists():
        args.out.unlink()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    housing_date = args.housing_date or dt.datetime.fromtimestamp(args.housing_db.stat().st_mtime).strftime("%Y-%m")

    out = sqlite3.connect(f"file:{args.out.resolve()}", uri=True)
    out.execute("PRAGMA journal_mode=DELETE")
    out.execute(f"ATTACH DATABASE '{ro(args.tax_db)}' AS tax")
    out.execute(f"ATTACH DATABASE '{ro(args.housing_db)}' AS hs")

    # Copy the tax tables with their original DDL and indexes.
    for name in COPY_TABLES:
        ddl = out.execute("SELECT sql FROM tax.sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
        if not ddl:
            sys.exit(f"{args.tax_db} has no table {name}")
        out.execute(ddl[0])
        out.execute(f"INSERT INTO main.{name} SELECT * FROM tax.{name}")
    for (ddl,) in out.execute("SELECT sql FROM tax.sqlite_master WHERE type='index' AND sql IS NOT NULL").fetchall():
        out.execute(ddl)

    out.execute(BUILDINGS_SQL)
    out.execute("CREATE UNIQUE INDEX idx_buildings_id ON buildings(building_id)")

    # Housing facts only. A row matches a lot on the roll, or a condo's billing lot.
    out.execute("""
        CREATE TEMP TABLE lot_building AS
        SELECT bbl, CASE WHEN condo_no IS NULL THEN bbl ELSE 'condo:' || condo_no END AS building_id
        FROM main.properties
        UNION
        SELECT b.billing_bbl, 'condo:' || b.condo_no FROM main.condo_billing_lots b
        WHERE b.condo_no IN (SELECT condo_no FROM main.properties)
          AND b.billing_bbl NOT IN (SELECT bbl FROM main.properties)
    """)
    out.execute("CREATE UNIQUE INDEX temp.idx_lot_building ON lot_building(bbl)")
    out.execute("CREATE TABLE wml (%s, building_id TEXT)" % ", ".join(f"{c} {t}" for c, t in WML_COLUMNS))
    cols = ", ".join(c for c, _ in WML_COLUMNS)
    out.execute(
        f"INSERT INTO main.wml ({cols}, building_id) SELECT {', '.join('h.' + c for c, _ in WML_COLUMNS)}, l.building_id "
        f"FROM hs.wml h JOIN temp.lot_building l ON l.bbl = h.bbl"
    )

    raw_harass = out.execute("SELECT COALESCE(SUM(harassment_findings),0) FROM main.wml").fetchone()[0]
    harass_fix = "none (raw source column kept)"
    if not args.no_harassment_fix and args.harassment_csv.exists():
        with args.harassment_csv.open(newline="") as f:
            fixes = [(int(r["harassment_findings"]), r["bbl"]) for r in csv.DictReader(f)]
        out.execute("UPDATE main.wml SET harassment_findings = 0")
        out.executemany("UPDATE main.wml SET harassment_findings = ? WHERE bbl = ?", fixes)
        harass_fix = f"{args.harassment_csv.name} ({len(fixes)} BBLs, sha256 {sha256(args.harassment_csv)[:16]})"
    new_harass = out.execute("SELECT COALESCE(SUM(harassment_findings),0) FROM main.wml").fetchone()[0]

    out.execute("""
        CREATE TABLE building_housing AS
        SELECT building_id, SUM(COALESCE(open_bc, 0)) AS open_bc, SUM(COALESCE(open_c, 0)) AS open_c,
               SUM(COALESCE(all_viol, 0)) AS all_viol, SUM(COALESCE(litigations, 0)) AS litigations,
               SUM(COALESCE(harassment_findings, 0)) AS harassment_findings
        FROM main.wml GROUP BY building_id
    """)
    out.execute("CREATE UNIQUE INDEX idx_building_housing_id ON building_housing(building_id)")
    n_buildings = out.execute("SELECT COUNT(*) FROM main.buildings").fetchone()[0]
    n_billing, billing_bc = out.execute(
        "SELECT COUNT(*), COALESCE(SUM(open_bc), 0) FROM main.wml WHERE bbl NOT IN (SELECT bbl FROM main.properties)"
    ).fetchone()
    lost_bc = out.execute(
        "SELECT COALESCE(SUM(open_bc), 0) FROM hs.wml WHERE bbl NOT IN (SELECT bbl FROM main.wml)"
    ).fetchone()[0]

    n_props = out.execute("SELECT COUNT(*) FROM main.properties").fetchone()[0]
    n_wml_src = out.execute("SELECT COUNT(*) FROM hs.wml").fetchone()[0]
    n_wml = out.execute("SELECT COUNT(*) FROM main.wml").fetchone()[0]
    bad_keys = sum(1 for (b,) in out.execute("SELECT bbl FROM hs.wml") if not BBL_RE.match(b or ""))
    wml_unmatched = n_wml_src - n_wml
    props_no_wml = out.execute(
        "SELECT COUNT(*) FROM main.properties WHERE bbl NOT IN (SELECT bbl FROM main.wml)"
    ).fetchone()[0]
    src_cols = [r[1] for r in out.execute("PRAGMA hs.table_info(wml)")]
    dropped = [c for c in src_cols if c not in dict(WML_COLUMNS)]

    prov = {
        "tax_db": args.tax_db.name,
        "tax_db_sha256": sha256(args.tax_db),
        "housing_db": args.housing_db.name,
        "housing_snapshot": housing_date,
        "properties_rows": n_props,
        "wml_source_rows": n_wml_src,
        "wml_rows_matched": n_wml,
        "wml_rows_unmatched": wml_unmatched,
        "wml_rows_matched_via_condo_billing_lot": n_billing,
        "open_bc_recovered_via_condo_billing_lot": billing_bc,
        "open_bc_unmatched": lost_bc,
        "buildings_rows": n_buildings,
        "wml_rows_malformed_bbl": bad_keys,
        "properties_without_wml": props_no_wml,
        "wml_columns_dropped": ",".join(dropped),
        "harassment_correction": harass_fix,
        "harassment_findings_raw_sum": raw_harass,
        "harassment_findings_final_sum": new_harass,
    }
    out.execute("CREATE TABLE combined_provenance (key TEXT PRIMARY KEY, value TEXT)")
    out.executemany("INSERT INTO combined_provenance VALUES (?, ?)", [(k, str(v)) for k, v in prov.items()])
    out.commit()
    out.execute("DETACH DATABASE tax")
    out.execute("DETACH DATABASE hs")
    out.close()

    for k, v in prov.items():
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
