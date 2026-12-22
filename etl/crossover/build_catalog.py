#!/usr/bin/env python3
"""Build site/catalog.json: a machine-readable manifest of every committed dataset.

Walks datasets/, records path, format, bytes, sha256, row count and columns for
CSV files, top-level keys for JSON files. Deterministic output, no network.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "datasets"
OUT = ROOT / "site" / "catalog.json"
LICENSE = "CC0-1.0"
SKIP_SUFFIX = {".jpg", ".png", ".md"}
SKIP_NAMES = {".gitkeep", ".gitignore"}
# Free-text caveats attached to catalog entries, keyed by repo-relative path.
HOUSING_NOTE = (
    "Tax columns come from the FY2026 parcel database (module3.sqlite). Housing counts (violations, "
    "litigations, harassment findings) are a one-time Aug 2026 snapshot joined per building, with all lots "
    "of a condo counted as one building (etl/crossover/build_combined.py). Harassment counts are actual findings only (corrected). Class 2 abatement counts omit SCRIE/DRIE. See README caveats."
)
SALES_NOTE = (
    "Arms-length DOF rolling sales of $100,000 or more. Package sales are excluded because DOF repeats the full "
    "price on every lot. Co-op rows are apartment sales; every other row is a lot sale."
)
NOTES = {
    **{f"datasets/sales_benchmarks/{p}": SALES_NOTE
       for p in ("borough_property_type_sales.csv", "nta_recent_sales_summary.csv")},
    **{
        f"datasets/{p}": HOUSING_NOTE
        for p in (
            "housing/borough_housing_summary.csv",
            "crossover/abated_high_violation_buildings.csv",
            "crossover/harassment_abated_buildings.csv",
            "crossover/nta_housing_and_tax.csv",
            "crossover/violation_load_vs_tax_rate.csv",
        )
    },
    "datasets/tax_prep_and_aid/vita_sites.csv": "Historical: NYC Open Data 5kqf-fg3n, rows last updated 2019-07-24 (2019 filing season). Confirm hours and status with providers.",
    "datasets/tax_prep_and_aid/vita_sites.json": "Historical: NYC Open Data 5kqf-fg3n, rows last updated 2019-07-24 (2019 filing season). Confirm hours and status with providers.",
}


def entry(p: Path) -> dict:
    raw = p.read_bytes()
    e = {
        "path": p.relative_to(ROOT).as_posix(),
        "domain": p.relative_to(DATA).parts[0],
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "license": LICENSE,
    }
    note = NOTES.get(e["path"])
    if note:
        e["note"] = note
    if p.suffix == ".csv":
        with open(p, newline="") as f:
            r = csv.reader(f)
            e["columns"] = next(r)
            e["rows"] = sum(1 for _ in r)
    elif p.suffix == ".json":
        j = json.loads(raw)
        e["top_level"] = sorted(j) if isinstance(j, dict) else f"array[{len(j)}]"
    return e


MODULE3 = ROOT / "module3.sqlite"
# Fallback row count of module3.sqlite `properties` when neither --db nor an
# existing catalog says otherwise. Every parcel-level rollup in
# datasets/tax_and_budget/ must sum to the catalog value (tests/test_catalog_and_subsets.py).
MODULE3_PARCELS = 1_145_314

NOTE = (
    "Git LFS, run `git lfs pull`. FY2026 final assessment roll (8y4t-faws year 2026, "
    "period 3) taxed at FY2026 class rates net of exemptions and abatements; billable AV equals "
    "DOF's FY2026 Table 4 by class. Contains DOF's public owner column; `make public-db` writes "
    "an owner-free copy."
)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pointer_text(sha: str, size: int) -> str:
    return f"version https://git-lfs.github.com/spec/v1\noid sha256:{sha}\nsize {size}\n"


def module3_entry(db: Path | None = None) -> dict:
    """Describe the LFS parcel database from --db, its pointer, or the hydrated file."""
    if db is not None:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        parcels = con.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
        con.close()
        return {"parcels": parcels, "bytes": db.stat().st_size, "sha256": file_sha256(db), "note": NOTE}
    raw = MODULE3.read_bytes()[:1024] if MODULE3.exists() else b""
    if raw.startswith(b"version https://git-lfs"):
        fields = dict(line.split(" ", 1) for line in raw.decode().splitlines() if " " in line)
        sha, size = fields["oid"].removeprefix("sha256:"), int(fields["size"])
    else:
        sha, size = file_sha256(MODULE3), MODULE3.stat().st_size
    parcels = MODULE3_PARCELS
    if OUT.exists():
        parcels = json.loads(OUT.read_text()).get("lfs", {}).get("module3.sqlite", {}).get("parcels", parcels)
    return {"parcels": parcels, "bytes": size, "sha256": sha, "note": NOTE}


def main() -> None:
    global ROOT, DATA, OUT, MODULE3
    ap = argparse.ArgumentParser(description="Build site/catalog.json")
    ap.add_argument("--root", type=Path, help="tree holding datasets/, site/ and the module3.sqlite pointer (default: repo)")
    ap.add_argument("--db", type=Path, help="hydrated parcel DB to describe (parcel count, size, sha256)")
    ap.add_argument("--write-pointer", action="store_true", help="with --db, write the LFS pointer to <root>/module3.sqlite")
    args = ap.parse_args()
    if args.root:
        ROOT = args.root.resolve()
        DATA, OUT, MODULE3 = ROOT / "datasets", ROOT / "site" / "catalog.json", ROOT / "module3.sqlite"
    lfs = module3_entry(args.db.resolve() if args.db else None)
    if args.db and args.write_pointer:
        MODULE3.write_text(pointer_text(lfs["sha256"], lfs["bytes"]))
    files = sorted(q for q in DATA.rglob("*") if q.is_file() and q.suffix not in SKIP_SUFFIX and q.name not in SKIP_NAMES)
    cat = {
        "name": "nyc-civic-data",
        "license": LICENSE,
        "lfs": {"module3.sqlite": lfs},
        "datasets": [entry(p) for p in files],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(cat, indent=2) + "\n")
    print(f"wrote {OUT}: {len(files)} datasets")


if __name__ == "__main__":
    main()
