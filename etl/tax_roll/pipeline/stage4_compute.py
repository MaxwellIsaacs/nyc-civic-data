"""
Stage 4: Compute all tax metrics.

Applies tax rates, computes gross/net tax, effective rates,
citywide reference rates, renter pass-through metrics, and condo subsidy gaps.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from . import config

logger = logging.getLogger("whopaystaxes.stage4")

INTERMEDIATE = config.INTERMEDIATE_DIR


def _load_tax_rates(fiscal_year: str) -> dict[str, float]:
    """Load tax rates from manual/tax_rates.json."""
    rates_path = config.MANUAL_DIR / "tax_rates.json"
    if not rates_path.exists():
        raise FileNotFoundError(
            f"Tax rates file not found: {rates_path}\n"
            "Create data/manual/tax_rates.json with format:\n"
            '{"fy2026": {"1": 0.19843, "2": 0.12439, "3": 0.11108, "4": 0.10848}}'
        )
    with open(rates_path) as f:
        all_rates = json.load(f)
    rates = all_rates.get(fiscal_year)
    if rates is None:
        raise ValueError(f"No tax rates found for {fiscal_year} in {rates_path}")
    logger.info(f"[compute] Tax rates for {fiscal_year}: {rates}")
    return {str(k): float(v) for k, v in rates.items()}


def _taxclass_to_rate_key(tc: str) -> str:
    """Map tax class (including subclasses 1A-1D, 2A-2C, 4A) to rate lookup key.

    NYC sets one rate per class; the letter subclasses share their class rate.
    """
    tc = str(tc).strip().lower()
    return tc[:1] if tc[:1] in ("1", "2", "3", "4") else tc


def run(fiscal_year: str = config.FISCAL_YEAR):
    """Compute all tax metrics."""
    logger.info(f"Stage 4: Compute tax metrics — {fiscal_year}")

    # Load data
    core_path = INTERMEDIATE / "core_joined.parquet"
    if not core_path.exists():
        raise FileNotFoundError(f"core_joined.parquet not found at {core_path}")
    core = pd.read_parquet(core_path)
    logger.info(f"[compute] Loaded core_joined: {len(core):,} rows")

    tax_rates = _load_tax_rates(fiscal_year)

    # === Step 1: Gross Tax Computation ===
    # Map each property's taxclass to its rate
    core["rate_key"] = core["taxclass"].apply(_taxclass_to_rate_key)
    core["tax_rate"] = core["rate_key"].map(tax_rates)

    # Properties with unmapped tax class get NaN rate
    unmapped = core["tax_rate"].isna().sum()
    if unmapped > 0:
        logger.warning(f"[compute] {unmapped:,} properties with unmapped tax class")

    # Taxable billable assessed value = taxable AV minus taxable exemptions
    # (PVAD TXBTOT - TXBEXTOT), kept per rate class by stage 2 because one lot
    # can hold records in different classes (easements, REUC sub-idents).
    # Summed over the roll this reproduces DOF's "Assessment Roll" line in the
    # FY2026 Annual Report Table 4 (taxable billable AV, STAR already
    # removed). Fully exempt parcels have TXBEXTOT >= TXBTOT and come out at 0.
    bav_cols = {k: f"bav_class{k}" for k in ("1", "2", "3", "4")}
    core["taxable_assessed"] = sum(core[c].fillna(0) for c in bav_cols.values())
    core["gross_tax"] = sum(core[c].fillna(0) * tax_rates[k] for k, c in bav_cols.items())
    fully_exempt = (core["cur_taxable_assessed"] > 0) & (core["taxable_assessed"] <= 0)
    logger.info(
        f"[compute] Fully exempt lots (taxable exemption >= taxable AV): {fully_exempt.sum():,}; "
        f"partially exempt: {((core['cur_taxable_exempt'] > 0) & ~fully_exempt).sum():,}"
    )

    # Net tax = gross tax minus abatements (credits against the bill), floored at 0.
    core["net_tax"] = (core["gross_tax"] - core["total_abatement_amount"]).clip(lower=0)
    applied = (core["gross_tax"] - core["net_tax"]).sum()
    logger.info(
        f"[compute] Billable AV ${core['taxable_assessed'].sum() / 1e6:,.1f}M, gross tax "
        f"${core['gross_tax'].sum() / 1e6:,.1f}M, abatements on file "
        f"${core['total_abatement_amount'].sum() / 1e6:,.1f}M (applied ${applied / 1e6:,.1f}M), "
        f"net tax ${core['net_tax'].sum() / 1e6:,.1f}M"
    )

    # === Step 2: Effective Tax Rate ===
    core["effective_rate"] = np.where(
        core["cur_market_total"] > 0,
        core["net_tax"] / core["cur_market_total"],
        np.nan,
    )

    # === Step 3: Citywide Reference Rates ===
    ref_rates = {}

    # Citywide average
    total_net = core["net_tax"].sum()
    total_mv = core.loc[core["cur_market_total"] > 0, "cur_market_total"].sum()
    ref_rates["citywide_avg"] = float(total_net / total_mv) if total_mv > 0 else 0

    # Per-class averages
    for cls in ["1", "2", "3", "4"]:
        mask = core["rate_key"] == cls
        cls_net = core.loc[mask, "net_tax"].sum()
        cls_mv = core.loc[mask & (core["cur_market_total"] > 0), "cur_market_total"].sum()
        ref_rates[f"class{cls}_avg"] = float(cls_net / cls_mv) if cls_mv > 0 else 0

    logger.info(f"[compute] Reference rates: {ref_rates}")

    # Save reference rates
    rates_out = config.INTERMEDIATE_DIR / "reference_rates.json"
    with open(rates_out, "w") as f:
        json.dump(ref_rates, f, indent=2)
    logger.info(f"[compute] Wrote reference_rates.json")

    # === Step 4: Renter Pass-Through Metrics ===
    class2_mask = core["rate_key"] == "2"
    has_units = core["units_resolved"].notna() & (core["units_resolved"] > 0)
    # Whole buildings only. A condo apartment lot is one owner's unit, not a rent roll.
    renter_mask = class2_mask & has_units & (core["units_source"] != "condo_unit")

    core["annual_tax_per_unit"] = np.where(
        renter_mask,
        core["net_tax"] / core["units_resolved"],
        np.nan,
    )
    core["monthly_tax_per_unit"] = core["annual_tax_per_unit"] / 12

    # Exclude implausible per-unit figures (> 2× tract median rent, or > $5,000/month
    # where no census data). These come from commercial/mixed buildings with
    # artificially low PLUTO unit counts. Null them out rather than cap: a clipped
    # number is still a wrong number, and anyone recomputing tax ÷ units would get
    # a different figure than the site shows.
    if "median_gross_rent" in core.columns:
        rent_cap = core["median_gross_rent"].fillna(2500) * 2
    else:
        rent_cap = 5000.0
    implausible = core["monthly_tax_per_unit"] > rent_cap
    core.loc[implausible, ["annual_tax_per_unit", "monthly_tax_per_unit"]] = np.nan
    logger.info(
        f"[compute] Nulled per-unit tax for {implausible.sum():,} properties with "
        f"implausible unit counts (monthly figure exceeded 2× tract median rent)"
    )

    # Counterfactual at Class 1 rate
    class1_rate = ref_rates.get("class1_avg", 0)
    core["counterfactual_tax_at_class1"] = np.where(
        renter_mask,
        core["cur_market_total"] * class1_rate,
        np.nan,
    )
    core["counterfactual_monthly_at_class1"] = np.where(
        renter_mask,
        (core["counterfactual_tax_at_class1"] / core["units_resolved"]) / 12,
        np.nan,
    )
    core["monthly_savings_at_class1"] = np.where(
        renter_mask,
        core["monthly_tax_per_unit"] - core["counterfactual_monthly_at_class1"],
        np.nan,
    )

    # Pct of median rent
    if "median_gross_rent" in core.columns:
        core["pct_of_median_rent"] = np.where(
            renter_mask & (core["median_gross_rent"] > 0),
            core["monthly_tax_per_unit"] / core["median_gross_rent"],
            np.nan,
        )
    else:
        core["pct_of_median_rent"] = np.nan

    # === Step 5: Condo Subsidy Gap ===
    condo_path = INTERMEDIATE / "condo_buildings.parquet"
    if condo_path.exists():
        condos = pd.read_parquet(condo_path)
        logger.info(f"[compute] Loaded condo_buildings: {len(condos):,}")

        condos = compute_condo_subsidy(condos, core, ref_rates, tax_rates)

        condo_out = INTERMEDIATE / "condo_buildings_computed.parquet"
        condos.to_parquet(condo_out, index=False, engine="pyarrow")
        logger.info(f"[compute] Wrote condo_buildings_computed: {len(condos):,} rows")
        logger.info(f"[compute] Total condo subsidy: ${condos['annual_subsidy'].sum():,.0f}")
    else:
        logger.warning("[compute] No condo_buildings.parquet found, skipping condo subsidy")

    # === Step 6: Validation Checks ===
    # Distribution sanity
    valid_rates = core["effective_rate"].dropna()
    outlier_high = (valid_rates > 0.10).sum()
    outlier_low = (valid_rates < 0.0001).sum()
    logger.info(
        f"[compute] Effective rate distribution: "
        f"median={valid_rates.median():.4f}, "
        f"mean={valid_rates.mean():.4f}, "
        f"outliers >10%: {outlier_high:,}, <0.01%: {outlier_low:,}"
    )

    # net_tax <= gross_tax constraint
    violations = (core["net_tax"] > core["gross_tax"] + 0.01).sum()
    if violations > 0:
        logger.error(f"[compute] HARD FAIL: {violations:,} properties where net_tax > gross_tax")
        raise ValueError(f"net_tax > gross_tax for {violations} properties")
    logger.info("[compute] Constraint check passed: net_tax <= gross_tax for all properties")

    # Save final core
    core_out = INTERMEDIATE / "core_computed.parquet"
    core.to_parquet(core_out, index=False, engine="pyarrow")
    logger.info(f"[compute] Wrote core_computed: {len(core):,} rows to {core_out}")

    logger.info("Stage 4 complete")


def compute_condo_subsidy(condos: pd.DataFrame, core: pd.DataFrame, ref_rates: dict, tax_rates: dict) -> pd.DataFrame:
    """Attach actual tax, citywide-rate counterfactual and subsidy gap to condo buildings.

    Shared by run() and by rebuild_from_sqlite.py.
    """
    # Need to compute actual_tax per building from core
    # Group net_tax by condo_no
    condo_col = "condo_no"
    if condo_col in core.columns:
        condo_tax = core[core[condo_col].fillna("").astype(str).str.strip().isin(
            condos["condo_no"].astype(str)
        )].groupby(condo_col).agg(
            actual_tax=("net_tax", "sum"),
        ).reset_index()
        condo_tax[condo_col] = condo_tax[condo_col].astype(str)
        condos["condo_no"] = condos["condo_no"].astype(str)
        condos = condos.merge(condo_tax, on="condo_no", how="left")
    else:
        # Estimate from building-level data
        condos["actual_tax"] = condos["total_taxable_assessed"] * tax_rates.get("2", 0)

    citywide_avg = ref_rates["citywide_avg"]
    condos["counterfactual_tax"] = condos["total_market_value"] * citywide_avg
    condos["annual_subsidy"] = condos["counterfactual_tax"] - condos["actual_tax"].fillna(0)
    condos["assessment_ratio"] = np.where(
        condos["total_market_value"] > 0,
        condos["total_assessed_value"] / condos["total_market_value"],
        np.nan,
    )
    condos["per_unit_subsidy"] = np.where(
        condos["total_units"] > 0,
        condos["annual_subsidy"] / condos["total_units"],
        np.nan,
    )
    return condos
