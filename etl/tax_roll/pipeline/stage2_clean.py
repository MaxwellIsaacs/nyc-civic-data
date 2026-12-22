"""
Stage 2: Clean & normalize all datasets.

Reads raw data from Stage 1, normalizes BBLs, cleans fields,
and writes Parquet files to data/intermediate/.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from . import config
from .utils import COOP_BLDG_CLASSES, normalize_bbl, normalize_bble

logger = logging.getLogger("whopaystaxes.stage2")


def _read_csv(path: Path, **kwargs) -> pd.DataFrame:
    """Read CSV (or its .gz copy) and lowercase all column names for consistency."""
    if not path.exists() and path.with_name(path.name + ".gz").exists():
        path = path.with_name(path.name + ".gz")
    df = pd.read_csv(path, dtype=str, low_memory=False, **kwargs)
    df.columns = [c.lower().strip() for c in df.columns]
    return df


def _to_numeric(series: pd.Series, default=0) -> pd.Series:
    """Convert to numeric, filling bad values with default."""
    return pd.to_numeric(series, errors="coerce").fillna(default)


def _write_parquet(df: pd.DataFrame, name: str) -> Path:
    """Write DataFrame to intermediate parquet file."""
    dest = config.INTERMEDIATE_DIR / f"{name}.parquet"
    dest.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(dest, index=False, engine="pyarrow")
    logger.info(f"[{name}] Wrote {len(df):,} rows to {dest}")
    return dest


def clean_zip(zips: pd.Series) -> pd.Series:
    """Five-digit NYC ZIP, or "" (the roll uses 0, 00000 and 12345 as blanks and a few ZIP+4s)."""
    return zips.fillna("").astype(str).str.strip().str.extract(r"^(1[01]\d{3})(?:-\d{4})?$")[0].fillna("")


def clean_pvad(fiscal_year: str) -> pd.DataFrame:
    """
    Clean PVAD: normalize BBL, drop invalid rows, parse addresses.
    Output: bbl, taxclass, cur_actual_assessed, cur_taxable_assessed,
            cur_market_total, cur_exempt_total, owner, bldg_class,
            full_address, zip, borough, units, coop_apts, coop_num,
            year_built, gross_sqft, land_area, num_bldgs, condo_no
    """
    raw_path = config.RAW_DIR / "pvad" / fiscal_year / "pvad.csv"
    logger.info(f"[pvad] Reading {raw_path}")
    df = _read_csv(raw_path)
    initial_count = len(df)
    logger.info(f"[pvad] Raw rows: {initial_count:,}")

    # Exactly one assessment roll (YEAR, PERIOD), pinned in config. Stage 1
    # downloads only that slice; anything else in the file is a hard error,
    # never something to filter around (mixing rolls silently blended FY2023
    # values into an "FY2026" database before).
    year, period = config.PVAD_YEAR, config.PVAD_PERIOD
    year_s = df["year"].astype(str).str.strip()
    period_s = df["period"].astype(str).str.strip()
    counts = df.groupby([year_s, period_s]).size()
    logger.info(f"[pvad] Raw (year, period) row counts:\n{counts.to_string()}")
    off_roll = ~((year_s == year) & (period_s == period))
    if off_roll.any():
        raise ValueError(
            f"PVAD file has {off_roll.sum():,} rows outside roll year={year} period={period}: "
            f"{counts.to_dict()}"
        )
    if len(df) < 900_000:
        raise ValueError(
            f"PVAD roll ({year}, {period}) has only {len(df):,} rows; not a complete citywide roll."
        )

    # Values: FIN* (as published on the final roll) or CUR* (most current).
    # Report how far the two sets have drifted.
    pre = config.PVAD_VALUE_PREFIX
    other = "cur" if pre == "fin" else "fin"
    drift = {}
    for f in config.PVAD_VALUE_FIELDS:
        a, b = f"{pre}{f}", f"{other}{f}"
        if a in df.columns and b in df.columns:
            if f == "taxclass":
                diff = df[a].fillna("").str.strip().str.lower() != df[b].fillna("").str.strip().str.lower()
            else:
                diff = _to_numeric(df[a]) != _to_numeric(df[b])
            drift[f] = int(diff.sum())
    logger.info(f"[pvad] Reading {pre.upper()}* values; rows where {pre.upper()}* != {other.upper()}*: {drift}")
    (config.INTERMEDIATE_DIR).mkdir(parents=True, exist_ok=True)
    (config.INTERMEDIATE_DIR / "pvad_roll_check.json").write_text(json.dumps({
        "year": year, "period": period, "value_prefix": pre, "rows": len(df),
        f"rows_{pre}_ne_{other}": drift,
    }, indent=2) + "\n")
    df = df.rename(columns={f"{pre}{f}": f"v_{f}" for f in config.PVAD_VALUE_FIELDS})

    # Drop rows where taxclass is null
    df = df.dropna(subset=["v_taxclass"])
    logger.info(f"[pvad] After dropping null taxclass: {len(df):,} (dropped {initial_count - len(df):,})")

    # Normalize taxclass to lowercase. Subclasses (1A-1D, 2A-2C, 4A) are kept;
    # they are taxed at their class rate.
    df["v_taxclass"] = df["v_taxclass"].str.strip().str.lower()
    valid_classes = {"1", "1a", "1b", "1c", "1d", "2", "2a", "2b", "2c", "3", "4", "4a"}
    mask = df["v_taxclass"].isin(valid_classes)
    dropped_class = (~mask).sum()
    if dropped_class:
        logger.warning(f"[pvad] Unknown tax classes: {df.loc[~mask, 'v_taxclass'].value_counts().to_dict()}")
    df = df[mask]
    logger.info(f"[pvad] After filtering to valid tax classes: {len(df):,} (dropped {dropped_class:,})")

    for col in ["v_mkttot", "v_acttot", "v_actextot", "v_txbtot", "v_txbextot"]:
        df[col] = _to_numeric(df[col], default=0)

    # Normalize BBL from PARID (which is the BBLE field)
    df["bbl"] = df["parid"].apply(lambda x: normalize_bble(str(x)[:10]))

    # Parse address
    def _make_address(row):
        lo_raw = row.get("housenum_lo", "")
        hi_raw = row.get("housenum_hi", "")
        st_raw = row.get("street_name", "")
        lo = "" if pd.isna(lo_raw) else str(lo_raw).strip()
        hi = "" if pd.isna(hi_raw) else str(hi_raw).strip()
        street = "" if pd.isna(st_raw) else str(st_raw).strip()
        if hi and hi != lo:
            return f"{lo}-{hi} {street}".strip()
        return f"{lo} {street}".strip()

    df["full_address"] = df.apply(_make_address, axis=1)

    # Convert numeric columns
    for col in ["gross_sqft", "land_area"]:
        if col in df.columns:
            df[col] = _to_numeric(df[col], default=0)

    for col in ["units", "coop_apts", "num_bldgs", "yrbuilt"]:
        if col in df.columns:
            df[col] = _to_numeric(df[col], default=0).astype(int)

    # Build output
    out = pd.DataFrame({
        "bbl": df["bbl"],
        "taxclass": df["v_taxclass"],
        "cur_actual_assessed": df["v_acttot"],
        "cur_taxable_assessed": df["v_txbtot"],
        "cur_taxable_exempt": df["v_txbextot"],
        "cur_market_total": df["v_mkttot"],
        "cur_exempt_total": df["v_actextot"],
        "owner": df.get("owner", "").fillna(""),
        "bldg_class": df.get("bldg_class", "").fillna(""),
        "full_address": df["full_address"],
        "zip": clean_zip(df.get("zip_code", pd.Series("", index=df.index))),
        "borough": _to_numeric(df["boro"], default=0).astype(int),
        "units": df.get("units", 0),
        "coop_apts": df.get("coop_apts", 0),
        "coop_num": df.get("coop_num", "").fillna(""),
        "year_built": df.get("yrbuilt", 0),
        "gross_sqft": df.get("gross_sqft", 0),
        "land_area": df.get("land_area", 0),
        "num_bldgs": df.get("num_bldgs", 0),
        "condo_no": df.get("condo_number", "").fillna(""),
    })

    # One row per BBL. A tax lot can carry several assessment records: the
    # base lot (RECTYPE 1, no easement), easement records (A, E, F, ...) and
    # REUC sub-idents (RECTYPE 3, utility equipment). Each record is taxed
    # at its own class rate, and their values add up to DOF's roll totals, so
    # keeping only one record per lot drops ~$9.9B of billable AV. Sum the
    # values, keep billable AV per rate class (stage 4 taxes each at its own
    # rate) and take descriptive fields from the base record.
    out["is_base"] = (df["rectype"].astype(str).str.strip() == "1") & (
        df["easement"].fillna("").astype(str).str.strip() == ""
    )
    out["_bav"] = (out["cur_taxable_assessed"] - out["cur_taxable_exempt"]).clip(lower=0)
    out["_rk"] = out["taxclass"].str[:1]
    for k in ("1", "2", "3", "4"):
        out[f"bav_class{k}"] = out["_bav"].where(out["_rk"] == k, 0.0)
    value_cols = ["cur_actual_assessed", "cur_taxable_assessed", "cur_taxable_exempt",
                  "cur_market_total", "cur_exempt_total",
                  "bav_class1", "bav_class2", "bav_class3", "bav_class4"]
    n_records = len(out)
    sums = out.groupby("bbl", sort=False)[value_cols].sum()
    # Label each lot with the class of its largest billable record; the base
    # record's class when nothing on the lot is billable.
    by_bav = out.sort_values(["bbl", "_bav", "is_base"], ascending=[True, False, False])
    label = by_bav.drop_duplicates("bbl").set_index("bbl")
    label_class = label["taxclass"].where(label["_bav"] > 0)
    rep = out.sort_values(["bbl", "is_base"], ascending=[True, False]).drop_duplicates("bbl").set_index("bbl")
    rep_class = rep["taxclass"]
    attrs = rep.drop(columns=value_cols + ["taxclass", "is_base", "_bav", "_rk"])
    out = attrs.join(sums)
    out["taxclass"] = label_class.reindex(out.index).fillna(rep_class)
    out = out.reset_index()
    logger.info(
        f"[pvad] Collapsed {n_records:,} assessment records to {len(out):,} tax lots "
        f"({n_records - len(out):,} easement/REUC records summed into their lot)"
    )

    # Drop lots with no market value and nothing billable (placeholders such
    # as condo billing lots carry no value on the roll).
    empty = (out["cur_market_total"] <= 0) & (out[[f"bav_class{k}" for k in "1234"]].sum(axis=1) <= 0)
    out = out[~empty]
    logger.info(f"[pvad] Dropped {empty.sum():,} lots with zero market value and zero billable AV")

    bav = {k: out[f"bav_class{k}"].sum() / 1e6 for k in "1234"}
    logger.info(
        f"[pvad] Taxable billable AV by class, {config.FISCAL_YEAR_LABEL} ($M; compare DOF Annual Report Table 4): " + ", ".join(f"{k}: {v:,.1f}" for k, v in bav.items())
    )

    _write_parquet(out, "pvad_clean")
    return out


def clean_pluto(fiscal_year: str) -> pd.DataFrame:
    """
    Clean PLUTO: normalize BBL, drop unmappable rows.
    Output: bbl, units_res, units_total, res_area, com_area, bldg_area,
            latitude, longitude, year_built, condo_no, bldg_class, address,
            zip_code, borough, cd, ct2020, nta2020, cb2020
    """
    raw_path = config.RAW_DIR / "pluto" / fiscal_year / "pluto.csv"
    logger.info(f"[pluto] Reading {raw_path}")
    df = _read_csv(raw_path)
    initial_count = len(df)
    logger.info(f"[pluto] Raw rows: {initial_count:,}")

    # Drop rows where BBL is null
    df = df.dropna(subset=["bbl"])
    logger.info(f"[pluto] After dropping null BBL: {len(df):,}")

    # Normalize BBL
    df["bbl"] = df["bbl"].apply(lambda x: normalize_bble(str(x).split(".")[0]))

    # Convert lat/lng
    df["latitude"] = _to_numeric(df.get("latitude", pd.Series(dtype=str)), default=0)
    df["longitude"] = _to_numeric(df.get("longitude", pd.Series(dtype=str)), default=0)

    # A lot without coordinates still has units, floor area and zoning: keep it, null the point.
    no_geo = (df["latitude"] == 0) | (df["longitude"] == 0)
    df.loc[no_geo, ["latitude", "longitude"]] = float("nan")
    logger.info(f"[pluto] Lots without coordinates (kept, lat/lng null): {no_geo.sum():,}")

    # Convert numeric fields
    for col in ["unitsres", "unitstotal", "resarea", "comarea", "bldgarea"]:
        if col in df.columns:
            df[col] = _to_numeric(df[col], default=0).astype(int)

    df["yearbuilt"] = _to_numeric(df.get("yearbuilt", pd.Series(dtype=str)), default=0).astype(int)

    # Helper to safely get column or empty series
    def _col(name, default=""):
        if name in df.columns:
            return df[name].fillna(default)
        return pd.Series(default, index=df.index)

    # Extract ct2020 from bct2020 (format: borough+tract, e.g. "1000100")
    # Remove the leading borough digit to get just the 6-digit census tract
    ct2020 = _col("bct2020", "")
    if "bct2020" in df.columns:
        ct2020 = df["bct2020"].fillna("").astype(str).str[1:]  # Strip borough prefix

    out = pd.DataFrame({
        "bbl": df["bbl"],
        "units_res": df.get("unitsres", pd.Series(0, index=df.index)),
        "units_total": df.get("unitstotal", pd.Series(0, index=df.index)),
        "res_area": df.get("resarea", pd.Series(0, index=df.index)),
        "com_area": df.get("comarea", pd.Series(0, index=df.index)),
        "bldg_area": df.get("bldgarea", pd.Series(0, index=df.index)),
        "latitude": df["latitude"],
        "longitude": df["longitude"],
        "year_built": df.get("yearbuilt", pd.Series(0, index=df.index)),
        "condo_no": _col("condono"),
        "bldg_class": _col("bldgclass"),
        "address": _col("address"),
        "zip_code": _col("postcode", _col("zipcode")),
        "borough": _col("borough"),
        "cd": _col("community board", _col("cd")),
        "ct2020": ct2020,
        "nta2020": _col("nta2020"),
        "cb2020": _col("bctcb2020", _col("cb2020")),
        "council_district": _col("council district", _col("council")),
        "zoning_district": _col("zonedist1"),
    })

    out = out.drop_duplicates(subset=["bbl"], keep="first")
    _write_parquet(out, "pluto_clean")
    return out


def clean_hpd(fiscal_year: str) -> pd.DataFrame:
    """
    Clean HPD registrations: construct BBL, deduplicate.
    Output: bbl, building_id, registration_id
    """
    raw_path = config.RAW_DIR / "hpd" / fiscal_year / "hpd_registrations.csv"
    logger.info(f"[hpd] Reading {raw_path}")
    df = _read_csv(raw_path)
    initial_count = len(df)
    logger.info(f"[hpd] Raw rows: {initial_count:,}")

    # Construct BBL from BoroID, Block, Lot
    df["bbl"] = df.apply(
        lambda r: normalize_bbl(r["boroid"], r["block"], r["lot"]),
        axis=1,
    )

    # Parse registration date for dedup
    df["last_reg_date"] = pd.to_datetime(
        df["lastregistrationdate"], errors="coerce"
    )

    # Keep most recent active registration per BBL
    df = df.sort_values("last_reg_date", ascending=False)
    df = df.drop_duplicates(subset=["bbl"], keep="first")
    logger.info(f"[hpd] After dedup: {len(df):,} (dropped {initial_count - len(df):,})")

    out = pd.DataFrame({
        "bbl": df["bbl"],
        "building_id": df.get("buildingid", "").fillna(""),
        "registration_id": df.get("registrationid", "").fillna(""),
    })

    _write_parquet(out, "hpd_clean")
    return out


def clean_hpd_buildings(fiscal_year: str) -> pd.DataFrame:
    """
    Clean HPD Buildings (kj4p-ruqc): legal class A unit counts per tax lot.
    Output: bbl, hpd_units (sum of legalclassa across active buildings on the lot)
    """
    raw_path = config.RAW_DIR / "hpd_buildings" / fiscal_year / "hpd_buildings.csv"
    if not raw_path.exists() and not raw_path.with_name(raw_path.name + ".gz").exists():
        logger.warning(f"[hpd_buildings] File not found: {raw_path}, skipping")
        return pd.DataFrame()

    logger.info(f"[hpd_buildings] Reading {raw_path}")
    df = _read_csv(raw_path)
    initial_count = len(df)
    logger.info(f"[hpd_buildings] Raw rows: {initial_count:,}")

    # Only active building records; inactive ones carry stale or zeroed data
    if "recordstatus" in df.columns:
        df = df[df["recordstatus"].str.strip().str.lower() == "active"]
        logger.info(f"[hpd_buildings] Active records: {len(df):,}")

    df["legalclassa"] = _to_numeric(df.get("legalclassa"), default=0)
    df = df[df["legalclassa"] > 0]

    # Drop rows with unusable lot identifiers (some records are all zeros)
    for col in ["boroid", "block", "lot"]:
        df[col] = _to_numeric(df[col], default=0)
    df = df[(df["boroid"].between(1, 5)) & (df["block"] > 0) & (df["lot"] > 0)]
    logger.info(f"[hpd_buildings] With units and valid BBL parts: {len(df):,}")

    df["bbl"] = df.apply(
        lambda r: normalize_bbl(r["boroid"], r["block"], r["lot"]),
        axis=1,
    )

    # A tax lot can hold several buildings; its unit count is their sum
    out = (
        df.groupby("bbl")["legalclassa"].sum().astype(int)
        .rename("hpd_units").reset_index()
    )
    logger.info(f"[hpd_buildings] Output: {len(out):,} lots with legal unit counts")
    _write_parquet(out, "hpd_units_clean")
    return out


def classify_sales(sales: pd.DataFrame, cond1: pd.Series, cond2: pd.Series) -> pd.DataFrame:
    """sale_lot_count, sale_scope and sale_arms_length for clean_acris (see its docstring)."""
    block = sales["bbl"].str[:6]
    lots = sales.groupby([block, sales["sale_price"], sales["sale_date"]])["bbl"].transform("nunique")
    scope = pd.Series("lot", index=sales.index)
    scope[lots > 1] = "multi_lot"
    scope[sales["building_class_at_sale"].isin(COOP_BLDG_CLASSES)] = "coop_unit"
    c1, c2 = (c.fillna("").astype(str).str.strip().str.upper() for c in (cond1, cond2))
    return pd.DataFrame({
        "sale_lot_count": lots.astype(int),
        "sale_scope": scope,
        "sale_arms_length": ((c1 == "A") & c2.isin(["", "A"])).astype(int),
    })


def clean_acris(fiscal_year: str) -> pd.DataFrame:
    """
    Clean DOF rolling sales.

    Writes two tables:
      sales_clean  every sale above $10,000, one row per deed record
      acris_clean  the most recent sale per BBL, for the parcel table
    Columns: bbl, sale_price, sale_date, building_class_at_sale, plus three flags
      sale_lot_count    lots on the same block sold on the same day at the same price.
                        DOF repeats the whole price on every lot of a package sale, so
                        above 1 the price is most likely the package's, not the lot's.
      sale_scope        lot, multi_lot, or coop_unit (one apartment; the BBL is the building)
      sale_arms_length  1 when DOF codes the transfer "Arms Length Transfer" and nothing else
    """
    logger.info("[acris] Reading XLSX files")
    frames = []
    acris_dir = config.RAW_DIR / "acris_sales" / fiscal_year
    for borough_key, filename in config.ACRIS_SALES_BOROUGH_FILES.items():
        path = acris_dir / filename
        df = pd.read_excel(path, dtype=str, engine="openpyxl", header=4)
        df.columns = [c.lower().strip() for c in df.columns]
        frames.append(df)
        logger.info(f"[acris/{borough_key}] Read {len(df):,} rows")

    df = pd.concat(frames, ignore_index=True)
    initial_count = len(df)
    logger.info(f"[acris] Total raw rows: {initial_count:,}")

    # Construct BBL
    df["bbl"] = df.apply(
        lambda r: normalize_bbl(r["borough"], r["block"], r["lot"]),
        axis=1,
    )

    # Parse sale price and filter out nominal transfers (<= $10,000)
    df["sale_price_num"] = _to_numeric(df["sale price"], default=0)
    df = df[df["sale_price_num"] > 10_000]
    logger.info(f"[acris] After filtering sale price > $10k: {len(df):,} (dropped {initial_count - len(df):,})")

    # Parse sale date
    df["sale_date_parsed"] = pd.to_datetime(df["sale date"], errors="coerce")
    df = df.dropna(subset=["sale_date_parsed"])

    # Filter to most recent 24 months
    cutoff = datetime.now() - timedelta(days=730)
    df = df[df["sale_date_parsed"] >= cutoff]
    logger.info(f"[acris] After 24-month filter: {len(df):,}")

    out = pd.DataFrame({
        "bbl": df["bbl"],
        "sale_price": df["sale_price_num"],
        "sale_date": df["sale_date_parsed"].dt.strftime("%Y-%m-%d"),
        "building_class_at_sale": df["building class at time of sale"].fillna("").str.strip().str.upper(),
    })
    out = pd.concat([out, classify_sales(
        out, df["conditionoftransfer_1"], df["conditionoftransfer_2"],
    )], axis=1)
    out = out.sort_values(
        ["sale_date", "sale_price", "bbl", "building_class_at_sale"], ascending=[False, False, True, True]
    )
    _write_parquet(out, "sales_clean")
    logger.info(f"[acris] Sales by scope: {out['sale_scope'].value_counts().to_dict()}; "
                f"arms length {out['sale_arms_length'].sum():,}")

    # Parcel table: most recent sale per BBL
    out = out.drop_duplicates(subset=["bbl"], keep="first")
    logger.info(f"[acris] Most recent per BBL: {len(out):,}")
    _write_parquet(out, "acris_clean")
    return out


def clean_abatements(fiscal_year: str) -> pd.DataFrame:
    """
    Clean abatement detail: normalize BBL, filter to most recent extract, aggregate per BBL.
    Output: bbl, total_abatement_amount, has_j51,
            has_coop_condo_abatement, abatement_types
    421-a is not here: it is an exemption, see clean_exemptions.
    """
    raw_path = config.RAW_DIR / "abatement_detail" / fiscal_year / "abatement_detail.csv"
    logger.info(f"[abatements] Reading {raw_path}")
    df = _read_csv(raw_path)
    initial_count = len(df)
    logger.info(f"[abatements] Raw rows: {initial_count:,}")

    # One fiscal-year snapshot, pinned in config (TAXYR = fiscal year).
    taxyr = df["taxyr"].astype(str).str.strip()
    period = df["period"].astype(str).str.strip()
    counts = df.groupby([taxyr, period]).size()
    logger.info(f"[abatements] (taxyr, period) row counts:\n{counts.to_string()}")
    keep = (taxyr == config.ABATEMENT_TAXYR) & (period == config.ABATEMENT_PERIOD)
    df = df[keep]
    logger.info(
        f"[abatements] Kept taxyr={config.ABATEMENT_TAXYR} period={config.ABATEMENT_PERIOD}: {len(df):,} rows"
    )
    if len(df) == 0:
        raise ValueError("No abatement rows for the configured fiscal year and period")

    # Normalize BBL from PARID
    df["bbl"] = df["parid"].apply(lambda x: normalize_bble(str(x)[:10]))

    # Parse abatement amount
    df["abt_amount"] = _to_numeric(df.get("appliedabt", pd.Series(dtype=str)), default=0)

    # Parse abatement type codes (TCCODE) — text-based codes
    df["tccode_str"] = df.get("tccode", "").fillna("").astype(str).str.strip()

    # Aggregate per BBL
    grouped = df.groupby("bbl").agg(
        total_abatement_amount=("abt_amount", "sum"),
        tccode_list=("tccode_str", lambda x: list(x.unique())),
    ).reset_index()

    # Classify programs using actual DOF TCCODE text values
    def _has_j51(codes):
        return any(c.upper().startswith("J51") for c in codes if c)

    def _has_coop_condo(codes):
        coop_condo = {"COOP", "CONDO", "GCCA"}
        return any(c.upper() in coop_condo for c in codes if c)

    grouped["has_j51"] = grouped["tccode_list"].apply(_has_j51)
    grouped["has_coop_condo_abatement"] = grouped["tccode_list"].apply(_has_coop_condo)
    grouped["abatement_types"] = grouped["tccode_list"].apply(lambda x: ",".join(sorted(set(x))))

    out = grouped[["bbl", "total_abatement_amount", "has_j51",
                    "has_coop_condo_abatement", "abatement_types"]]

    logger.info(f"[abatements] Output: {len(out):,} unique BBLs")
    logger.info(f"[abatements] J-51: {out['has_j51'].sum():,}, "
                f"Co-op/Condo: {out['has_coop_condo_abatement'].sum():,}")
    _write_parquet(out, "abatements_clean")
    return out


def is_421a_code(codes: pd.Series) -> pd.Series:
    """True for DOF 421-a exemption codes, with or without the "-C" construction suffix."""
    return codes.fillna("").str.strip().str.replace(r"-C$", "", regex=True).isin(config.EXEMPTION_CODES_421A)


def clean_exemptions(fiscal_year: str) -> pd.DataFrame:
    """
    Clean exemption detail: normalize BBL, deduplicate, aggregate per BBL.
    Output: bbl, total_exempt_value, exemption_codes, has_421a, exemption_421a_value
    """
    raw_path = config.RAW_DIR / "exemption_detail" / fiscal_year / "exemption_detail.csv"
    logger.info(f"[exemptions] Reading {raw_path}")
    df = _read_csv(raw_path)
    initial_count = len(df)
    logger.info(f"[exemptions] Raw rows: {initial_count:,}")

    # Keep only the configured roll (same YEAR/PERIOD as PVAD).
    keep = (df["year"].astype(str).str.strip() == config.PVAD_YEAR) & (
        df["period"].astype(str).str.strip() == config.PVAD_PERIOD
    )
    df = df[keep]
    logger.info(f"[exemptions] Kept roll {config.PVAD_ROLL}: {len(df):,} rows")

    # Normalize BBL from PARID
    df["bbl"] = df["parid"].apply(lambda x: normalize_bble(str(x)[:10]))

    # Parse exemption amount (current exemption total)
    df["exempt_amount"] = _to_numeric(
        df.get(f"{config.PVAD_VALUE_PREFIX}exmptot", pd.Series(dtype=str)), default=0
    )

    # 421-a: exempt taxable AV under the 421-a codes (see config.EXEMPTION_CODES_421A)
    df["exmp_code"] = df["exmp_code"].str.strip()
    is_421a = is_421a_code(df["exmp_code"])
    df["has_421a"] = is_421a
    df["amount_421a"] = _to_numeric(df[f"{config.PVAD_VALUE_PREFIX}exmptxbl"], default=0).where(is_421a, 0)

    # Aggregate per BBL
    grouped = df.groupby("bbl").agg(
        total_exempt_value=("exempt_amount", "sum"),
        exemption_codes=("exmp_code", lambda x: ",".join(sorted(x.dropna().unique()))),
        has_421a=("has_421a", "any"),
        exemption_421a_value=("amount_421a", "sum"),
    ).reset_index()
    logger.info(f"[exemptions] 421-a: {grouped['has_421a'].sum():,} lots, "
                f"${grouped['exemption_421a_value'].sum() / 1e6:,.1f}M exempt AV")

    logger.info(f"[exemptions] Output: {len(grouped):,} unique BBLs")
    _write_parquet(grouped, "exemptions_clean")
    return grouped


def clean_acs(fiscal_year: str) -> pd.DataFrame:
    """
    Clean ACS census data: compute derived fields per tract.
    Output: ct2020, median_household_income, median_gross_rent, pct_renter,
            pct_white_nh, pct_black_nh, pct_hispanic, pct_asian_nh, nta2020
    """
    raw_path = config.RAW_DIR / "acs" / fiscal_year / "acs_combined.csv"
    if not raw_path.exists() and not raw_path.with_name(raw_path.name + ".gz").exists():
        pinned = config.MANUAL_DIR / "acs_tracts_2019_2023.csv"
        if not pinned.exists():
            logger.warning(f"[acs] File not found: {raw_path}, skipping")
            return pd.DataFrame()
        logger.warning(f"[acs] No download at {raw_path}; using the committed ACS 2019-2023 tract table {pinned.name}")
        out = pd.read_csv(pinned, dtype={"geoid": str, "ct2020": str, "county": str})
        out["nta2020"] = ""
        logger.info(f"[acs] Output: {len(out):,} tracts (pinned)")
        _write_parquet(out, "acs_tracts")
        return out

    logger.info(f"[acs] Reading {raw_path}")
    df = pd.read_csv(raw_path, dtype=str, low_memory=False)
    initial_count = len(df)
    logger.info(f"[acs] Raw rows: {initial_count:,}")

    # The tract field from Census API is the 6-digit census tract code
    # geoid is state+county+tract (11 digits)
    df["ct2020"] = df.get("tract", "").fillna("")

    # Convert numeric columns
    for col in ["median_household_income", "median_gross_rent",
                "total_occupied_units", "renter_occupied_units",
                "total_pop", "white_nh", "black_nh", "asian_nh", "hispanic"]:
        if col in df.columns:
            df[col] = _to_numeric(df[col], default=0)

    # Census API uses large negative sentinels (e.g. -666666666) for suppressed
    # estimates. Null them HERE, before anything joins on these columns —
    # downstream math (rent caps, pct_of_median_rent) must never see them.
    for col in ["median_household_income", "median_gross_rent"]:
        if col in df.columns:
            n_sentinel = (df[col] < 0).sum()
            df.loc[df[col] < 0, col] = float("nan")
            if n_sentinel:
                logger.info(f"[acs] Nulled {n_sentinel} sentinel/negative values in {col}")

    # Compute derived percentages
    df["pct_renter"] = (
        df["renter_occupied_units"] / df["total_occupied_units"].replace(0, float("nan"))
    ).fillna(0)

    total_pop = df["total_pop"].replace(0, float("nan"))
    df["pct_white_nh"] = (df["white_nh"] / total_pop).fillna(0)
    df["pct_black_nh"] = (df["black_nh"] / total_pop).fillna(0)
    df["pct_hispanic"] = (df["hispanic"] / total_pop).fillna(0)
    df["pct_asian_nh"] = (df["asian_nh"] / total_pop).fillna(0)

    # Keep geoid for accurate joining (ct2020 alone has cross-county duplicates)
    out_cols = ["ct2020", "median_household_income", "median_gross_rent",
                "pct_renter", "pct_white_nh", "pct_black_nh", "pct_hispanic",
                "pct_asian_nh"]
    if "geoid" in df.columns:
        out_cols = ["geoid"] + out_cols
    if "county" in df.columns:
        out_cols.append("county")
    out = df[out_cols].copy()

    # NTA2020 mapping happens in Stage 3 (join with PLUTO), leave blank for now
    out["nta2020"] = ""

    logger.info(f"[acs] Output: {len(out):,} tracts")
    _write_parquet(out, "acs_tracts")
    return out


def run(fiscal_year: str = config.FISCAL_YEAR):
    """Clean and normalize all raw datasets."""
    logger.info(f"Stage 2: Clean & normalize — {fiscal_year}")

    clean_pvad(fiscal_year)
    clean_pluto(fiscal_year)
    clean_hpd(fiscal_year)
    clean_hpd_buildings(fiscal_year)
    clean_acris(fiscal_year)
    clean_abatements(fiscal_year)
    clean_exemptions(fiscal_year)
    clean_acs(fiscal_year)

    logger.info("Stage 2 complete — all datasets cleaned")
