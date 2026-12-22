"""Spot check tests: verify pipeline output against known structural invariants.

These tests require intermediate/output data from a completed pipeline run.
They validate the shape and consistency of the data, not specific property values
(which change yearly).
"""

import json
from functools import lru_cache
from pathlib import Path

import pytest

from pipeline import config

# Follows NYC_TAX_ROLL_WORKDIR, like the pipeline.
INTERMEDIATE = config.INTERMEDIATE_DIR
OUTPUT = config.OUTPUT_DIR


# ── Helpers ──────────────────────────────────────────────────────────────────

@lru_cache(maxsize=1)  # core_computed is over 1 GB in memory; load it once
def _require_parquet(name):
    path = INTERMEDIATE / f"{name}.parquet"
    if not path.exists():
        pytest.skip(f"{name}.parquet not found (run pipeline first)")
    import pandas as pd
    return pd.read_parquet(path)


# ── Core Data Invariants ────────────────────────────────────────────────────

class TestCoreComputed:
    """Tests on the final core_computed.parquet."""

    @pytest.fixture(autouse=True)
    def load_core(self):
        self.core = _require_parquet("core_computed")

    def test_row_count_plausible(self):
        """Should have between 900K and 1.2M properties."""
        assert 900_000 < len(self.core) < 1_200_000

    def test_bbls_are_10_chars(self):
        """All BBLs should be exactly 10 characters."""
        lengths = self.core["bbl"].str.len()
        assert (lengths == 10).all(), f"Non-10-char BBLs found: {lengths.value_counts().head()}"

    def test_bbls_are_unique(self):
        """No duplicate BBLs in final output."""
        assert self.core["bbl"].is_unique

    def test_boroughs_valid(self):
        """Borough values should be 1-5."""
        assert set(self.core["borough"].dropna().unique()).issubset({1, 2, 3, 4, 5})

    def test_taxclass_valid(self):
        """All tax classes should be valid."""
        valid = {"1", "1a", "1b", "1c", "1d", "2", "2a", "2b", "2c", "3", "4", "4a"}
        actual = set(self.core["taxclass"].dropna().unique())
        assert actual.issubset(valid), f"Invalid tax classes: {actual - valid}"

    def test_market_value_positive(self):
        """All market values should be > 0 (we filtered zeros in Stage 2)."""
        assert (self.core["cur_market_total"] > 0).all()

    def test_net_tax_not_negative(self):
        """net_tax should never be negative."""
        assert (self.core["net_tax"] >= -0.01).all()

    def test_net_tax_lte_gross_tax(self):
        """net_tax should not exceed gross_tax (abatements only reduce)."""
        mask = self.core["gross_tax"].notna() & self.core["net_tax"].notna()
        violations = (self.core.loc[mask, "net_tax"] > self.core.loc[mask, "gross_tax"] + 0.01).sum()
        assert violations == 0

    def test_effective_rate_range(self):
        """Effective rates should be between 0 and 15%."""
        rates = self.core["effective_rate"].dropna()
        assert (rates >= 0).all()
        # Allow a tiny number of outliers (exempt properties with tiny MV)
        pct_above_15 = (rates > 0.15).mean()
        assert pct_above_15 < 0.001, f"{pct_above_15:.4%} of properties have rate > 15%"

    def test_property_type_coverage(self):
        """Every row should have a property_type."""
        assert self.core["property_type"].notna().all()
        # Known types
        expected = {"1-3_family", "condo", "coop", "rental", "utility", "commercial", "unknown"}
        actual = set(self.core["property_type"].unique())
        assert actual.issubset(expected), f"Unexpected types: {actual - expected}"

    def test_class_distribution_plausible(self):
        """Class 1 should be the largest group (1-3 family homes dominate NYC)."""
        class_counts = self.core["rate_key"].value_counts()
        assert class_counts.index[0] == "1", f"Expected Class 1 largest, got {class_counts.index[0]}"


class TestCondoBuildings:
    """Tests on condo_buildings_computed.parquet."""

    @pytest.fixture(autouse=True)
    def load_condos(self):
        self.condos = _require_parquet("condo_buildings_computed")

    def test_condo_count_plausible(self):
        """Should have between 5K and 15K condo buildings."""
        assert 5_000 < len(self.condos) < 15_000

    def test_has_required_columns(self):
        """Condo buildings should have key computed fields."""
        for col in ["condo_no", "total_market_value", "actual_tax",
                     "counterfactual_tax", "annual_subsidy", "assessment_ratio"]:
            assert col in self.condos.columns, f"Missing column: {col}"

    def test_market_value_positive(self):
        """All condo buildings should have positive market value."""
        assert (self.condos["total_market_value"] > 0).all()


class TestReferenceRates:
    """Tests on reference_rates.json."""

    @pytest.fixture(autouse=True)
    def load_rates(self):
        path = INTERMEDIATE / "reference_rates.json"
        if not path.exists():
            pytest.skip("reference_rates.json not found")
        self.rates = json.loads(path.read_text())

    def test_all_rates_present(self):
        """Should have citywide + 4 class rates."""
        expected = {"citywide_avg", "class1_avg", "class2_avg", "class3_avg", "class4_avg"}
        assert set(self.rates.keys()) == expected

    def test_rates_positive(self):
        """All rates should be positive."""
        for name, val in self.rates.items():
            assert val > 0, f"{name} is not positive: {val}"

    def test_class1_lowest(self):
        """Class 1 should have the lowest effective rate (NYC's regressive system)."""
        assert self.rates["class1_avg"] < self.rates["class2_avg"]
        assert self.rates["class1_avg"] < self.rates["class3_avg"]
        assert self.rates["class1_avg"] < self.rates["class4_avg"]


# ── Output File Tests ───────────────────────────────────────────────────────

class TestSQLiteOutput:
    """Tests on the output SQLite database."""

    @pytest.fixture(autouse=True)
    def load_db(self):
        import sqlite3
        db_path = OUTPUT / "module3.sqlite"
        if not db_path.exists():
            pytest.skip("module3.sqlite not found (run Stage 5 first)")
        self.conn = sqlite3.connect(str(db_path))
        yield
        self.conn.close()

    def test_properties_table_exists(self):
        count = self.conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
        assert count > 900_000

    def test_census_tracts_table_exists(self):
        count = self.conn.execute("SELECT COUNT(*) FROM census_tracts").fetchone()[0]
        assert count > 2_000

    def test_reference_rates_table_exists(self):
        count = self.conn.execute("SELECT COUNT(*) FROM reference_rates").fetchone()[0]
        assert count == 5

    def test_bbl_index_exists(self):
        """Properties should be queryable by BBL (primary key)."""
        row = self.conn.execute(
            "SELECT bbl, full_address FROM properties LIMIT 1"
        ).fetchone()
        assert row is not None
        assert len(row[0]) == 10  # BBL is 10 chars

    def test_address_search_works(self):
        """Should be able to search by address substring."""
        rows = self.conn.execute(
            "SELECT COUNT(*) FROM properties WHERE full_address LIKE '%BROADWAY%'"
        ).fetchone()[0]
        assert rows > 0, "No properties found on Broadway"


class TestJSONOutputs:
    """Tests on the JSON output files."""

    def test_condo_index_valid_json(self):
        path = OUTPUT / "condo_index.json"
        if not path.exists():
            pytest.skip("condo_index.json not found")
        data = json.loads(path.read_text())
        assert "buildings" in data
        assert len(data["buildings"]) == 200
        # No NaN values (the bug that plagued us)
        text = path.read_text()
        assert "NaN" not in text, "condo_index.json contains NaN"

    def test_replay_stats_valid_json(self):
        path = OUTPUT / "replay_stats.json"
        if not path.exists():
            pytest.skip("replay_stats.json not found")
        stats = json.loads(path.read_text())
        assert isinstance(stats, list)
        assert len(stats) >= 3

    def test_albany_drain_valid_json(self):
        path = OUTPUT / "albany_drain.json"
        if not path.exists():
            pytest.skip("albany_drain.json not found")
        data = json.loads(path.read_text())
        assert data["net_transfer"] == 21_200_000_000

    def test_lottery_candidates_exist(self):
        path = INTERMEDIATE / "lottery_candidates.csv"
        if not path.exists():
            pytest.skip("lottery_candidates.csv not found")
        import pandas as pd
        df = pd.read_csv(path)
        assert len(df) > 0
        assert "rate_ratio" in df.columns
        assert df["rate_ratio"].min() >= 2.0  # All pairs have >2x ratio


# ── Known-Property Spot Checks ──────────────────────────────────────────────

class TestKnownProperties:
    """Anchor the pipeline to real, externally verifiable properties.

    BBLs and statutory facts here come from NYC DOF public records, not from
    pipeline output — if these fail, the data is wrong, not the test.
    """

    @pytest.fixture(autouse=True)
    def load_db(self):
        import sqlite3
        db_path = OUTPUT / "module3.sqlite"
        if not db_path.exists():
            pytest.skip("module3.sqlite not found (run Stage 5 first)")
        self.conn = sqlite3.connect(str(db_path))
        yield
        self.conn.close()

    def _get(self, bbl):
        row = self.conn.execute(
            "SELECT bbl, full_address, taxclass, property_type, market_value, "
            "net_tax, effective_rate FROM properties WHERE bbl = ?", (bbl,)
        ).fetchone()
        assert row is not None, f"BBL {bbl} missing from properties"
        return dict(zip(
            ["bbl", "full_address", "taxclass", "property_type",
             "market_value", "net_tax", "effective_rate"], row))

    def test_empire_state_building(self):
        """1008350041 — Empire State Building: Class 4 commercial, big tax bill."""
        p = self._get("1008350041")
        assert p["taxclass"] == "4"
        assert p["property_type"] == "commercial"
        assert p["market_value"] > 100_000_000
        assert p["net_tax"] > 10_000_000

    def test_class1_statutory_cap(self):
        """Class 1 assessment is capped at 6% of market value and the FY2026
        Class 1 rate is ~20.1%, so effective rate can never exceed ~1.21%.
        Allow a small tolerance for transition adjustments."""
        n = self.conn.execute(
            "SELECT COUNT(*) FROM properties WHERE taxclass = '1' "
            "AND effective_rate > 0.0125"
        ).fetchone()[0]
        total = self.conn.execute(
            "SELECT COUNT(*) FROM properties WHERE taxclass = '1'"
        ).fetchone()[0]
        assert n / total < 0.001, f"{n:,} Class 1 properties above statutory max effective rate"

    def test_no_implausible_per_unit_tax(self):
        """Per-unit monthly tax above $10K means a broken unit count; these
        must be excluded (NULL), never published."""
        n = self.conn.execute(
            "SELECT COUNT(*) FROM properties WHERE monthly_tax_per_unit > 10000"
        ).fetchone()[0]
        assert n == 0, f"{n} properties with monthly_tax_per_unit > $10,000"

    def test_no_column_is_silently_empty(self):
        """nta2020 and has_421a were each blank or 0 on every row in the first FY2026 build."""
        total = self.conn.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
        for col, floor in [("nta2020 <> ''", 0.98), ("has_421a = 1", 0.03), ("community_district > 0", 0.98),
                           ("council_district > 0", 0.98), ("zoning_district <> ''", 0.98),
                           ("exemption_codes <> ''", 0.15), ("abatement_types <> ''", 0.08),
                           ("units_resolved > 0", 0.80), ("sale_price > 0", 0.03)]:
            n = self.conn.execute(f"SELECT COUNT(*) FROM properties WHERE {col}").fetchone()[0]
            assert n / total >= floor, f"{col}: only {n / total:.1%} of parcels"

    def test_condo_billing_lots_reach_the_roll(self):
        n, hit = self.conn.execute(
            "SELECT COUNT(*), SUM(condo_no IN (SELECT condo_no FROM properties)) FROM condo_billing_lots"
        ).fetchone()
        assert n > 8_000 and hit / n > 0.95

    def test_rentals_not_swallowed_by_coop(self):
        """The coop_apts bug classified most rentals as co-ops. NYC has far
        more rental buildings than co-op buildings."""
        rentals = self.conn.execute(
            "SELECT COUNT(*) FROM properties WHERE property_type = 'rental'"
        ).fetchone()[0]
        coops = self.conn.execute(
            "SELECT COUNT(*) FROM properties WHERE property_type = 'coop'"
        ).fetchone()[0]
        assert rentals > coops, f"rentals ({rentals:,}) <= coops ({coops:,}): coop_apts bug regressed"


class TestCondoIndexEditorial:
    """The condo index is the most editorially exposed output — every entry
    is implicitly an accusation. No artifacts allowed."""

    @pytest.fixture(autouse=True)
    def load_index(self):
        path = OUTPUT / "condo_index.json"
        if not path.exists():
            pytest.skip("condo_index.json not found")
        self.data = json.loads(path.read_text())
        self.buildings = self.data["buildings"]

    def test_every_entry_pays_tax(self):
        """$0 actual tax = billing artifact (new construction lot splits),
        not a subsidy story."""
        zeros = [b for b in self.buildings if not b["actual_annual_tax"]]
        assert not zeros, f"{len(zeros)} buildings with $0 actual tax: {[b['address'] for b in zeros[:5]]}"

    def test_every_entry_has_credible_units(self):
        """Every entry is a residential building with at least 10 known apartments."""
        bad = [b for b in self.buildings if b["total_units"] < 10]
        assert not bad, f"{len(bad)} buildings with < 10 units: {[b['address'] for b in bad[:5]]}"

    def test_index_lists_condos_not_rental_towers(self):
        """Rental towers held as a few condo lots (605 West 42 Street, "Sky") stay out, and
        units count every apartment, including rentals held on one lot."""
        assert "Sky" not in {b["building_name"] for b in self.buildings}
        for b in self.buildings:
            assert b["total_units"] >= b["residential_unit_lots"] >= 10, b["address"]
            assert b["units_source"] in ("pluto", "unit_lots")

    def test_subsidies_positive_and_consistent(self):
        """Every published subsidy must be positive and equal
        counterfactual - actual (within rounding)."""
        for b in self.buildings:
            assert b["annual_subsidy"] > 0, f"{b['address']}: non-positive subsidy"
            expected = b["counterfactual_annual_tax"] - b["actual_annual_tax"]
            assert abs(b["annual_subsidy"] - expected) <= 2, (
                f"{b['address']}: subsidy {b['annual_subsidy']} != "
                f"counterfactual - actual ({expected})"
            )
