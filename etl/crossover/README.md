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

Heat complaints are not included. They are in a separate 311 feed that this join does not read.

## Building the combined database

```bash
make hpd-counts   # optional: newer counts from NYC Open Data (fetch_hpd.py)
make combined TAX_DB=module3.sqlite COMBINED_DB=work/combined.sqlite
NYC_COMBINED_SQLITE=work/combined.sqlite make subsets
```

`fetch_hpd.py` asks NYC Open Data for counts per lot from HPD's violations (`wvxf-dwi5`) and litigation (`59kj-x8nc`) feeds. It writes `hpd_counts.csv.gz` and `hpd_counts.json`, which holds the feed dates and totals. It stops if the counts do not add up to the size of the feed.

`build_combined.py` copies the parcel database and matches those counts to it:

1. by HPD's own borough, block and lot,
2. for condos, through the billing lot (`condo_billing_lots`), because HPD files condo violations there and the roll has only unit lots,
3. by the feed's geocoded BBL, when HPD's lot is not on the roll.

It writes `buildings` (one row per lot, or per condo) and `building_housing` (counts per building, with zeros for buildings that have homes and no HPD record). `combined_provenance` holds the hashes, feed dates and join counts.

With the feeds of December 2026, 1,998,468 of 1,999,520 open class B/C violations match a building, 58,551 of them through a condo billing lot. All 339 harassment findings match.
