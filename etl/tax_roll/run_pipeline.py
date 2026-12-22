#!/usr/bin/env python3
"""
whopaystaxes-etl pipeline runner.

Usage:
    python run_pipeline.py --fiscal-year fy2026 --stages all
    python run_pipeline.py --fiscal-year fy2026 --stages 1,2,3
    python run_pipeline.py --stages 4,5
    python run_pipeline.py --stages 1 --force
"""

import argparse
import os
import sys
import time
from pathlib import Path

# `python -I` does not put the script's directory on sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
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

from pipeline import config  # noqa: E402
from pipeline.utils import setup_logging  # noqa: E402
from pipeline.stage1_download import run as run_stage1
from pipeline.stage2_clean import run as run_stage2
from pipeline.stage3_join import run as run_stage3
from pipeline.stage4_compute import run as run_stage4
from pipeline.stage5_output import run as run_stage5

STAGE_MAP = {
    1: ("Download & validate", run_stage1),
    2: ("Clean & normalize", run_stage2),
    3: ("Join & enrich", run_stage3),
    4: ("Compute tax metrics", run_stage4),
    5: ("Generate outputs", run_stage5),
}

# Stages that accept the `force` kwarg
STAGES_WITH_FORCE = {1}


def parse_stages(stages_arg: str) -> list[int]:
    if stages_arg.strip().lower() == "all":
        return list(STAGE_MAP.keys())
    parts = [s.strip() for s in stages_arg.split(",")]
    stages = []
    for p in parts:
        n = int(p)
        if n not in STAGE_MAP:
            print(f"Error: unknown stage {n}. Valid stages: {list(STAGE_MAP.keys())}")
            sys.exit(1)
        stages.append(n)
    return sorted(stages)


def main():
    parser = argparse.ArgumentParser(description="whopaystaxes-etl pipeline")
    parser.add_argument(
        "--fiscal-year",
        default=config.FISCAL_YEAR,
        help=f"Fiscal year to process (default: {config.FISCAL_YEAR})",
    )
    parser.add_argument(
        "--stages",
        default="all",
        help="Comma-separated stage numbers or 'all' (default: all)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-download files even if they already exist (Stage 1)",
    )
    args = parser.parse_args()

    logger = setup_logging()
    logger.info(f"Pipeline starting — fiscal year: {args.fiscal_year}")

    stages = parse_stages(args.stages)
    logger.info(f"Running stages: {stages}")

    overall_start = time.time()
    for stage_num in stages:
        name, runner = STAGE_MAP[stage_num]
        logger.info(f"--- Stage {stage_num}: {name} ---")
        stage_start = time.time()

        kwargs = {"fiscal_year": args.fiscal_year}
        if stage_num in STAGES_WITH_FORCE:
            kwargs["force"] = args.force

        runner(**kwargs)
        elapsed = time.time() - stage_start
        logger.info(f"Stage {stage_num} finished in {elapsed:.1f}s")

    total = time.time() - overall_start
    logger.info(f"Pipeline complete in {total:.1f}s")


if __name__ == "__main__":
    main()
