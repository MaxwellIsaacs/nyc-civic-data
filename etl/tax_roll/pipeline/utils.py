"""
Shared utility functions.
"""

import csv
import logging
from pathlib import Path

logger = logging.getLogger("whopaystaxes")

# DOF building class codes (nyc.gov/assets/finance/jump/hlpbldgcode.html).
# Co-ops: C6 walk-up cooperative, C8 walk-up co-op (loft/warehouse conversion),
# CC walk-up co-op under 11 units, D0 elevator co-op (loft/warehouse
# conversion), D4 elevator cooperative, DC elevator co-op under 11 units,
# R9 co-op within a condominium.
COOP_BLDG_CLASSES = frozenset({"C6", "C8", "CC", "D0", "D4", "DC", "R9"})
# Condo lots that are exactly one apartment: R1 in a 2-10 unit building, R2 walk-up,
# R3 in a 1-3 story building, R4 elevator, R6 in a 1-3 unit building. Every other R class is commercial,
# parking, storage or terrace space, or (R9, RR) a block of apartments on one lot.
CONDO_UNIT_BLDG_CLASSES = frozenset({"R1", "R2", "R3", "R4", "R6"})


def normalize_bbl(borough, block, lot) -> str:
    """Normalize BBL to a 10-character zero-padded string: {borough:1}{block:05d}{lot:04d}."""
    return f"{int(borough)}{int(block):05d}{int(lot):04d}"


def normalize_bble(bble: str) -> str:
    """Normalize a BBLE string (already concatenated) to 10-char zero-padded."""
    bble = str(bble).strip().strip('"')
    if len(bble) == 10:
        return bble
    # Try to parse as integer and re-pad
    return f"{int(bble):010d}"


def load_nta_crosswalk(path: Path) -> dict[str, str]:
    """11-digit 2020 tract GEOID -> NTA name. Unpopulated tracts carry no neighborhood name."""
    with open(path, newline="", encoding="utf-8") as f:
        return {
            r["ct2020"].strip(): r["nta2020"].strip()
            for r in csv.DictReader(f)
            if r["ct2020"].strip() and r["nta2020"].strip() and "Unpopulated Tract" not in r["nta2020"]
        }


def setup_logging(level=logging.INFO):
    """Configure logging for the pipeline."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return logger
