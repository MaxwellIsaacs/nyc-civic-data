"""
Stage 3: Join datasets & enrich.

Joins PVAD with PLUTO, HPD, ACRIS, abatements, exemptions, and census data.
Resolves unit counts, computes average unit size, and aggregates condos.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from . import config
from .utils import CONDO_UNIT_BLDG_CLASSES, COOP_BLDG_CLASSES, load_nta_crosswalk

logger = logging.getLogger("whopaystaxes.stage3")

INTERMEDIATE = config.INTERMEDIATE_DIR


# Building-level PLUTO fields copied from a condo's billing lot to its unit lots
CONDO_FILL = ["ct2020", "cd", "council_district", "zoning_district"]


def _read_parquet(name: str) -> pd.DataFrame | None:
    """Read an intermediate parquet file, return None if missing."""
    path = INTERMEDIATE / f"{name}.parquet"
    if not path.exists():
        logger.warning(f"[join] Missing intermediate file: {path}")
        return None
    df = pd.read_parquet(path)
    logger.info(f"[join] Loaded {name}: {len(df):,} rows")
    return df


# Co-op classes live in utils. Every other C*/D* code is a rental apartment building
# (C7 is a walk-up rental with stores, not a co-op), except CM (mobile homes/trailer
# parks). RR is "condominium rentals".
RENTAL_CONDO_BLDG_CLASSES = frozenset({"RR"})
NON_APARTMENT_C_D_CLASSES = frozenset({"CM"})


def _property_type(bldg_class: str, condo_no: str) -> str:
    """Map DOF building class to property_type for frontend branching."""
    if not bldg_class or pd.isna(bldg_class):
        return "unknown"

    bc = str(bldg_class).strip().upper()
    prefix = bc[:1] if bc else ""
    code2 = bc[:2] if len(bc) >= 2 else bc

    # Co-ops by explicit building class only. coop_apts from PVAD is NOT used:
    # it is populated on ~90% of all parcels and would swallow rentals.
    if code2 in COOP_BLDG_CLASSES:
        return "coop"
    if code2 in RENTAL_CONDO_BLDG_CLASSES:
        return "rental"

    # Condo: R-class or condo_no present
    if prefix == "R":
        return "condo"
    if condo_no and str(condo_no).strip() not in ("", "0", "nan"):
        return "condo"

    # 1-3 family (Class 1): A, B1-B3, S
    if prefix == "A":
        return "1-3_family"
    if prefix == "B" and code2 in ("B1", "B2", "B3"):
        return "1-3_family"
    if prefix == "S":
        return "1-3_family"

    # Rental: every other C and D apartment class
    if prefix in ("C", "D") and code2 not in NON_APARTMENT_C_D_CLASSES:
        return "rental"

    # Utility (Class 3)
    if prefix == "U":
        return "utility"

    # Everything else is commercial (Class 4)
    return "commercial"


def resolve_units(core: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Residential units per lot and where the number came from."""
    pluto = pd.to_numeric(core["units_res"], errors="coerce")
    hpd = pd.to_numeric(core["hpd_units"], errors="coerce")
    condo = core["condo_no"].fillna("").astype(str).str.strip()
    condo_unit = core["bldg_class"].isin(CONDO_UNIT_BLDG_CLASSES) & ~condo.isin(["", "0"])
    units = pd.Series(np.nan, index=core.index)
    source = pd.Series("unknown", index=core.index)
    for mask, value, name in [(hpd > 0, hpd, "hpd"), (pluto > 0, pluto, "pluto"), (condo_unit, 1, "condo_unit")]:
        units = units.mask(mask, value)
        source = source.mask(mask, name)
    return units, source


def condo_billing_lots(pluto: pd.DataFrame) -> pd.DataFrame:
    """One row per condo billing lot (lots 7501 and up), with the roll's 6-digit condo number.

    The assessment roll carries condo unit lots but not billing lots. PLUTO and HPD do the
    opposite: units, violations and litigation for a condo building sit on the billing lot.
    This table is the bridge. PLUTO's condo number repeats across boroughs; the roll's is
    the borough digit followed by that number, zero-padded to five digits.
    """
    number = pd.to_numeric(pluto["condo_no"], errors="coerce").fillna(0).astype(int)
    keep = pluto["bbl"].str[6:].between("7501", "7599") & (number > 0)
    out = pluto.loc[keep, ["bbl", "units_res", "units_total", "res_area"]].rename(columns={"bbl": "billing_bbl"})
    out.insert(1, "condo_no", out["billing_bbl"].str[0] + number[keep].astype(str).str.zfill(5))
    return out.sort_values("billing_bbl").reset_index(drop=True)


def fill_from_billing_lots(core: pd.DataFrame, pluto: pd.DataFrame) -> pd.DataFrame:
    """Copy location fields from a condo's billing lot to its unit lots, where they are blank.

    A condo can have several billing lots (Parkchester spans many blocks), so take the one
    on the unit's own block and fall back to the condo's first billing lot in PLUTO order.
    """
    fields = ["latitude", "longitude", *CONDO_FILL]
    lots = condo_billing_lots(pluto)[["billing_bbl", "condo_no"]]
    src = pluto[["bbl", *fields]].merge(lots, left_on="bbl", right_on="billing_bbl")
    src = src[src["latitude"].notna()]
    condo = core["condo_no"].fillna("").astype(str).str.strip()
    by_block = src.assign(k=src["condo_no"] + src["bbl"].str[:6]).drop_duplicates("k").set_index("k")
    by_condo = src.drop_duplicates("condo_no").set_index("condo_no")
    for c in fields:
        value = (condo + core["bbl"].str[:6]).map(by_block[c]).fillna(condo.map(by_condo[c]))
        blank = core[c].isna() | (core[c].astype(str).str.strip() == "")
        core[c] = core[c].where(~blank, value)
    return core


def run(fiscal_year: str = config.FISCAL_YEAR):
    """Join all cleaned datasets and enrich."""
    logger.info(f"Stage 3: Join & enrich — {fiscal_year}")

    # Load all cleaned datasets
    pvad = _read_parquet("pvad_clean")
    pluto = _read_parquet("pluto_clean")
    hpd = _read_parquet("hpd_clean")
    acris = _read_parquet("acris_clean")
    abatements = _read_parquet("abatements_clean")
    exemptions = _read_parquet("exemptions_clean")
    acs = _read_parquet("acs_tracts")

    if pvad is None:
        raise RuntimeError("PVAD clean data is required for Stage 3")

    total = len(pvad)

    # === Step 1: Core Property Table Join ===
    core = pvad.copy()

    if pluto is not None:
        core = core.merge(pluto, on="bbl", how="left", suffixes=("", "_pluto"))
        match_pct = core["latitude"].notna().mean() * 100
        logger.info(f"[join] PLUTO match rate (BBL): {match_pct:.1f}%")

        # --- Condo unit backfill ---
        # Condo unit lots don't match PLUTO on BBL: PLUTO has one record per billing lot.
        core = fill_from_billing_lots(core, pluto)
        billing = condo_billing_lots(pluto)
        billing.to_parquet(INTERMEDIATE / "condo_billing_lots.parquet", index=False, engine="pyarrow")
        logger.info(f"[join] Condo billing lots: {len(billing):,}")

        backfill_pct = core["latitude"].notna().mean() * 100
        logger.info(f"[join] After condo backfill: {backfill_pct:.1f}% have lat/lng "
                    f"(+{backfill_pct - match_pct:.1f}pp from condo propagation)")

        # Geocode-cache backfill (built offline by analysis/geocode_missing.py).
        # Fills lat/lng and census tract for properties PLUTO doesn't cover.
        geo_cache_path = config.RAW_DIR / "geocode_cache" / "geocode_cache.parquet"
        if geo_cache_path.exists():
            gc = pd.read_parquet(geo_cache_path).drop_duplicates(subset=["bbl"])
            gc = gc.rename(columns={
                "latitude": "_gc_lat", "longitude": "_gc_lng", "geoid": "_gc_geoid",
            })
            core = core.merge(gc, on="bbl", how="left")
            fill = core["latitude"].isna() & core["_gc_lat"].notna()
            core.loc[fill, "latitude"] = core.loc[fill, "_gc_lat"]
            core.loc[fill, "longitude"] = core.loc[fill, "_gc_lng"]
            # geoid is 11-char state+county+tract; core carries the 6-digit
            # tract here (full geoid is built in the census join below)
            ct_missing = core["ct2020"].isna() | (core["ct2020"].astype(str).str.strip() == "")
            fill_ct = ct_missing & core["_gc_geoid"].notna() & (core["_gc_geoid"].str.len() == 11)
            core.loc[fill_ct, "ct2020"] = core.loc[fill_ct, "_gc_geoid"].str[5:]
            core.drop(columns=["_gc_lat", "_gc_lng", "_gc_geoid"], inplace=True)
            geo_pct = core["latitude"].notna().mean() * 100
            logger.info(f"[join] After geocode-cache backfill: {geo_pct:.1f}% have "
                        f"lat/lng ({fill.sum():,} filled, {fill_ct.sum():,} tracts)")
    else:
        # Add empty PLUTO columns
        for col in ["units_res", "units_total", "res_area", "latitude", "longitude",
                     "ct2020", "nta2020", "condo_no_pluto", "cd", "council_district", "zoning_district"]:
            core[col] = None
        billing = None

    if hpd is not None:
        core = core.merge(hpd, on="bbl", how="left")
        match_pct = core["building_id"].notna().mean() * 100
        logger.info(f"[join] HPD match rate: {match_pct:.1f}%")

    hpd_units = _read_parquet("hpd_units_clean")
    if hpd_units is not None and len(hpd_units) > 0:
        core = core.merge(hpd_units, on="bbl", how="left")
        match_pct = core["hpd_units"].notna().mean() * 100
        logger.info(f"[join] HPD legal-units match rate: {match_pct:.1f}%")
    else:
        core["hpd_units"] = np.nan

    if acris is not None:
        core = core.merge(acris, on="bbl", how="left")
        match_pct = core["sale_price"].notna().mean() * 100
        logger.info(f"[join] ACRIS match rate: {match_pct:.1f}%")

    if abatements is not None:
        core = core.merge(abatements, on="bbl", how="left")
        match_pct = core["total_abatement_amount"].notna().mean() * 100
        logger.info(f"[join] Abatement match rate: {match_pct:.1f}%")

    if exemptions is not None:
        core = core.merge(exemptions, on="bbl", how="left")
        match_pct = core["total_exempt_value"].notna().mean() * 100
        logger.info(f"[join] Exemption match rate: {match_pct:.1f}%")

    # Fill NaN for financial columns
    for col in ["total_abatement_amount", "total_exempt_value", "exemption_421a_value"]:
        if col in core.columns:
            core[col] = core[col].fillna(0)

    for col in ["has_421a", "has_j51", "has_coop_condo_abatement"]:
        if col in core.columns:
            core[col] = core[col].fillna(False)

    logger.info(f"[join] Core table after joins: {len(core):,} rows")

    # === Step 2: Unit Count Resolution ===
    # Priority: manual override > condo apartment lot (always 1) > PLUTO > HPD legal units > unknown
    core["units_resolved"], core["units_source"] = resolve_units(core)

    # Log (but don't auto-resolve) large PLUTO-vs-HPD disagreements on Class 2 —
    # these feed the manual unit_count_overrides worklist.
    both = core["units_res"].fillna(0).gt(0) & core["hpd_units"].fillna(0).gt(0)
    conflict = both & (core["hpd_units"] >= 3 * core["units_res"])
    if conflict.any():
        logger.warning(
            f"[join] {conflict.sum():,} properties where HPD legal units are >=3x "
            f"PLUTO units — candidates for manual unit-count overrides"
        )

    # Manual overrides (curated): data/manual/unit_count_overrides.csv with
    # columns key (bbl=XXXXXXXXXX or condo_no=NNN), correct_units.
    overrides_path = config.MANUAL_DIR / "unit_count_overrides.csv"
    condo_unit_overrides: dict[str, int] = {}
    if overrides_path.exists():
        ov = pd.read_csv(overrides_path, dtype=str)
        ov = ov[ov["correct_units"].fillna("").str.strip() != ""]
        bbl_ov = {}
        for _, r in ov.iterrows():
            key, units = str(r["key"]).strip(), int(float(r["correct_units"]))
            if key.startswith("bbl="):
                bbl_ov[key[4:]] = units
            elif key.startswith("condo_no="):
                condo_unit_overrides[key[9:]] = units
        if bbl_ov:
            mask = core["bbl"].isin(bbl_ov)
            core.loc[mask, "units_resolved"] = core.loc[mask, "bbl"].map(bbl_ov)
            core.loc[mask, "units_source"] = "manual"
        logger.info(
            f"[join] Applied manual unit overrides: {len(bbl_ov)} BBLs, "
            f"{len(condo_unit_overrides)} condo buildings"
        )

    source_dist = core["units_source"].value_counts()
    logger.info(f"[join] Unit source distribution:\n{source_dist.to_string()}")

    # === Step 3: Average Unit Size ===
    core["avg_unit_sqft"] = np.where(
        (core["units_resolved"] > 0) & (core.get("res_area", 0) > 0),
        core["res_area"] / core["units_resolved"],
        np.nan,
    )

    # === Step 4: property_type Derivation ===
    core["property_type"] = core.apply(
        lambda r: _property_type(
            r.get("bldg_class", ""),
            r.get("condo_no", r.get("condo_no_pluto", "")),
        ),
        axis=1,
    )
    type_dist = core["property_type"].value_counts()
    logger.info(f"[join] Property type distribution:\n{type_dist.to_string()}")

    # === Step 5: Census Enrichment ===
    # Join on geoid (state+county+tract) to avoid cross-county tract collisions
    # Borough -> County FIPS mapping
    BORO_TO_COUNTY = {"1": "061", "2": "005", "3": "047", "4": "081", "5": "085"}

    if acs is not None and "ct2020" in core.columns:
        # Build geoid in core from borough + ct2020
        core["ct2020"] = core["ct2020"].fillna("").astype(str)
        core["_county"] = core["borough"].astype(str).map(BORO_TO_COUNTY)
        core["geoid"] = "36" + core["_county"].fillna("") + core["ct2020"]
        # A geoid is only valid at 11 chars (state+county+tract). Properties with
        # no tract would otherwise get a 5-char junk geoid like "36061" that
        # silently fails the census join — blank it instead.
        core.loc[core["geoid"].str.len() != 11, "geoid"] = ""
        core.drop(columns=["_county"], inplace=True)

        # Neighborhood from the tract. PLUTO's export no longer carries an NTA column.
        core["nta2020"] = core["geoid"].map(load_nta_crosswalk(config.NTA_CROSSWALK_PATH)).fillna("")
        logger.info(f"[join] NTA match rate: {(core['nta2020'] != '').mean() * 100:.1f}%")

        # Ensure ACS has geoid
        if "geoid" in acs.columns:
            acs["geoid"] = acs["geoid"].fillna("").astype(str)
            acs_value_cols = ["median_household_income", "median_gross_rent",
                              "pct_renter", "pct_white_nh", "pct_black_nh",
                              "pct_hispanic", "pct_asian_nh"]
            acs_for_join = acs[["geoid"] + [c for c in acs_value_cols if c in acs.columns]]
            core = core.merge(acs_for_join, on="geoid", how="left")
        else:
            # Fallback to ct2020 join (may have duplicates)
            acs["ct2020"] = acs["ct2020"].fillna("").astype(str)
            acs_value_cols = ["median_household_income", "median_gross_rent",
                              "pct_renter", "pct_white_nh", "pct_black_nh",
                              "pct_hispanic", "pct_asian_nh"]
            acs_for_join = acs[["ct2020"] + [c for c in acs_value_cols if c in acs.columns]]
            acs_for_join = acs_for_join.drop_duplicates(subset=["ct2020"], keep="first")
            core = core.merge(acs_for_join, on="ct2020", how="left")

        match_pct = core["median_household_income"].notna().mean() * 100
        logger.info(f"[join] Census match rate: {match_pct:.1f}%")

    # Save core joined
    core_path = INTERMEDIATE / "core_joined.parquet"
    core.to_parquet(core_path, index=False, engine="pyarrow")
    logger.info(f"[join] Wrote core_joined: {len(core):,} rows to {core_path}")

    # === Step 6: Condo Building Aggregation ===
    condo_buildings = aggregate_condo_buildings(core, condo_unit_overrides, billing)
    if condo_buildings is not None:
        condo_path = INTERMEDIATE / "condo_buildings.parquet"
        condo_buildings.to_parquet(condo_path, index=False, engine="pyarrow")
        logger.info(f"[join] Wrote condo_buildings: {len(condo_buildings):,} rows")

    logger.info("Stage 3 complete")


HDFC_OWNER_RE = r"\bH\.?D\.?F\.?C\b|HOUSING\s+DEV\w*\s+FUND"


def aggregate_condo_buildings(
    core: pd.DataFrame,
    condo_unit_overrides: dict[str, int] | None = None,
    billing: pd.DataFrame | None = None,
):
    """Group condo unit lots into whole-building rows keyed by condo_no.

    Shared by run() and by rebuild_from_sqlite.py. Returns None when there is
    no condo_no column or no condo lots.

    total_units is residential units: the larger of PLUTO's count on the billing lots and
    the number of apartment lots. Neither is enough alone. One lot can hold a whole block
    of rentals (605 West 42 Street: 15 lots, 1,166 apartments), and lots also include
    parking, storage and shops. 0 means no known apartments, e.g. an office condo.
    """
    # Resolve condo_no from PVAD or PLUTO
    condo_col = "condo_no"
    if condo_col not in core.columns and "condo_no_pluto" in core.columns:
        condo_col = "condo_no_pluto"

    if condo_col in core.columns:
        condo_mask = core[condo_col].fillna("").astype(str).str.strip()
        condo_mask = (condo_mask != "") & (condo_mask != "0") & (condo_mask != "nan")
        condo_props = core[condo_mask].copy()
        condo_props["condo_no_str"] = condo_props[condo_col].astype(str).str.strip()

        if len(condo_props) > 0:
            condo_props["is_unit_lot"] = condo_props["bldg_class"].isin(CONDO_UNIT_BLDG_CLASSES)
            condo_props["has_hdfc_lot"] = condo_props["owner"].fillna("").str.contains(HDFC_OWNER_RE, case=False, regex=True)

            # Check for multi-address complexes
            addr_per_condo = condo_props.groupby("condo_no_str")["full_address"].nunique()
            multi_addr = addr_per_condo[addr_per_condo > 1]
            if len(multi_addr) > 0:
                logger.info(f"[join] Multi-address condo complexes: {len(multi_addr)}")

            condo_buildings = condo_props.groupby("condo_no_str").agg(
                residential_unit_lots=("is_unit_lot", "sum"),
                total_market_value=("cur_market_total", "sum"),
                total_assessed_value=("cur_actual_assessed", "sum"),
                total_taxable_assessed=("cur_taxable_assessed", "sum"),
                total_exempt_value=("total_exempt_value", "sum"),
                total_abatement_amount=("total_abatement_amount", "sum"),
                address=("full_address", "first"),
                borough=("borough", "first"),
                latitude=("latitude", "first"),
                longitude=("longitude", "first"),
                year_built=("year_built", "first"),
                bldg_class=("bldg_class", "first"),
                has_421a=("has_421a", "any"),
                has_j51=("has_j51", "any"),
                has_hdfc_lot=("has_hdfc_lot", "any"),
                num_lots=("bbl", "count"),
            ).reset_index()
            condo_buildings = condo_buildings.rename(columns={"condo_no_str": "condo_no"})

            unit_lots = condo_buildings["residential_unit_lots"].astype(int)
            pluto_units = pd.Series(0, index=condo_buildings.index)
            if billing is not None and len(billing):
                per_condo = billing.groupby(billing["condo_no"].astype(str))["units_res"].sum()
                pluto_units = condo_buildings["condo_no"].map(per_condo).fillna(0).astype(int)
            condo_buildings["total_units"] = np.maximum(unit_lots, pluto_units)
            condo_buildings["units_source"] = np.select(
                [condo_buildings["total_units"] == 0, pluto_units > unit_lots], ["none", "pluto"], "unit_lots"
            )

            # Manual condo-building unit overrides (curated true unit counts)
            if condo_unit_overrides:
                ov_mask = condo_buildings["condo_no"].isin(condo_unit_overrides)
                condo_buildings.loc[ov_mask, "total_units"] = (
                    condo_buildings.loc[ov_mask, "condo_no"].map(condo_unit_overrides)
                )
                logger.info(
                    f"[join] Applied {ov_mask.sum()} manual condo unit overrides"
                )

            # Try to join building names from manual file
            names_path = config.MANUAL_DIR / "condo_building_names.csv"
            if names_path.exists():
                names = pd.read_csv(names_path, dtype=str)
                # Only take columns we actually need from the names file
                name_cols = [c for c in ["condo_no", "building_name"] if c in names.columns]
                if name_cols:
                    condo_buildings = condo_buildings.merge(
                        names[name_cols], on="condo_no", how="left"
                    )
                    logger.info(f"[join] Joined {names['condo_no'].nunique()} building names")

            return condo_buildings
        else:
            logger.warning("[join] No condo properties found")
    else:
        logger.warning("[join] No condo_no column available")

    return None
