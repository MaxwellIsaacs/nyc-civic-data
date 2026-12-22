"""
Pipeline configuration: paths, fiscal year, source URLs, validation rules.
"""

import os
from pathlib import Path

# --- Fiscal Year ---
# One entry per roll the pipeline can build. `abatement_period` is the last quarterly
# rgyu-ii48 snapshot available for that TAXYR: move it to 4Q once DOF publishes it.
ROLLS = {
    "fy2026": {"year": "2026", "abatement_period": "4Q"},
    "fy2027": {"year": "2027", "abatement_period": "3Q"},
}
# Set before import: run_pipeline.py and rebuild_from_sqlite.py copy --fiscal-year here.
FISCAL_YEAR = os.environ.get("NYC_FISCAL_YEAR", "fy2026").lower()
if FISCAL_YEAR not in ROLLS:
    raise ValueError(f"unknown fiscal year {FISCAL_YEAR!r}; known: {sorted(ROLLS)}")
FISCAL_YEAR_LABEL = FISCAL_YEAR.upper()

# --- Paths ---
PROJECT_DIR = Path(__file__).resolve().parent.parent
# Hand-curated inputs are committed; downloads, intermediates and outputs are
# large and go to a work directory. Set NYC_TAX_ROLL_WORKDIR to keep them out
# of the checkout (default: the old in-repo locations, which are gitignored).
MANUAL_DIR = PROJECT_DIR / "data" / "manual"
_WORKDIR = os.environ.get("NYC_TAX_ROLL_WORKDIR")
DATA_DIR = Path(_WORKDIR) / "data" if _WORKDIR else PROJECT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
INTERMEDIATE_DIR = DATA_DIR / "intermediate"
OUTPUT_DIR = Path(_WORKDIR) / "output" if _WORKDIR else PROJECT_DIR / "output"
STREETVIEW_DIR = OUTPUT_DIR / "streetview"
VALIDATION_REPORT_PATH = DATA_DIR / "validation_report.txt"

# --- NYC Open Data (Socrata) ---
SOCRATA_BASE = "https://data.cityofnewyork.us/api/views/{dataset_id}/rows.csv?accessType=DOWNLOAD"
SOCRATA_API = "https://data.cityofnewyork.us/resource/{dataset_id}.csv"

# --- Source URLs ---
# PVAD: "Property Valuation and Assessment Data Tax Classes 1,2,3,4".
# The dataset holds every roll from assessment year 2023 on (~11.7M rows): one
# row per parcel per (YEAR, PERIOD) snapshot. YEAR is the fiscal year the roll
# taxes (YEAR 2026 = FY2026, July 2025 to June 2026; its totals tie to DOF's
# FY2026 Annual Report Table 4). PERIOD, per the dataset's data dictionary
# (Property_Assessment_Data_Dictionary.xlsx):
#   0 = start of assessment year (prior-year fields only)
#   1 = tentative roll published (January)
#   2 = change-by-notice period ended
#   3 = final roll published (May); FIN* fields populated
#   4 = a remission was entered for the property
# The pipeline taxes exactly one roll, chosen here, and stage 2 hard-fails if
# any row it keeps is from another year or period.
PVAD_DATASET_ID = "8y4t-faws"
PVAD_YEAR = ROLLS[FISCAL_YEAR]["year"]
PVAD_PERIOD = "3"
PVAD_ROLL = (PVAD_YEAR, PVAD_PERIOD)
# Which value set to read: "fin" (FIN* = values as published on the final
# roll) or "cur" (CUR* = most current values, which move with later
# corrections). For a final-roll build read FIN*; stage 2 reports how many
# rows have CUR* != FIN*.
PVAD_VALUE_PREFIX = "fin"
PVAD_VALUE_FIELDS = ("mkttot", "acttot", "actextot", "txbtot", "txbextot", "taxclass")
PVAD_SELECT = [
    "parid", "boro", "block", "lot", "easement", "rectype", "year", "period",
    "bldg_class", "owner", "housenum_lo", "housenum_hi", "street_name", "zip_code",
    "units", "coop_apts", "coop_num", "yrbuilt", "gross_sqft", "land_area",
    "num_bldgs", "condo_number", "valref", "newdrop", "noav",
    *[f"{pre}{f}" for pre in ("cur", "fin") for f in PVAD_VALUE_FIELDS],
]
PVAD_WHERE = f"year='{PVAD_YEAR}' AND period='{PVAD_PERIOD}'"
PVAD_URL = SOCRATA_API.format(dataset_id=PVAD_DATASET_ID)

# PLUTO from NYC Open Data (Bytes of the Big Apple zip URLs are dead as of 2025)
PLUTO_DATASET_ID = "64uk-42ks"
PLUTO_URL = SOCRATA_BASE.format(dataset_id=PLUTO_DATASET_ID)

# HPD Multiple Dwelling Registrations (building-level, has BoroID/Block/Lot but no unit count)
HPD_REGISTRATION_DATASET_ID = "tesw-yqqr"
HPD_REGISTRATION_URL = SOCRATA_API.format(dataset_id=HPD_REGISTRATION_DATASET_ID)

# HPD Buildings Subject to HPD Jurisdiction: legal unit counts per building
# (legalclassa = class A residential units). Unit-count fallback where PLUTO
# has none.
HPD_BUILDINGS_DATASET_ID = "kj4p-ruqc"
HPD_BUILDINGS_URL = (
    SOCRATA_API.format(dataset_id=HPD_BUILDINGS_DATASET_ID) + "?$limit=500000"
)

# ACRIS Rolling Sales — 5 Excel files from DOF
ACRIS_SALES_BASE_URL = "https://www.nyc.gov/assets/finance/downloads/pdf/rolling_sales/"
ACRIS_SALES_BOROUGH_FILES = {
    "manhattan": "rollingsales_manhattan.xlsx",
    "bronx": "rollingsales_bronx.xlsx",
    "brooklyn": "rollingsales_brooklyn.xlsx",
    "queens": "rollingsales_queens.xlsx",
    "statenisland": "rollingsales_statenisland.xlsx",
}

# DOF Property Abatement Detail. One snapshot per (TAXYR, PERIOD) quarter;
# TAXYR is the fiscal year. Pin the fiscal year of the roll and its last
# quarterly snapshot (4Q, extract 2026-02-20 for FY2026). The dataset holds
# several fiscal years at once, so "latest extract" is the wrong rule.
ABATEMENT_DETAIL_DATASET_ID = "rgyu-ii48"
ABATEMENT_TAXYR = PVAD_YEAR
ABATEMENT_PERIOD = ROLLS[FISCAL_YEAR]["abatement_period"]
ABATEMENT_DETAIL_URL = SOCRATA_API.format(dataset_id=ABATEMENT_DETAIL_DATASET_ID)

# DOF Property Exemption Detail. Same (YEAR, PERIOD) keys as PVAD; only the
# configured roll is downloaded. Informational only (exemption codes): stage 4
# takes the taxable exemption from PVAD TXBEXTOT, which also covers STAR and
# the residential exemptions this dataset omits.
EXEMPTION_DETAIL_DATASET_ID = "muvi-b6kx"
# 421-a is an exemption, so it lives in this dataset and never in the abatement file.
# Codes are DOF's exemption classification codes (NYC Open Data myn9-hwsy) described
# there as 421A. A "-C" suffix marks the construction period of the same program.
# 421-b (5111), 421-g (1925) and the successors 467-m and 485-x (5124 to 5137) are left out.
EXEMPTION_CODES_421A = frozenset({
    "5110", "5113", "5114", "5116", "5117", "5118", "5119", "5120", "5121", "5122", "5123",
})
EXEMPTION_DETAIL_URL = SOCRATA_API.format(dataset_id=EXEMPTION_DETAIL_DATASET_ID)

# J-51 — current and historical share the same Socrata dataset
J51_CURRENT_DATASET_ID = "y7az-s7wc"
J51_CURRENT_URL = SOCRATA_API.format(dataset_id=J51_CURRENT_DATASET_ID)

# 421-a: DOF page (may need manual download)
FOUR21A_URL = "https://www.nyc.gov/site/finance/property/benefits-421a.page"

# ACS 5-Year Estimates
ACS_TABLES = ["B19013", "B03002", "B25064", "B25003"]
ACS_YEAR = "2023"  # 2019-2023 5-year estimates
ACS_API_BASE = "https://api.census.gov/data/{year}/acs/acs5"

# NYC county FIPS codes (state FIPS 36)
NYC_STATE_FIPS = "36"
# 2020 tract GEOID -> NTA name. 2020 NTAs are unions of whole 2020 tracts.
NTA_CROSSWALK_PATH = PROJECT_DIR.parent / "crossover" / "ct2020_neighborhood_crosswalk.csv"
NYC_COUNTY_FIPS = {
    "bronx": "005",
    "kings": "047",     # Brooklyn
    "new_york": "061",  # Manhattan
    "queens": "081",
    "richmond": "085",  # Staten Island
}

# NTA Boundaries from DCP
NTA_BOUNDARIES_URL = "https://data.cityofnewyork.us/api/geospatial/t4u8-ceg4?method=export&type=GeoJSON"

# --- Socrata download limits ---
# The Socrata API has a default limit of 1000 rows. For bulk downloads,
# we use $limit and paginate. The bulk CSV download endpoint has no limit.
SOCRATA_BULK_LIMIT = 100_000  # Rows per API page (paged downloads)
SOCRATA_MAX_ROWS = 1_200_000  # Safety cap for PVAD

# --- Source Registry ---
SOURCES = {
    "pvad": {
        "url": PVAD_URL,
        "format": "socrata_paged",
        "where": PVAD_WHERE,
        "select": PVAD_SELECT,
        "filename": "pvad.csv",
        "expected_columns": [
            "parid", "year", "period", "curtaxclass", "curacttot", "curmkttot",
            "fintaxclass", "fintxbtot", "fintxbextot", "finmkttot",
        ],
        "numeric_columns": ["curacttot", "curmkttot", "curtxbtot", "fintxbtot", "fintxbextot"],
        "min_rows": 900_000,
        "max_rows": 2_000_000,
        "key_field": "parid",
        "key_completeness_threshold": 0.99,
    },
    "pluto": {
        "url": PLUTO_URL,
        "format": "csv",
        "filename": "pluto.csv",
        "expected_columns": [
            # NYC Open Data bulk CSV uses mixed case; validator is case-insensitive
            # (2026 export: no ZipCode/CD/CT2020/NTA2020/CB2020; stage 2 reads
            # postcode, "community board", bct2020 and bctcb2020 instead)
            "BBL", "UnitsRes", "UnitsTotal", "ResArea", "ComArea", "BldgArea",
            "Latitude", "Longitude", "YearBuilt", "CondoNo", "BldgClass",
            "Address", "PostCode", "Borough", "BCT2020", "BCTCB2020",
        ],
        "numeric_columns": ["UnitsRes", "UnitsTotal", "ResArea", "Latitude", "Longitude"],
        "min_rows": 750_000,
        "max_rows": 950_000,
        "key_field": "BBL",
        "key_completeness_threshold": 0.99,
    },
    "hpd": {
        "url": SOCRATA_BASE.format(dataset_id=HPD_REGISTRATION_DATASET_ID),
        "format": "csv",
        "filename": "hpd_registrations.csv",
        "expected_columns": [
            "boroid", "block", "lot", "buildingid",
        ],
        "numeric_columns": ["boroid", "block", "lot"],
        "min_rows": 100_000,
        "max_rows": 500_000,
        "key_field": "boroid",
        "key_completeness_threshold": 0.95,
    },
    "hpd_buildings": {
        "url": HPD_BUILDINGS_URL,
        "format": "csv",
        "filename": "hpd_buildings.csv",
        "expected_columns": [
            "boroid", "block", "lot", "buildingid", "legalclassa",
        ],
        "numeric_columns": ["boroid", "block", "lot", "legalclassa"],
        "min_rows": 300_000,
        "max_rows": 600_000,
        "key_field": "boroid",
        "key_completeness_threshold": 0.95,
    },
    "acris_sales": {
        "url": ACRIS_SALES_BASE_URL,
        "format": "xlsx_multi",
        "borough_files": ACRIS_SALES_BOROUGH_FILES,
        "expected_columns": [
            "BOROUGH", "BLOCK", "LOT", "SALE PRICE", "SALE DATE",
        ],
        "numeric_columns": ["BOROUGH", "BLOCK", "LOT", "SALE PRICE"],
        "min_rows": 5_000,
        "max_rows": 120_000,
        "key_field": "BOROUGH",
        "key_completeness_threshold": 0.95,
    },
    "abatement_detail": {
        "url": ABATEMENT_DETAIL_URL,
        "format": "socrata_paged",
        "where": f"taxyr='{ABATEMENT_TAXYR}' AND period='{ABATEMENT_PERIOD}'",
        "select": ["parid", "condoid", "coopid", "taxyr", "period", "tccode", "tcsubcode",
                   "appstat", "appliedabt", "extractdt"],
        "filename": "abatement_detail.csv",
        "expected_columns": [
            "parid", "taxyr", "period", "tccode", "appliedabt",
        ],
        "numeric_columns": ["appliedabt"],
        "min_rows": 50_000,
        "max_rows": 4_000_000,
        "key_field": "parid",
        "key_completeness_threshold": 0.95,
    },
    "exemption_detail": {
        "url": EXEMPTION_DETAIL_URL,
        "format": "socrata_paged",
        "where": PVAD_WHERE,
        "select": ["parid", "year", "period", "exmp_code", "curexmptot", "finexmptot",
                   "finexmptxbl", "extractdt"],
        "filename": "exemption_detail.csv",
        "expected_columns": [
            "parid", "exmp_code", "curexmptot",
        ],
        "numeric_columns": ["curexmptot"],
        "min_rows": 50_000,
        "max_rows": 4_000_000,
        "key_field": "parid",
        "key_completeness_threshold": 0.95,
    },
    "j51_current": {
        "url": SOCRATA_BASE.format(dataset_id=J51_CURRENT_DATASET_ID),
        "format": "csv",
        "filename": "j51_current.csv",
        "expected_columns": [],
        "numeric_columns": [],
        "min_rows": 1_000,
        "max_rows": 500_000,
        "key_field": None,
        "key_completeness_threshold": 0.90,
    },
    "acs": {
        # Optional: needs CENSUS_API_KEY. Without it stage 2 falls back to the
        # committed ACS 2019-2023 tract table (data/manual/acs_tracts_2019_2023.csv).
        "optional": True,
        "url": ACS_API_BASE.format(year=ACS_YEAR),
        "format": "api",
        "tables": ACS_TABLES,
        "expected_columns": [],
        "numeric_columns": [],
        "min_rows": 2_000,
        "max_rows": 5_000,
        "key_field": "tract",
        "key_completeness_threshold": 0.95,
    },
    "nta_boundaries": {
        # Optional: no later stage reads the boundaries, and the upstream export URL
        # currently answers 400. A failed download is a warning, not a stage 1 failure.
        "optional": True,
        "url": NTA_BOUNDARIES_URL,
        "format": "geojson",
        "filename": "nta_boundaries.geojson",
        "expected_columns": [],
        "numeric_columns": [],
        "min_rows": 180,
        "max_rows": 300,
        "key_field": None,
        "key_completeness_threshold": 0.90,
    },
}

# --- ACS Variable Mapping ---
ACS_VARIABLES = {
    "B19013": {
        "variables": ["B19013_001E"],
        "rename": {"B19013_001E": "median_household_income"},
    },
    "B25064": {
        "variables": ["B25064_001E"],
        "rename": {"B25064_001E": "median_gross_rent"},
    },
    "B25003": {
        "variables": ["B25003_001E", "B25003_003E"],
        "rename": {
            "B25003_001E": "total_occupied_units",
            "B25003_003E": "renter_occupied_units",
        },
    },
    "B03002": {
        "variables": [
            "B03002_001E",  # total
            "B03002_003E",  # white alone, not hispanic
            "B03002_004E",  # black alone, not hispanic
            "B03002_006E",  # asian alone, not hispanic
            "B03002_012E",  # hispanic or latino
        ],
        "rename": {
            "B03002_001E": "total_pop",
            "B03002_003E": "white_nh",
            "B03002_004E": "black_nh",
            "B03002_006E": "asian_nh",
            "B03002_012E": "hispanic",
        },
    },
}

# --- Tax Class Mapping ---
TAXCLASS_TO_RATE_KEY = {
    "1": "1",
    "2": "2",
    "2a": "2",
    "2b": "2",
    "2c": "2",
    "3": "3",
    "4": "4",
}

# Building class -> property_type lives in stage3_join._property_type.
