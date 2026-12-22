"""
Stage 5: Generate all outputs.

Produces:
- module3.sqlite (property lookup database)
- albany_drain.json (Module 1)
- condo_index.json (Module 4)
- replay_stats.json (Module 2 interstitial facts)
- lottery_candidates.csv (Module 2 candidate pairs)
- lottery_pairs.json (Module 2, if curated_pairs.csv exists)
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from . import config
from .utils import load_nta_crosswalk

logger = logging.getLogger("whopaystaxes.stage5")

INTERMEDIATE = config.INTERMEDIATE_DIR
OUTPUT = config.OUTPUT_DIR


def _sanitize(obj):
    """Recursively replace NaN/Inf with None for JSON serialization."""
    if isinstance(obj, float) and (np.isnan(obj) or np.isinf(obj)):
        return None
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        if np.isnan(obj) or np.isinf(obj):
            return None
        return float(obj)
    if isinstance(obj, np.bool_):
        return bool(obj)
    return obj


def _tax_rates() -> dict[str, float]:
    return json.loads((config.MANUAL_DIR / "tax_rates.json").read_text())[config.FISCAL_YEAR]


def _borough_name(boro: int) -> str:
    return {1: "Manhattan", 2: "Bronx", 3: "Brooklyn", 4: "Queens", 5: "Staten Island"}.get(
        int(boro), str(boro)
    )


# ── P1.5: SQLite Database ──────────────────────────────────────────────────

def generate_sqlite():
    """Generate output/module3.sqlite with properties, census_tracts, reference_rates."""
    core = pd.read_parquet(INTERMEDIATE / "core_computed.parquet")
    ref_rates = json.loads((INTERMEDIATE / "reference_rates.json").read_text())

    OUTPUT.mkdir(parents=True, exist_ok=True)
    db_path = OUTPUT / "module3.sqlite"
    if db_path.exists():
        db_path.unlink()

    conn = sqlite3.connect(str(db_path))

    # Properties table
    conn.execute("""
        CREATE TABLE properties (
            bbl TEXT PRIMARY KEY,
            full_address TEXT,
            borough INTEGER,
            zip TEXT,
            taxclass TEXT,
            bldg_class TEXT,
            owner TEXT,
            market_value INTEGER,
            assessed_value INTEGER,
            taxable_assessed INTEGER,
            net_tax INTEGER,
            effective_rate REAL,
            units_resolved INTEGER,
            units_source TEXT,
            avg_unit_sqft REAL,
            monthly_tax_per_unit REAL,
            counterfactual_monthly_at_class1 REAL,
            monthly_savings_at_class1 REAL,
            pct_of_median_rent REAL,
            sale_price INTEGER,
            sale_date TEXT,
            has_421a INTEGER,
            has_j51 INTEGER,
            total_abatement_amount INTEGER,
            latitude REAL,
            longitude REAL,
            year_built INTEGER,
            res_area INTEGER,
            condo_no INTEGER,
            property_type TEXT,
            ct2020 TEXT,
            nta2020 TEXT,
            gross_tax INTEGER,
            exempt_assessed INTEGER,
            exemption_codes TEXT,
            exemption_421a_value INTEGER,
            abatement_types TEXT,
            sale_lot_count INTEGER,
            sale_scope TEXT,
            sale_arms_length INTEGER,
            community_district INTEGER,
            council_district INTEGER,
            zoning_district TEXT
        )
    """)

    # Prepare data for insert
    props = core[[
        "bbl", "full_address", "borough", "zip", "taxclass", "bldg_class", "owner",
        "cur_market_total", "cur_actual_assessed", "taxable_assessed", "net_tax",
        "effective_rate", "units_resolved", "units_source", "avg_unit_sqft",
        "monthly_tax_per_unit", "counterfactual_monthly_at_class1",
        "monthly_savings_at_class1", "pct_of_median_rent",
        "gross_tax", "cur_taxable_exempt",
    ]].copy()

    # Add optional columns with safe defaults
    for col, default in [
        ("sale_price", None), ("sale_date", None),
        ("has_421a", False), ("has_j51", False),
        ("total_abatement_amount", 0),
        ("latitude", None), ("longitude", None),
        ("year_built", 0), ("res_area", 0), ("condo_no", 0),
        ("property_type", "unknown"), ("nta2020", ""),
        ("exemption_codes", None), ("exemption_421a_value", 0), ("abatement_types", None),
        ("sale_lot_count", None), ("sale_scope", None), ("sale_arms_length", None),
        ("cd", None), ("council_district", None), ("zoning_district", None),
    ]:
        if col in core.columns:
            props[col] = core[col]
        else:
            props[col] = default

    # Use geoid (11-digit) as ct2020 so it matches census_tracts table.
    # 6-digit ct2020 has cross-county collisions; geoid is unique.
    if "geoid" in core.columns:
        props["ct2020"] = core["geoid"].fillna("")
    elif "ct2020" in core.columns:
        props["ct2020"] = core["ct2020"].fillna("")
    else:
        props["ct2020"] = ""

    # Convert booleans to 0/1
    for col in ["has_421a", "has_j51"]:
        props[col] = props[col].fillna(0).astype(int)

    # condo_no is declared INTEGER but arrives as strings with "" for non-condos,
    # which SQLite stores as TEXT — a mixed-type column where `condo_no = ?`
    # matches only one of the two types. Store real integers, NULL otherwise.
    for col in ["condo_no", "cd", "council_district"]:
        props[col] = pd.to_numeric(props[col], errors="coerce")
    props["zoning_district"] = props["zoning_district"].replace("", None)

    # Convert numeric columns to int where needed
    for col in ["cur_market_total", "cur_actual_assessed", "taxable_assessed",
                "net_tax", "total_abatement_amount", "res_area", "year_built",
                "gross_tax", "cur_taxable_exempt", "exemption_421a_value"]:
        if col in props.columns:
            props[col] = pd.to_numeric(props[col], errors="coerce").fillna(0).round(0).astype(int)

    # Rename columns to match schema
    props = props.rename(columns={
        "cur_market_total": "market_value",
        "cur_actual_assessed": "assessed_value",
        "cur_taxable_exempt": "exempt_assessed",
        "cd": "community_district",
    })

    # Replace NaN with None for SQLite
    props = props.where(props.notna(), None)

    # Insert
    props.to_sql("properties", conn, if_exists="append", index=False)
    row_count = conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
    logger.info(f"[sqlite] Inserted {row_count:,} rows into properties")

    # Census tracts table
    conn.execute("""
        CREATE TABLE census_tracts (
            ct2020 TEXT PRIMARY KEY,
            median_household_income INTEGER,
            median_gross_rent INTEGER,
            pct_renter REAL,
            pct_white_nh REAL,
            pct_black_nh REAL,
            pct_hispanic REAL,
            pct_asian_nh REAL,
            nta2020 TEXT
        )
    """)

    acs_path = INTERMEDIATE / "acs_tracts.parquet"
    if acs_path.exists():
        acs = pd.read_parquet(acs_path)
        # Use geoid as ct2020 for uniqueness if available
        if "geoid" in acs.columns:
            acs["ct2020"] = acs["geoid"]
        acs_cols = ["ct2020", "median_household_income", "median_gross_rent",
                    "pct_renter", "pct_white_nh", "pct_black_nh", "pct_hispanic",
                    "pct_asian_nh", "nta2020"]
        acs_out = acs[[c for c in acs_cols if c in acs.columns]].copy()
        # Replace sentinel values (-666666666) with NULL
        for col in ["median_household_income", "median_gross_rent"]:
            if col in acs_out.columns:
                acs_out.loc[acs_out[col] <= -666_000_000, col] = None
        acs_out["nta2020"] = acs_out["ct2020"].map(load_nta_crosswalk(config.NTA_CROSSWALK_PATH)).fillna("")
        acs_out = acs_out.where(acs_out.notna(), None)
        acs_out.to_sql("census_tracts", conn, if_exists="append", index=False)
        logger.info(f"[sqlite] Inserted {len(acs_out):,} rows into census_tracts")

    # Reference rates table
    conn.execute("""
        CREATE TABLE reference_rates (
            rate_name TEXT PRIMARY KEY,
            rate_value REAL
        )
    """)
    for name, value in ref_rates.items():
        conn.execute("INSERT INTO reference_rates VALUES (?, ?)", (name, value))
    conn.commit()
    logger.info(f"[sqlite] Inserted {len(ref_rates)} reference rates")

    # Every rolling sale above $10,000 (properties.sale_* holds only the latest per lot)
    conn.execute("""
        CREATE TABLE sales (
            bbl TEXT,
            sale_date TEXT,
            sale_price INTEGER,
            building_class_at_sale TEXT,
            sale_lot_count INTEGER,
            sale_scope TEXT,
            sale_arms_length INTEGER
        )
    """)
    sales_path = INTERMEDIATE / "sales_clean.parquet"
    if sales_path.exists():
        sales = pd.read_parquet(sales_path)
        sales["sale_price"] = sales["sale_price"].round(0).astype(int)
        sales.to_sql("sales", conn, if_exists="append", index=False)
        logger.info(f"[sqlite] Inserted {len(sales):,} rows into sales")

    # Bridge from condo billing lots (HPD, PLUTO) to the roll's condo numbers
    conn.execute("""
        CREATE TABLE condo_billing_lots (
            billing_bbl TEXT PRIMARY KEY,
            condo_no INTEGER,
            units_res INTEGER,
            units_total INTEGER,
            res_area INTEGER
        )
    """)
    billing_path = INTERMEDIATE / "condo_billing_lots.parquet"
    if billing_path.exists():
        billing = pd.read_parquet(billing_path)
        billing["condo_no"] = billing["condo_no"].astype(int)
        billing.to_sql("condo_billing_lots", conn, if_exists="append", index=False)
        logger.info(f"[sqlite] Inserted {len(billing):,} rows into condo_billing_lots")

    # What this file is. No timestamp: the same inputs must give the same bytes.
    conn.execute("CREATE TABLE build_info (key TEXT PRIMARY KEY, value TEXT)")
    conn.executemany("INSERT INTO build_info VALUES (?, ?)", [
        ("dataset", "nyc-civic-data module3"),
        ("license", "CC0-1.0"),
        ("fiscal_year", config.FISCAL_YEAR_LABEL),
        ("assessment_roll", f"{config.PVAD_DATASET_ID} year={config.PVAD_YEAR} period={config.PVAD_PERIOD}"),
        ("abatement_snapshot", f"{config.ABATEMENT_DETAIL_DATASET_ID} taxyr={config.ABATEMENT_TAXYR} period={config.ABATEMENT_PERIOD}"),
        ("tax_rates", json.dumps(_tax_rates())),
        ("acs_vintage", "2019-2023"),
    ])

    # Indexes
    conn.execute("CREATE INDEX idx_properties_address ON properties(full_address)")
    conn.execute("CREATE INDEX idx_properties_borough ON properties(borough)")
    conn.execute("CREATE INDEX idx_properties_taxclass ON properties(taxclass)")
    conn.execute("CREATE INDEX idx_properties_latlon ON properties(latitude, longitude)")
    conn.execute("CREATE INDEX idx_properties_ct2020 ON properties(ct2020)")
    conn.execute("CREATE INDEX idx_properties_condo_no ON properties(condo_no)")
    conn.execute("CREATE INDEX idx_sales_bbl ON sales(bbl)")
    conn.execute("CREATE INDEX idx_condo_billing_lots_condo_no ON condo_billing_lots(condo_no)")
    conn.commit()
    logger.info("[sqlite] Created indexes")

    # Verification
    counts = {
        "properties": conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0],
        "with_effective_rate": conn.execute(
            "SELECT COUNT(*) FROM properties WHERE effective_rate IS NOT NULL"
        ).fetchone()[0],
        "census_tracts": conn.execute("SELECT COUNT(*) FROM census_tracts").fetchone()[0],
    }
    # Rollback journal (the default), so the published file is self-contained
    # with no -wal/-shm sidecars.
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    conn.close()

    file_size = db_path.stat().st_size / 1e6
    logger.info(f"[sqlite] Database: {db_path} ({file_size:.1f} MB)")
    logger.info(f"[sqlite] Verification: {counts}")
    return db_path


# ── P1.6: JSON Outputs ─────────────────────────────────────────────────────

def generate_albany_drain_json():
    """Copy and validate albany_drain_numbers.json to output."""
    src = config.MANUAL_DIR / "albany_drain_numbers.json"
    if not src.exists():
        logger.warning("[json] albany_drain_numbers.json not found, skipping")
        return None

    data = json.loads(src.read_text())

    # Validate required fields
    for field in ["fiscal_year", "source", "source_url", "net_transfer"]:
        if not data.get(field):
            logger.warning(f"[json] albany_drain: missing required field '{field}'")

    # Warn about unfilled equivalency cards
    for card in data.get("equivalency_cards", []):
        if card.get("value") is None:
            logger.warning(f"[json] albany_drain: equivalency card '{card.get('label')}' has null value")

    # Strip FILL: notes
    if "note" in data and isinstance(data["note"], str) and "FILL:" in data["note"]:
        del data["note"]

    dest = OUTPUT / "albany_drain.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, indent=2) + "\n")
    logger.info(f"[json] Wrote albany_drain.json")
    return dest


def generate_condo_index_json():
    """Generate condo_index.json from condo_buildings_computed.parquet."""
    condo_path = INTERMEDIATE / "condo_buildings_computed.parquet"
    if not condo_path.exists():
        logger.warning("[json] condo_buildings_computed.parquet not found, skipping")
        return None

    condos = pd.read_parquet(condo_path)
    ref_rates = json.loads((INTERMEDIATE / "reference_rates.json").read_text())

    # Merge manual building names if available
    names_path = config.MANUAL_DIR / "condo_building_names.csv"
    if names_path.exists():
        names = pd.read_csv(names_path, dtype={"building_name": str})
        names["condo_no"] = pd.to_numeric(names["condo_no"], errors="coerce")
        names = names[names["building_name"].notna() & (names["building_name"] != "")]
        if len(names) > 0:
            names = names[["condo_no", "building_name"]].rename(columns={"building_name": "manual_name"})
            condos["condo_no"] = pd.to_numeric(condos["condo_no"], errors="coerce")
            condos = condos.merge(names, on="condo_no", how="left")
            condos["building_name"] = condos["manual_name"].fillna(condos.get("building_name", ""))
            condos.drop(columns=["manual_name"], inplace=True)
            logger.info(f"[json] Merged {len(names)} manual condo building names")

    # Filter: only buildings that (a) have a positive subsidy vs citywide avg,
    # (b) are actually paying some tax (excludes new-construction billing artifacts
    # where market value and billing live on different lots producing $0 actual tax),
    # and (c) have at least MIN_UNITS apartments on their own lots. Many rental towers and
    # office buildings are condos on paper only (Sky, 605 West 42 Street: 15 lots, 1,166
    # rentals, no apartment lots). They are not what a condo index is about.
    MIN_UNITS = 10
    positive = condos[
        (condos["annual_subsidy"] > 0) &
        # >= $1, not > 0: when an abatement equals the whole bill (Brooklyn
        # Bridge Park PILOT lots) gross - abatement leaves float residue of cents.
        (condos["actual_tax"].fillna(0) >= 1) &
        (condos["residential_unit_lots"].fillna(0) >= MIN_UNITS)
    ].copy()
    if len(positive) == 0:
        # Do NOT fall back to negative subsidies with the sign flipped — that would
        # publish overtaxed buildings as "subsidized". An empty index is a data
        # problem to investigate, not something to paper over.
        logger.error("[json] No condo buildings meet subsidy + tax + units criteria; writing empty index")

    # Rank by annual_subsidy descending, take top 200
    positive = positive.sort_values("annual_subsidy", ascending=False).head(200)
    headline_total = float(positive["annual_subsidy"].sum())

    buildings = []
    for rank, (_, row) in enumerate(positive.iterrows(), 1):
        buildings.append({
            "rank": rank,
            "condo_no": int(row.get("condo_no", 0)) if pd.notna(row.get("condo_no")) else 0,
            "building_name": row.get("building_name", None),
            "address": str(row.get("address", "")),
            "borough": _borough_name(row.get("borough", 0)),
            "latitude": float(row["latitude"]) if pd.notna(row.get("latitude")) else None,
            "longitude": float(row["longitude"]) if pd.notna(row.get("longitude")) else None,
            "total_units": int(row.get("total_units", 0)) if pd.notna(row.get("total_units")) else 0,
            "total_market_value": int(row.get("total_market_value", 0)),
            "total_assessed_value": int(row.get("total_assessed_value", 0)),
            "assessment_ratio": float(row.get("assessment_ratio", 0)) if pd.notna(row.get("assessment_ratio")) else None,
            "actual_annual_tax": int(row.get("actual_tax", 0)) if pd.notna(row.get("actual_tax")) else 0,
            "counterfactual_annual_tax": int(row.get("counterfactual_tax", 0)) if pd.notna(row.get("counterfactual_tax")) else 0,
            "annual_subsidy": int(row["annual_subsidy"]),
            "per_unit_subsidy": int(row.get("per_unit_subsidy", 0)) if pd.notna(row.get("per_unit_subsidy")) else 0,
            "units_source": row["units_source"],
            "residential_unit_lots": int(row["residential_unit_lots"]),
            "lot_count": int(row["num_lots"]),
            "has_421a": bool(row["has_421a"]),
            "has_j51": bool(row.get("has_j51", False)),
            "has_hdfc_lot": bool(row["has_hdfc_lot"]),
            "year_built": int(row.get("year_built", 0)) if pd.notna(row.get("year_built")) else None,
            "comparison_neighborhood": None,
            "comparison_per_unit_tax": None,
        })

    output = {
        "generated_date": date.today().isoformat(),
        "fiscal_year": config.FISCAL_YEAR_LABEL,
        "citywide_avg_effective_rate": ref_rates["citywide_avg"],
        "headline_total_subsidy": int(headline_total),
        "buildings": buildings,
    }

    dest = OUTPUT / "condo_index.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(_sanitize(output), indent=2) + "\n")
    logger.info(f"[json] Wrote condo_index.json ({len(buildings)} buildings)")
    return dest


def sale_tax_share(core: pd.DataFrame, property_type: str, min_price: int = 100_000) -> float | None:
    """Median net tax / sale price over arms-length, single-lot sales of taxable class 2 lots.

    Class "2" only: 2a to 2c are small buildings whose assessments are capped.
    """
    if "sale_scope" not in core.columns:
        return None
    s = core[
        (core["property_type"] == property_type) & (core["taxclass"] == "2")
        & (core["sale_scope"] == "lot") & (core["sale_arms_length"] == 1)
        & (core["sale_price"] >= min_price) & (core["taxable_assessed"] > 0)
    ]
    return float((s["net_tax"] / s["sale_price"]).median()) if len(s) >= 100 else None


def generate_replay_stats_json():
    """Generate replay_stats.json with hardcoded + computed stats."""
    core = pd.read_parquet(INTERMEDIATE / "core_computed.parquet")

    stats = []

    # Hardcoded stats
    stats.append({
        "stat": "The NYC property tax class system hasn't been meaningfully reformed since 1981.",
        "source": "NYS Real Property Tax Law, S1981 c.1057",
        "source_url": None,
    })
    # Computed: tax as a share of the sale price, larger rentals vs condos. DOF values
    # condos as if they were rentals, so on DOF's own market value condos look taxed
    # MORE heavily than rentals. The gap only shows against real prices.
    rental, condo = sale_tax_share(core, "rental"), sale_tax_share(core, "condo")
    if rental and condo and rental > condo:
        stats.append({
            "stat": f"Measured against recent sale prices, larger rental buildings pay about {rental:.1%} a year in property tax. Condos pay about {condo:.1%}.",
            "source": f"DOF {config.FISCAL_YEAR_LABEL} assessment roll and DOF rolling sales, median of arms-length single-lot sales, tax class 2",
            "source_url": None,
        })

    # Computed: total collection
    total_tax = core["net_tax"].sum()
    total_tax_b = total_tax / 1e9
    stats.append({
        "stat": f"NYC collects ${total_tax_b:.1f} billion in property taxes annually — more than any other US city.",
        "source": f"DOF Property Valuation and Assessment Data {config.FISCAL_YEAR_LABEL}",
        "source_url": None,
    })

    # Computed: class 1 vs class 2, total tax over total market value of taxable lots.
    # Not a median of class 2 lots: 7 in 10 of those are single condo apartments.
    taxable = core[core["taxable_assessed"] > 0]
    by_class = taxable.groupby("rate_key")[["net_tax", "cur_market_total"]].sum()
    class1, class2 = (by_class.loc[k, "net_tax"] / by_class.loc[k, "cur_market_total"] for k in ("1", "2"))
    stats.append({
        "stat": f"Apartment buildings, co-ops and condos (tax class 2) pay {class2:.2%} of their official market value in property tax. One- to three-family homes (class 1) pay {class1:.2%}, a gap of {class2 / class1:.1f}x.",
        "source": f"DOF {config.FISCAL_YEAR_LABEL} assessment roll, total tax over total market value of taxable property",
        "source_url": None,
    })

    dest = OUTPUT / "replay_stats.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(stats, indent=2) + "\n")
    logger.info(f"[json] Wrote replay_stats.json ({len(stats)} stats)")
    return dest


# ── P1.7: Lottery Pair Candidates ──────────────────────────────────────────

def generate_lottery_candidates():
    """Generate lottery pair candidates from core_computed.parquet."""
    core = pd.read_parquet(INTERMEDIATE / "core_computed.parquet")

    # Filter eligible properties
    eligible = core[
        (core["net_tax"] > 0) &
        (core["effective_rate"].notna()) &
        (core["effective_rate"] > 0) &
        (core["full_address"].notna()) &
        (core["full_address"] != "") &
        (core["latitude"].notna()) &
        (core["longitude"].notna()) &
        (core["cur_market_total"] > 0)
    ].copy()
    logger.info(f"[lottery] Eligible properties: {len(eligible):,}")

    # Bucket by market value in $500K bands
    eligible["mv_bucket"] = (eligible["cur_market_total"] / 500_000).astype(int)

    # Take top 100 per (bucket, taxclass) by market value
    sampled_parts = []
    for (bucket, rkey), group in eligible.groupby(["mv_bucket", "rate_key"]):
        sampled_parts.append(group.nlargest(100, "cur_market_total"))
    sampled = pd.concat(sampled_parts, ignore_index=True)
    logger.info(f"[lottery] Sampled properties for pairing: {len(sampled):,}")

    # Generate pairs across tax classes within same and adjacent buckets
    candidates = []
    buckets = sorted(sampled["mv_bucket"].unique())

    for bucket in buckets:
        # Properties in this bucket and adjacent
        adj_mask = sampled["mv_bucket"].isin([bucket, bucket + 1, bucket - 1])
        pool = sampled[adj_mask]

        # Group by rate_key
        by_class = {k: g for k, g in pool.groupby("rate_key")}

        # Generate pairs between different classes
        classes = list(by_class.keys())
        for i in range(len(classes)):
            for j in range(i + 1, len(classes)):
                cls_a, cls_b = classes[i], classes[j]
                group_a = by_class[cls_a]
                group_b = by_class[cls_b]

                # Limit to top 10 per class to control output size
                for _, a in group_a.head(10).iterrows():
                    for _, b in group_b.head(10).iterrows():
                        # Market value within 15%
                        mv_a, mv_b = a["cur_market_total"], b["cur_market_total"]
                        if min(mv_a, mv_b) / max(mv_a, mv_b) < 0.85:
                            continue
                        # Rate ratio > 2x
                        r_a, r_b = a["effective_rate"], b["effective_rate"]
                        if min(r_a, r_b) <= 0:
                            continue
                        rate_ratio = max(r_a, r_b) / min(r_a, r_b)
                        if rate_ratio < 2.0:
                            continue

                        candidates.append({
                            "bbl_a": a["bbl"],
                            "address_a": a["full_address"],
                            "borough_a": _borough_name(a["borough"]),
                            "building_type_a": a.get("property_type", ""),
                            "taxclass_a": a["taxclass"],
                            "market_value_a": int(mv_a),
                            "effective_rate_a": float(r_a),
                            "net_tax_a": float(a["net_tax"]),
                            "bbl_b": b["bbl"],
                            "address_b": b["full_address"],
                            "borough_b": _borough_name(b["borough"]),
                            "building_type_b": b.get("property_type", ""),
                            "taxclass_b": b["taxclass"],
                            "market_value_b": int(mv_b),
                            "effective_rate_b": float(r_b),
                            "net_tax_b": float(b["net_tax"]),
                            "rate_ratio": float(rate_ratio),
                        })

    if not candidates:
        logger.warning("[lottery] No candidate pairs found")
        return None

    cand_df = pd.DataFrame(candidates)
    cand_df = cand_df.drop_duplicates(subset=["bbl_a", "bbl_b"], keep="first")
    cand_df = cand_df.sort_values("rate_ratio", ascending=False).head(500)
    cand_df.insert(0, "candidate_id", range(1, len(cand_df) + 1))

    cand_path = INTERMEDIATE / "lottery_candidates.csv"
    cand_df.to_csv(cand_path, index=False)
    logger.info(f"[lottery] Generated {len(cand_df):,} candidate pairs")
    logger.info(f"[lottery] Rate ratio: min={cand_df['rate_ratio'].min():.2f}, "
                f"max={cand_df['rate_ratio'].max():.2f}, "
                f"median={cand_df['rate_ratio'].median():.2f}")

    # Summary by tax class combination
    cand_df["class_combo"] = cand_df["taxclass_a"] + " vs " + cand_df["taxclass_b"]
    logger.info(f"[lottery] By class combination:\n{cand_df['class_combo'].value_counts().to_string()}")

    # Top 10 for review
    top10 = cand_df.head(10)[["candidate_id", "address_a", "taxclass_a", "address_b",
                               "taxclass_b", "rate_ratio"]]
    logger.info(f"[lottery] Top 10 candidates:\n{top10.to_string()}")

    return cand_path


def generate_lottery_pairs_json():
    """If curated_pairs.csv exists, generate lottery_pairs.json."""
    curated_path = config.MANUAL_DIR / "curated_pairs.csv"
    if not curated_path.exists():
        logger.info("[lottery] curated_pairs.csv not found — manual curation needed")
        return None

    curated = pd.read_csv(curated_path, dtype=str)
    if len(curated) == 0:
        logger.info("[lottery] curated_pairs.csv is empty — manual curation needed")
        return None

    core = pd.read_parquet(INTERMEDIATE / "core_computed.parquet")
    core_idx = core.set_index("bbl")

    pairs = []
    for _, row in curated.iterrows():
        bbl_a = str(row["bbl_a"]).strip()
        bbl_b = str(row["bbl_b"]).strip()
        pair_id = int(row.get("pair_id", len(pairs) + 1))
        note = row.get("editorial_note", "")

        if bbl_a not in core_idx.index or bbl_b not in core_idx.index:
            logger.warning(f"[lottery] Pair {pair_id}: BBL not found ({bbl_a} or {bbl_b})")
            continue

        def _prop(bbl):
            p = core_idx.loc[bbl]
            return {
                "bbl": bbl,
                "address": str(p.get("full_address", "")),
                "borough": _borough_name(p.get("borough", 0)),
                "neighborhood": "" if pd.isna(p.get("nta2020")) else str(p.get("nta2020")),
                "building_type": str(p.get("property_type", "")),
                "taxclass": str(p.get("taxclass", "")),
                "market_value": int(p.get("cur_market_total", 0)),
                "assessed_value": int(p.get("cur_actual_assessed", 0)),
                "net_tax": int(p.get("net_tax", 0)),
                "effective_rate": float(p.get("effective_rate", 0)),
            }

        prop_a = _prop(bbl_a)
        prop_b = _prop(bbl_b)
        rate_a = prop_a["effective_rate"]
        rate_b = prop_b["effective_rate"]
        rate_ratio = max(rate_a, rate_b) / min(rate_a, rate_b) if min(rate_a, rate_b) > 0 else 0

        pairs.append({
            "pair_id": pair_id,
            "property_a": prop_a,
            "property_b": prop_b,
            "rate_ratio": round(rate_ratio, 2),
            "editorial_note": str(note) if pd.notna(note) else "",
        })

    dest = OUTPUT / "lottery_pairs.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(pairs, indent=2) + "\n")
    logger.info(f"[lottery] Wrote lottery_pairs.json ({len(pairs)} pairs)")
    return dest


# ── Main ────────────────────────────────────────────────────────────────────

def run(fiscal_year: str = config.FISCAL_YEAR):
    """Generate all output files."""
    logger.info(f"Stage 5: Generate outputs — {fiscal_year}")

    generate_sqlite()
    generate_albany_drain_json()
    generate_condo_index_json()
    generate_replay_stats_json()
    generate_lottery_candidates()
    generate_lottery_pairs_json()

    logger.info("Stage 5 complete")
