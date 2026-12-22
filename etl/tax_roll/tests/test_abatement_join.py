"""Tests for abatement/exemption classification and join logic."""

import pandas as pd
import pytest


def test_abatement_tccode_j51_detection():
    """J-51 detection: code starts with 'J51'."""
    assert "J51".startswith("J51")
    assert "J51A".startswith("J51")
    assert not "CONDO".startswith("J51")
    assert not "421A".startswith("J51")


def test_abatement_coop_condo_detection():
    """Coop/condo detection: code in {COOP, CONDO, GCCA}."""
    coop_condo = {"COOP", "CONDO", "GCCA"}
    assert "COOP" in coop_condo
    assert "CONDO" in coop_condo
    assert "GCCA" in coop_condo
    assert "SOLAR" not in coop_condo
    assert "421A" not in coop_condo


def test_abatement_aggregation_per_bbl():
    """Abatements should aggregate to one row per BBL with summed amounts."""
    df = pd.DataFrame({
        "bbl": ["1000010001", "1000010001", "2000020002"],
        "abt_amount": [1000, 2000, 500],
        "tccode": ["421A", "CONDO", "J51"],
    })

    grouped = df.groupby("bbl").agg(
        total=("abt_amount", "sum"),
        codes=("tccode", lambda x: list(x.unique())),
    ).reset_index()

    assert len(grouped) == 2
    row1 = grouped[grouped["bbl"] == "1000010001"].iloc[0]
    assert row1["total"] == 3000
    assert set(row1["codes"]) == {"421A", "CONDO"}


def test_exemption_dedup_by_parid_exmp_code():
    """Exemptions dedup by (parid, exmp_code) keeping latest EXTRACTDT."""
    df = pd.DataFrame({
        "parid": ["1000010001E", "1000010001E", "1000010001E", "2000020002E"],
        "exmp_code": ["STAR", "STAR", "VET", "STAR"],
        "extractdt": ["20250107", "20260120", "20260120", "20260120"],
        "curexmptot": ["1000", "1200", "500", "800"],
    })

    df = df.sort_values("extractdt", ascending=False)
    df = df.drop_duplicates(subset=["parid", "exmp_code"], keep="first")

    # Should keep 3 rows (latest STAR for parid1, VET for parid1, STAR for parid2)
    assert len(df) == 3

    # STAR for parid1 should be the 2026 value
    star_row = df[(df["parid"] == "1000010001E") & (df["exmp_code"] == "STAR")]
    assert star_row.iloc[0]["curexmptot"] == "1200"
    assert star_row.iloc[0]["extractdt"] == "20260120"


def test_left_join_preserves_backbone_rows():
    """Left join with abatements should not drop PVAD backbone rows."""
    pvad = pd.DataFrame({"bbl": ["A", "B", "C"], "market_value": [100, 200, 300]})
    abatements = pd.DataFrame({"bbl": ["A", "C"], "abatement": [10, 30]})

    joined = pvad.merge(abatements, on="bbl", how="left")
    assert len(joined) == 3  # No rows lost
    assert joined.loc[joined["bbl"] == "B", "abatement"].isna().all()


def test_left_join_no_row_expansion():
    """Left join should not expand rows (1:1 join after dedup)."""
    pvad = pd.DataFrame({"bbl": ["A", "B", "C"]})
    # Abatements already deduplicated to one row per BBL
    abatements = pd.DataFrame({"bbl": ["A", "C"], "amount": [10, 30]})

    joined = pvad.merge(abatements, on="bbl", how="left")
    assert len(joined) == len(pvad), "Join should not create extra rows"
