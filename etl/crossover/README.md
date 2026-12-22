# etl/crossover

Builds every committed CSV in `datasets/` from the joined tax and housing SQLite database, and the catalog.

```bash
make subsets     # python3 etl/crossover/build_subsets.py [--sqlite PATH]
make catalog     # python3 etl/crossover/build_catalog.py  -> site/catalog.json
make test        # includes a check that the catalog hashes match the files
```

`build_subsets.py` reads the parcel database, plus `buildings` and `building_housing` for the housing and crossover files. It uses `$NYC_COMBINED_SQLITE` (default `./combined.sqlite`), else `module3.sqlite` after `git lfs pull` (the LFS file has no housing tables, so housing and crossover outputs need the combined database).

Rules the script enforces:
- Owner strings are never written. Building tables carry `is_corporate_owner` only.
- 1 to 3 family parcels and non-corporate buildings with 4 or fewer units are dropped from building-level files, so no likely owner-occupied home address is published.
- Abatements use `total_abatement_amount > 0`.
- Housing and crossover files count buildings. All lots of a condo are one building.
- `ct2020_neighborhood_crosswalk.csv` maps census tracts to NTA names.

Known gap: `wml.heat_complaints` is zero on every row of the combined database (the 311 join behind it matched nothing), so heat complaint columns are not produced. Add them back once that join is fixed.

## Building the combined database

```bash
make combined TAX_DB=module3.sqlite HOUSING_DB=/path/to/combined.sqlite COMBINED_DB=work/combined.sqlite
# or: python3 -I etl/crossover/build_combined.py --tax-db ... --housing-db ... --out ...
```

`build_combined.py` copies the parcel database and matches the `wml` housing table to it. A housing row matches a lot by BBL, or a condo through its billing lot (`condo_billing_lots`). It then writes `buildings` (one row per lot, or per condo) and `building_housing` (housing counts per building), which the extracts read. Only housing facts are kept (open class B/C violations, all violations, HPD litigations, harassment findings, ACRIS mortgage fields). Every tax figure in the outputs therefore comes from the current `properties` table, never from the old roll copy. It also writes a `combined_provenance` table with the tax DB sha256, the housing snapshot date and the join counts.

Housing snapshot: **Aug 2026**. The source `wml` table is a one-time export from the wpt-wml-maps join and is not refreshed by this repo (see the refresh notes in the top-level README for the optional export path). `wml.heat_complaints` and `wml.complaints_311` are zero on every source row (the 311 join matched nothing), so they are dropped and heat complaint columns are not produced.

Harassment: the source `wml.harassment_findings` counted "No Harassment" outcomes too. `build_combined.py` replaces it with `harassment_findings.csv` (actual findings, exported by `export_rml.py` through `bx`, read-only). Use `--no-harassment-fix` to see the raw column.

Join against the FY2026 parcel DB (1,145,314 parcels): 947,363 source wml rows; 899,709 matched, 8,793 of them through a condo billing lot (54,324 open class B/C violations); 47,654 have no building on the FY2026 roll (8,306 open violations; 2 have a malformed blank-padded BBL).
