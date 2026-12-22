# Changelog

Dataset vintage and code share one version. Versions follow PEP 440 (`0.1.0rc1` is the v0.1.0 release candidate).

## 0.1.0rc3 (2026-12-22, release candidate)

`module3.sqlite` is unchanged from rc2.

### Added
- **Bill check.** `make check-bills` compares every lot with DOF's actual FY2026 charges. 90.3% are within $25. `datasets/tax_and_budget/bill_check.csv` has the result, and the README lists where the computed tax misses.
- **CI.** Tests, column and join checks on the published database, and a byte-for-byte rebuild of every extract.

### Changed
- **Housing counts come from HPD's public feeds** (`make hpd-counts`), updated 2026-12-21, in place of a private August 2026 snapshot. Anyone can now rebuild them. Staten Island coverage goes from 8,919 buildings to 112,817, because the old snapshot left most of the borough out.
- `matched_buildings` is now `buildings` in `borough_housing_summary.csv` and `nta_housing_and_tax.csv`. It counts every building with a home or an HPD record, so buildings without violations are included as zeros.
- `NYC_HOUSING_DB` and `--housing-db` are gone.

### Removed
- `etl/crossover/export_rml.py` and `harassment_findings.csv`, replaced by the HPD counts.
- The 2019 list of free tax prep sites moved to `archive/tax_prep_2019/`.

## 0.1.0rc2 (2026-12-22, release candidate)

Corrections to the FY2026 release. Tax figures per parcel are unchanged.

### Corrected
- **Violations and tax rate.** The finding that effective rates rise with violations is withdrawn. It came from 421-a exemptions. Among large rentals without exemptions the rate is 5.1% in every bin. `violation_load_vs_tax_rate.csv` now has rows by building size and exemption group (6 rows to 48), adds small rentals (2a to 2c) and `weighted_effective_rate`.
- **Condo violations.** HPD files them under billing lots that the roll does not carry, so every condo showed zero. 54,324 open class B/C violations are restored. Housing and crossover files now count buildings, with each condo as one, so `matched_buildings` falls (Manhattan 143,396 to 37,658).
- **`replay_stats.json`.** "Class 2 buildings (4.19%), 5.4x" was a median over mostly single condo apartments, and the rentals vs condos claim did not hold on DOF market values. Both are replaced with figures that state their basis.
- **`condo_index.json`.** Units were tax lots, now apartments, so `per_unit_subsidy` changes. Buildings need 10 apartments on their own lots, which drops rental towers and offices held as condos. Headline total $194.5M to $174.2M.
- **Sales benchmarks.** Arms-length sales only, package sales excluded, and every co-op apartment sale counted instead of one per building.
- `has_421a` was 0 on every row; it now marks 52,278 lots. `nta2020` was empty on every row; it is now filled for 99.4%.
- Condos with several billing lots take their location from the lot on their own block (7,836 parcels change tract). Placeholder ZIPs (`0`, `12345`) are empty.

### Added
- `properties`: `gross_tax`, `exempt_assessed`, `exemption_codes`, `exemption_421a_value`, `abatement_types`, `sale_lot_count`, `sale_scope`, `sale_arms_length`, `community_district`, `council_district`, `zoning_district`. Condo apartment lots have `units_resolved = 1`.
- Tables `sales`, `condo_billing_lots` and `build_info`.
- The pipeline can build FY2027, and `make refresh` warns when a newer final roll is out.

### Changed
- `sale_date` is `YYYY-MM-DD` without a time.

## 0.1.0rc1 (2026-12-11, release candidate)

First tagged release, published 2026-12-13.

### Data
- `module3.sqlite` rebuilt from the FY2026 final assessment roll (`8y4t-faws`, year 2026, period 3): 1,145,314 parcels (was 1,085,019). Billable assessed value ties to DOF's FY2026 Annual Report Table 4 by class; net levy within 0.35% of DOF net billed. sha256 `e2e2450e...646c`.
- Taxed at FY2026 class rates, net of partial exemptions, per tax subclass (1A-1D and 4A are back), co-ops classified by DOF building class, rentals no longer labelled `coop`.
- Housing and crossover extracts rebuilt from the FY2026 parcels joined to the Aug 2026 housing snapshot (`etl/crossover/build_combined.py`). Tax columns in those files now come from the same database as everything else.
- Rollups, sales benchmarks, condo index and stage 5 JSON regenerated from the rebuild.
- **Harassment correction.** The housing source counted "No Harassment" outcomes as findings (7,620 vs 330 real). Counts now come from `etl/crossover/harassment_findings.csv`; `harassment_abated_buildings.csv` dropped from 402 to 12 rows.
- Heat complaint columns removed (source was all zeros). Street View images removed from the CC0 dataset.

### Known gaps
- SCRIE/DRIE abatements ($181.2M in DOF Table 5) are not in the source data; abatements total $1,555.3M against DOF's $1,692.9M.
- 56,447 housing records have no parcel in the FY2026 roll; 254,398 parcels have no housing record.
- `has_421a` is 0 on every row; STAR credits are not applied per parcel.

### Docs and tooling
- Added `docs/DATA_DICTIONARY.md`, `RELEASE_CHECKLIST.md`, `make combined`.
- Racial disparity findings rewritten from the FY2026 run; conclusion unchanged.
- Housing docs list the missing `tests/db`, `vendor/nycdb` as known gaps.
