#!/usr/bin/env python3
"""Build the combined tax + housing SQLite database used by build_subsets.py.

Inputs:
  --tax-db      the parcel database (module3.sqlite); every table is copied verbatim
  --hpd-counts  HPD counts per lot from fetch_hpd.py (default: the committed hpd_counts.csv.gz)

Output (--out): a new SQLite file with
  properties, sales, condo_billing_lots, ...   copied from --tax-db
  hpd_counts                                   the HPD rows, each with the building it belongs to
  buildings                                    one row per building (see BUILDINGS_SQL)
  building_housing                             HPD counts per building. Covers every building with at
                                               least one home or any HPD record, so a building without
                                               violations is a real zero and not a missing row
  combined_provenance                          key/value build record (hashes, counts, dates)

Condos: HPD files violations and litigation for a condo building under its billing lot
(lots 7501 and up). The assessment roll has no billing lots, only the unit lots. Joining
on BBL alone would drop every condo violation. `condo_billing_lots` maps the billing lot to
the roll's condo number, and all lots of a condo collapse to one row in `buildings`.

An HPD row is matched on HPD's own borough, block and lot. When that lot is not on the roll
(merged or renumbered since), the feed's geocoded BBL (`alt_bbl`) is tried.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
COUNTS = ("open_bc", "open_c", "all_viol", "litigations", "harassment_findings")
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
    ap.add_argument("--hpd-counts", type=Path, default=REPO_ROOT / "etl" / "crossover" / "hpd_counts.csv.gz")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()

    if not args.tax_db.exists() or args.tax_db.stat().st_size < 1024:
        sys.exit(f"missing or LFS pointer: {args.tax_db}")
    if not args.hpd_counts.exists():
        sys.exit(f"missing {args.hpd_counts}: run etl/crossover/fetch_hpd.py")
    hpd_meta_path = args.hpd_counts.with_name(args.hpd_counts.name.split(".")[0] + ".json")
    hpd_meta = json.loads(hpd_meta_path.read_text()) if hpd_meta_path.exists() else {"feeds": {}}
    if args.out.exists():
        args.out.unlink()
    args.out.parent.mkdir(parents=True, exist_ok=True)

    out = sqlite3.connect(f"file:{args.out.resolve()}", uri=True)
    out.execute("PRAGMA journal_mode=DELETE")
    out.execute(f"ATTACH DATABASE '{ro(args.tax_db)}' AS tax")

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
    out.execute(f"CREATE TABLE hpd_counts (bbl TEXT, alt_bbl TEXT, {', '.join(c + ' INTEGER' for c in COUNTS)}, building_id TEXT)")
    with gzip.open(args.hpd_counts, "rt", newline="") as f:
        out.executemany(
            f"INSERT INTO hpd_counts VALUES (?, ?, {', '.join('?' * len(COUNTS))}, NULL)",
            ((r["bbl"], r["alt_bbl"], *(int(r[c]) for c in COUNTS)) for r in csv.DictReader(f)),
        )
    out.execute("""
        UPDATE hpd_counts SET building_id = COALESCE(
            (SELECT building_id FROM temp.lot_building l WHERE l.bbl = hpd_counts.bbl),
            (SELECT building_id FROM temp.lot_building l WHERE l.bbl = hpd_counts.alt_bbl))
    """)
    sums = ", ".join(f"SUM({c}) AS {c}" for c in COUNTS)
    out.execute(f"CREATE TEMP TABLE hpd_sums AS SELECT building_id, {sums} FROM hpd_counts WHERE building_id IS NOT NULL GROUP BY 1")
    out.execute("CREATE UNIQUE INDEX temp.idx_hpd_sums ON hpd_sums(building_id)")
    out.execute(f"""
        CREATE TABLE building_housing AS
        SELECT b.building_id, {', '.join(f'COALESCE(s.{c}, 0) AS {c}' for c in COUNTS)}
        FROM buildings b LEFT JOIN temp.hpd_sums s USING (building_id)
        WHERE b.units_resolved > 0 OR s.building_id IS NOT NULL
    """)
    out.execute("CREATE UNIQUE INDEX idx_building_housing_id ON building_housing(building_id)")

    def one(sql: str) -> int:
        return out.execute(sql).fetchone()[0] or 0

    prov = {
        "tax_db": args.tax_db.name,
        "tax_db_sha256": sha256(args.tax_db),
        "hpd_counts": args.hpd_counts.name,
        "hpd_counts_sha256": sha256(args.hpd_counts),
        **{f"hpd_{name}_updated": feed["updated"] for name, feed in hpd_meta["feeds"].items()},
        "properties_rows": one("SELECT COUNT(*) FROM properties"),
        "buildings_rows": one("SELECT COUNT(*) FROM buildings"),
        "building_housing_rows": one("SELECT COUNT(*) FROM building_housing"),
        "hpd_rows": one("SELECT COUNT(*) FROM hpd_counts"),
        "hpd_rows_matched": one("SELECT COUNT(building_id) FROM hpd_counts"),
        "open_bc": one("SELECT SUM(open_bc) FROM hpd_counts"),
        "open_bc_matched": one("SELECT SUM(open_bc) FROM building_housing"),
        "open_bc_matched_via_condo_billing_lot": one(
            "SELECT SUM(open_bc) FROM hpd_counts WHERE building_id LIKE 'condo:%' AND bbl NOT IN (SELECT bbl FROM properties)"),
        "harassment_findings": one("SELECT SUM(harassment_findings) FROM hpd_counts"),
        "harassment_findings_matched": one("SELECT SUM(harassment_findings) FROM building_housing"),
    }
    out.execute("CREATE TABLE combined_provenance (key TEXT PRIMARY KEY, value TEXT)")
    out.executemany("INSERT INTO combined_provenance VALUES (?, ?)", [(k, str(v)) for k, v in prov.items()])
    out.commit()
    out.execute("DETACH DATABASE tax")
    out.close()

    for k, v in prov.items():
        print(f"{k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
