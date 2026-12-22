#!/usr/bin/env python3
"""Regenerate the stage-5 JSON extracts from a built parcel database.

The five-stage pipeline writes condo_index.json, replay_stats.json and
lottery_pairs.json from intermediate parquet files that are not committed.
This script rebuilds those three files from `module3.sqlite` alone, using the
pipeline's own functions (stage3 condo aggregation, stage4 condo subsidy,
stage5 writers), so the committed extracts can be checked against the
published database.

    pip install .[etl]
    python3 etl/tax_roll/rebuild_from_sqlite.py --sqlite module3.sqlite --out-dir datasets/tax_and_budget

The properties table already holds the stage-4 results (net_tax,
effective_rate, taxable_assessed), so nothing is recomputed per parcel.
Columns the database does not carry (total_exempt_value) are filled with 0;
none of the three outputs read them.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


# config.py reads the fiscal year at import time, so hand it over first.
def _fiscal_year_from_argv(argv: list[str]) -> str | None:
    for i, a in enumerate(argv):
        if a == "--fiscal-year" and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--fiscal-year="):
            return a.split("=", 1)[1]
    return None


_fy = _fiscal_year_from_argv(sys.argv[1:])
if _fy:
    os.environ["NYC_FISCAL_YEAR"] = _fy

from pipeline import stage3_join, stage4_compute, stage5_output  # noqa: E402

REPO_ROOT = HERE.parents[1]
OUTPUTS = ("condo_index.json", "replay_stats.json", "lottery_pairs.json")

# module3.sqlite column -> pipeline intermediate column
RENAME = {
    "market_value": "cur_market_total",
    "assessed_value": "cur_actual_assessed",
    "taxable_assessed": "cur_taxable_assessed",
}


def load_core(sqlite_path: Path) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, float]]:
    con = sqlite3.connect(f"file:{sqlite_path}?mode=ro", uri=True)
    try:
        core = pd.read_sql_query("SELECT * FROM properties", con)
        billing = pd.read_sql_query("SELECT * FROM condo_billing_lots", con)
        ref_rates = dict(con.execute("SELECT rate_name, rate_value FROM reference_rates").fetchall())
    finally:
        con.close()
    core = core.rename(columns=RENAME)
    core["rate_key"] = core["taxclass"].astype(str).map(stage4_compute._taxclass_to_rate_key)
    core["total_exempt_value"] = 0
    # condo_no mixes integers, NULL and '' in SQLite; the pipeline keys condos by string.
    core["condo_no"] = pd.to_numeric(core["condo_no"], errors="coerce").astype("Int64").astype(str).replace("<NA>", "")
    for col in ("has_421a", "has_j51"):
        core[col] = core[col].fillna(0).astype(bool)
    core["taxable_assessed"] = core["cur_taxable_assessed"]
    return core, billing, ref_rates


def rebuild(sqlite_path: Path, out_dir: Path, fiscal_year: str) -> list[Path]:
    core, billing, ref_rates = load_core(sqlite_path)
    tax_rates = stage4_compute._load_tax_rates(fiscal_year)
    condos = stage3_join.aggregate_condo_buildings(core, billing=billing)
    if condos is None:
        raise RuntimeError("no condo buildings found in properties")
    condos = stage4_compute.compute_condo_subsidy(condos, core, ref_rates, tax_rates)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        core.to_parquet(tmp / "core_computed.parquet", index=False, engine="pyarrow")
        condos.to_parquet(tmp / "condo_buildings_computed.parquet", index=False, engine="pyarrow")
        (tmp / "reference_rates.json").write_text(json.dumps(ref_rates, indent=2))
        stage5_output.INTERMEDIATE = tmp
        stage5_output.OUTPUT = tmp / "out"
        stage5_output.generate_condo_index_json()
        stage5_output.generate_replay_stats_json()
        stage5_output.generate_lottery_pairs_json()
        out_dir.mkdir(parents=True, exist_ok=True)
        written = []
        for name in OUTPUTS:
            src = tmp / "out" / name
            if src.exists():
                shutil.copyfile(src, out_dir / name)
                written.append(out_dir / name)
    return written


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--sqlite", type=Path, default=REPO_ROOT / "module3.sqlite")
    ap.add_argument("--out-dir", type=Path, default=REPO_ROOT / "datasets" / "tax_and_budget")
    ap.add_argument("--fiscal-year", default=stage5_output.config.FISCAL_YEAR)
    args = ap.parse_args()
    if not args.sqlite.exists() or args.sqlite.stat().st_size < 1024:
        raise SystemExit(f"{args.sqlite} is missing or an unhydrated Git LFS pointer; run `git lfs pull`")
    for p in rebuild(args.sqlite.resolve(), args.out_dir, args.fiscal_year):
        print(f"wrote {p}")


if __name__ == "__main__":
    main()
