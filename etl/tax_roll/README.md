# etl/tax_roll

Five-stage NYC property tax roll pipeline (from whopaystaxes). Produces the parcel SQLite database published as `module3.sqlite` (1,145,314 tax lots) and the `datasets/tax_and_budget/` extracts.

The rolls it can build are listed in `ROLLS` in `pipeline/config.py` (FY2026, the published default, and FY2027). `--fiscal-year` or `NYC_FISCAL_YEAR` picks one. Each is a final roll (`PVAD_PERIOD = "3"`, per the dataset's data dictionary), FIN* values. Stage 2 hard-fails on any row from another year or period, sums easement and REUC records into their lot, and logs billable AV by class against DOF's FY2026 Table 4. Stage 4 taxes `txbtot - txbextot` at each record's class rate and subtracts abatements (`ABATEMENT_TAXYR`/`ABATEMENT_PERIOD`). Validation against DOF is in the root README's "Known data caveats".

Set `NYC_TAX_ROLL_WORKDIR` to keep downloads, intermediates and outputs outside the checkout, and `CENSUS_API_KEY` for the ACS download (the Census API now rejects keyless requests).

`rebuild_from_sqlite.py` regenerates `condo_index.json`, `replay_stats.json` and `lottery_pairs.json` from a built database using the stage 3 to 5 code, without the parquet intermediates.

```bash
cd etl/tax_roll
pip install -r requirements.txt          # or: nix develop
python run_pipeline.py --fiscal-year fy2026 --stages all
python run_pipeline.py --stages 4,5      # rerun only the compute and output stages
python run_pipeline.py --stages 1 --force
```

| Stage | Module | Does |
| --- | --- | --- |
| 1 | `stage1_download.py` | Pulls DOF roll, abatements, exemptions, J-51, PLUTO, ACS and validates row counts |
| 2 | `stage2_clean.py` | Normalizes BBLs and types, drops bad rows |
| 3 | `stage3_join.py` | Joins on BBL, adds census tract and neighborhood |
| 4 | `stage4_compute.py` | Net tax, effective rate, per-unit tax, condo subsidy flags |
| 5 | `stage5_output.py` | Writes SQLite, JSON and CSV outputs |

Source identifiers live in `pipeline/config.py` and are documented in [`docs/SOURCING_AND_PROVENANCE.md`](../../docs/SOURCING_AND_PROVENANCE.md). Hand-curated inputs are in `data/manual/`. Tests: `pytest tests/`. Analysis scripts in `analysis/` are exploratory and not part of the published pipeline.

## Moving to a new fiscal year

DOF publishes the final roll in May. `make refresh` logs a warning when a newer one than the default is out.

1. Add the year to `ROLLS` with the latest `rgyu-ii48` quarter for that `taxyr`, and its adopted rates to `data/manual/tax_rates.json`. DOF bills the first half of the year at the old rates and lists the new ones once the Council adopts them, usually in the autumn.
2. Run `python run_pipeline.py --fiscal-year fyNNNN --stages all`.
3. When DOF's Annual Report for the year is out (summer after the roll), put its Table 4 and 5 figures in `etl/dof_reference.json`. `make refresh` refuses to validate without them.
4. Change the default in `config.py`, then update the README numbers and the data dictionary.
