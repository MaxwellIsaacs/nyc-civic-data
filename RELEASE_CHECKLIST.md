# Release checklist, v0.1.0rc1

Historical record of the rc1 preparation. rc1 was pushed and tagged on 2026-12-13. For what changed since, see `CHANGELOG.md`.

## Blocking before any push

- [ ] **git-lfs is not installed on this machine.** `module3.sqlite` is committed as an LFS pointer (`oid sha256:e2e2450e...646c`, 333,037,568 bytes). The real file is `/home/max/nyc-civic-data-db/module3.fy2026.sqlite`. Install git-lfs, then `git lfs push --all <remote>` or push with LFS enabled so the object exists on the remote before (or with) the branch. A push without the object leaves a broken pointer.
- [ ] Review the 29 commits on `release-prep` and merge to `main` (no history rewrite was done).
- [ ] Tag `v0.1.0rc1` (versions in `CITATION.cff`, `pyproject.toml`, `CHANGELOG.md` already agree).

## Decisions for the maintainer

- [ ] **`datasets/tax_and_budget/lottery_pairs.json` publishes 29 addresses of 1-3 family homes** (BBL, address, tax figures, no owner names). `docs/LEGAL_AND_PRIVACY.md` Rule 2 and the building-level extracts exclude likely owner-occupied homes. The module3.sqlite owner column decision already covers owner names, but confirm that pairs may name these homes, or replace those entries.
- [ ] `etl/tax_roll/data/manual/lottery_picker.html` is a standalone editorial tool that embeds candidate pairs; it was regenerated from the FY2026 candidates (see below) and still lists 1-3 family addresses.
- [ ] Housing data is an Aug 2026 snapshot supplied from `wpt-wml-maps/combined.sqlite`, outside this repo. Decide whether to publish that snapshot or the heavy live export (`etl/crossover/export_rml.py violations`), which changes the BBL universe.
- [ ] `datasets/tax_prep_and_aid/resources.json` and the VITA files: VITA data is the 2019 filing season; confirm it should ship.

## Known data gaps (documented in README)

- SCRIE/DRIE abatements ($181.2M, $153.0M of it class 2 rentals) are missing from the source; abatements total $1,555.3M vs DOF $1,692.9M; class 2 net tax runs about 1.3% high.
- 56,447 housing rows have no FY2026 parcel; 254,398 parcels have no housing row.
- `has_421a` is 0 everywhere; STAR is not credited per parcel; two-class lots take the class of their largest record.
- Heat complaints and 311 counts are not published (source all zeros).
- `etl/housing`: `tests/db` and the `vendor/nycdb` submodule did not come across; the wpt-wml-maps join that built `wml` is private and not in this repo.

## Pipeline caveats found while building the refresh

- Stage 1 hard-failed on two sources for the original build: ACS (needs `CENSUS_API_KEY`) and NTA boundaries (the upstream export URL now answers HTTP 400). Both are now optional in `etl/tax_roll/pipeline/config.py`; stage 2 falls back to the committed `data/manual/acs_tracts_2019_2023.csv`.
- nyc.gov answers 403 to this tool's HEAD requests for the rolling-sales workbooks, so that feed is re-checked by age (30 days), not by header.
- `j51_current` (`y7az-s7wc`) is the historical J-51 dataset, last updated 2019. Its row count trips a stage 1 warning and it feeds nothing now that abatements come from `rgyu-ii48`.
- `etl/dof_reference.json` holds DOF FY2026 figures; update it with the fiscal year or `make refresh` refuses to validate.

## Refresh and deploy

- [ ] Install the draft systemd units in `deploy/` on the thinkpad when ready (they are not installed or enabled). Needs a venv with `pip install .[etl]` and `NYC_HOUSING_DB` in `~/.config/nyc-civic-data/refresh.env`. Do one manual `systemctl --user start nyc-civic-data-refresh.service` first.
- [ ] Decide whether `etl/refresh_state.json` seed values (taken 2026-12-11 after the build) are acceptable as the baseline; hpd and hpd_buildings change daily, so the weekly timer will normally rebuild.
- [ ] `make refresh` publishes nothing by default; `--publish` writes into the checkout without committing.
- The refresh was run for real twice here (forced, from existing downloads). Both rebuilt `module3.sqlite` byte-identical to the published file (sha256 e2e2450e...646c) and every CSV and JSON identical to the committed files. Do a fresh-download run on the thinkpad before relying on it unattended.

## Done in this pass

- [x] Crossover rebuilt on the FY2026 parcels (`make combined`), reproducibility gap closed.
- [x] Harassment counts corrected (source counted "No Harassment" as findings).
- [x] Abatement gap traced to SCRIE/DRIE with DOF Table 5.
- [x] Racial disparity findings rerun and rewritten.
- [x] Data dictionary, changelog, version alignment, README headline numbers and vintage.
- [x] `make refresh`, systemd draft in `deploy/` (not installed).
