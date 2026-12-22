# nyc-civic-data

Open NYC civic data, shared normalizers, and the ETL that rebuilds all of it. This is the data layer behind [Paper Route NYC](https://paperroute.nyc): property taxes, rental housing enforcement, sales benchmarks, tax-aid intake, statute graphs and commuter rail feeds, joined on the same keys.

Formerly `NewYorkCity-TaxDataSet`. Datasets are `CC0-1.0`. Code is `AGPL-3.0-or-later`.

## What is in here

| Domain | Where | What |
| --- | --- | --- |
| Property tax and budget | `datasets/tax_and_budget/`, `module3.sqlite` (Git LFS) | 1,145,314 tax lots from DOF's FY2026 final assessment roll, tax class and borough rollups, neighborhood tax burden, the NYC-to-Albany fiscal drain, condo tax gap index, matched-value pairs |
| Housing enforcement | `datasets/housing/`, `etl/housing/` | HPD, DOB, OATH, ACRIS, evictions, 311 and campaign finance pipeline, borough rollups |
| Tax x housing crossover | `datasets/crossover/` | Neighborhood joins of tax rate against violation load, abated buildings with heavy violations, harassment findings |
| Sales benchmarks | `datasets/sales_benchmarks/` | Median sale price and effective tax rate by borough, property type and neighborhood |
| Tax law | `etl/tax_law/` | Deterministic NY statute parser and cross-reference graph |
| Tax aid | `datasets/tax_prep_and_aid/`, `etl/tax_prep/` | Curated aid resources and a resource matcher. The 2019 list of free tax prep sites is in `archive/tax_prep_2019/` |
| Transit | `etl/transit/` | LIRR and Metro-North GTFS-RT decoding |

Every committed extract is listed with columns, row counts and checksums in [`site/catalog.json`](site/catalog.json).

## Headline numbers and data vintage

- **Parcel database:** `module3.sqlite`, 1,145,314 tax lots, built from DOF's FY2026 final assessment roll (Socrata `8y4t-faws`, year 2026, period 3), FY2026 class rates, net of exemptions and the 4Q 2026 abatement snapshot. Built December 2026. Net tax is within 0.35% of DOF's net levy billed (Annual Report FY2026, Table 4).
- **Class 1 vs class 2:** on lots with billable value, class 1 pays an effective rate of about **0.68%** of market value and class 2 about **3.56%**, a ratio of about **5.3**. DOF's own figures are 0.679% and 3.513%.
- **Checked against real bills:** for 90.3% of the 1,107,601 lots DOF billed in FY2026, the computed tax is within $25 of the actual charge. In total it is $36,312M against $36,197M billed. The misses are explained under Known data caveats, and new rentals and subsidized housing are the ones to watch. See `bill_check.csv`.
- **Housing data: December 2026.** Violations (updated 2026-12-21) and litigation (2026-12-01) are counted from HPD's public feeds by `make hpd-counts`. 99.95% of open class B/C violations match a building. These files count buildings, not tax lots: all lots of a condo are one building. They cover the 772,964 buildings with at least one home or an HPD record.
- **Known abatement gap:** the abatement source (`rgyu-ii48`) totals $1,555.3M against DOF's $1,692.9M. The shortfall is SCRIE/DRIE ($181.2M), which has no published parcel-level data. See Known data caveats.
- **Crossover finding: no link between violations and tax rate.** Among large class 2 rentals (tax class `2`, mostly 11 or more units) with no exemption, the effective rate is about 5.1% of market value in every violation bin, from no open class B/C violations to 50 or more. On the bills DOF actually sent, the median is 5.1% to 5.2% in every bin. Earlier versions of this README said the rate rises with violations, from 3.0% to 3.6%. That was an exemption effect: new 421-a buildings have low tax and few violations. Small rentals (2a to 2c) pay about 1.7% to 1.9%, slightly less where violations are high. See `violation_load_vs_tax_rate.csv`, which is now split by building size and exemption.
- **Rentals vs condos:** on DOF market value, class 2 condos look taxed slightly more than large rentals, because state law makes DOF value condos as if they were rentals. Against actual sale prices the order flips: the median large rental pays about 3.0% of its price a year (404 sales) and the median condo about 1.0% (7,153 sales).
- **421-a:** 52,278 lots carry a 421-a exemption worth $18.6B of assessed value, about $2.3B a year at the class 2 rate.


## How the data flows

```mermaid
%%{init: {"theme":"base","flowchart":{"curve":"basis","nodeSpacing":26,"rankSpacing":56,"padding":16,"htmlLabels":false},"themeVariables":{"fontSize":"15px","lineColor":"#86868b","primaryTextColor":"#1d1d1f","clusterBkg":"#fbfbfd","clusterBorder":"#e8e8ed"}}}%%
flowchart LR
    KEYS["nyc_civic<br/>shared normalizers"]

    subgraph SRC["Public sources"]
        S1["NYC Finance,<br/>Planning, Census"]
        S2["HPD, DOB,<br/>OATH, ACRIS"]
        S3["NYS Senate<br/>Open Legislation"]
        S4["NYC Consumer<br/>Protection"]
        S5["MTA rail feeds"]
    end

    subgraph ETL["Pipelines  (etl/)"]
        ROLL["tax_roll<br/>5 stages"]
        HOUS["housing<br/>ingest and facts"]
        TLAW["tax_law<br/>statute graph"]
        PREP["tax_prep<br/>aid matcher"]
        TRAN["transit<br/>protobuf decode"]
    end

    subgraph STORE["Stores"]
        SQL["module3.sqlite<br/>1.15M parcels"]
        PG["PostgreSQL<br/>housing facts"]
        STAT["statutes.sqlite"]
    end

    CROSS["crossover<br/>join, privacy gate"]

    subgraph OUT["Published"]
        DATA["datasets/<br/>CC0 CSV and JSON"]
        CAT["site/catalog.json"]
    end

    S1 --> ROLL --> SQL --> CROSS
    S2 --> HOUS --> PG --> CROSS
    S3 --> TLAW --> STAT
    S4 --> PREP --> DATA
    S5 --> TRAN
    CROSS --> DATA --> CAT
    KEYS -.-> ETL

    classDef src fill:#ffffff,stroke:#d2d2d7,stroke-width:1px,color:#1d1d1f,rx:12,ry:12
    classDef core fill:#1d1d1f,stroke:#1d1d1f,stroke-width:1px,color:#f5f5f7,rx:12,ry:12
    classDef etl fill:#ffffff,stroke:#0071e3,stroke-width:1.5px,color:#1d1d1f,rx:12,ry:12
    classDef store fill:#f5f5f7,stroke:#d2d2d7,stroke-width:1px,color:#1d1d1f,rx:12,ry:12
    classDef out fill:#0071e3,stroke:#0071e3,stroke-width:1px,color:#ffffff,rx:12,ry:12
    class S1,S2,S3,S4,S5 src
    class KEYS core
    class ROLL,HOUS,TLAW,PREP,TRAN,CROSS etl
    class SQL,PG,STAT store
    class DATA,CAT out
    linkStyle default stroke:#86868b,stroke-width:1.2px
```

Solid arrows move data. The dotted arrow means every pipeline calls the shared normalizers. Full detail with every dataset id is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Quick start

```bash
git clone <this repo> && cd nyc-civic-data
make test                      # pytest: normalizers plus dataset invariants
python3 -c "import csv; print(next(csv.DictReader(open('datasets/tax_and_budget/tax_class_summary.csv'))))"
git lfs pull                   # optional: the 1.15M-parcel SQLite database
```

Normalizers need no dependencies:

```python
from nyc_civic import normalize_bbl, normalize_nyc_address, parse_ny_citation
normalize_bbl("1002340056.0")                    # '1002340056'
normalize_nyc_address("45 West 13th Street")     # '45 W 13 ST'
str(parse_ny_citation("RPTL section 421-a(2)(b)"))  # 'NYS-RPTL §421-a(2)(b)'
```

`pkg/nyc_civic/address.ts` is the same address normalizer for TypeScript. The two are kept in lockstep.

## Rebuild

| Command | Effect |
| --- | --- |
| `make test` | Run the test suite |
| `make tax-subsets` | Regenerate the tax and sales extracts and the stage 5 JSON from `module3.sqlite` (JSON step needs `pip install .[etl]`) |
| `make refresh` | Check every upstream feed against `etl/refresh_state.json`, rebuild only what changed, validate against DOF, write a dated `dist/` bundle. `make refresh-dry` prints the plan. See Refreshing the data |
| `make hpd-counts` | Recount HPD violations, litigation and harassment findings per lot from NYC Open Data (about a minute) |
| `make combined` | Build the combined tax + housing database from `module3.sqlite` and the HPD counts, one row per building (`COMBINED_DB=path`) |
| `make check-bills` | Compare the computed tax of every lot with what DOF charged |
| `make subsets` | Regenerate every CSV, including housing and crossover, from the combined database (`NYC_COMBINED_SQLITE=path`) |
| `make catalog` | Regenerate `site/catalog.json` |
| `make tax-roll` | Run the five-stage FY2026 tax roll pipeline (needs `pip install .[etl]`) |
| `make public-db` | Optional. Write `module3.public.sqlite`, the parcel database without the `owner` column |

## Refreshing the data

`make refresh` (script: `etl/refresh.py`) keeps the extracts current without a full rebuild every time.

```bash
make refresh-dry                                    # feed check and plan, builds nothing
make refresh PYTHON=/path/to/venv/bin/python        # needs pandas, pyarrow, geopandas (pip install .[etl])
```

1. **Freshness.** Socrata `rowsUpdatedAt` for `8y4t-faws`, `64uk-42ks`, `tesw-yqqr`, `kj4p-ruqc`, `rgyu-ii48`, `muvi-b6kx`, `y7az-s7wc` and the HPD feeds `wvxf-dwi5` and `59kj-x8nc`; Last-Modified/ETag for the five DOF rolling-sales workbooks (nyc.gov may refuse the HEAD request, then the feed is re-checked after 30 days). Compared with the committed `etl/refresh_state.json`. Nothing changed: exit 0, nothing built. ACS tract demographics and NTA boundaries are pinned vintages, not feeds.
2. **Only what changed.** A tax feed change re-downloads those feeds and runs `etl/tax_roll` stages 1 to 5, then the combined join, `build_subsets.py` and the catalog. A housing change runs only the HPD count, the join, the housing and crossover subsets and the catalog.
3. **Validation, exit nonzero on failure** (state file untouched, so the next run retries): roll year matches `etl/dof_reference.json`; parcel count in 1.0M to 1.3M and within 3% of the last run; billable AV by class within 0.5% of DOF Table 4; net tax within 3% of DOF net levy billed; at least 99% of open violations match a building; the privacy and consistency tests pass against the bundle; no owner string appears in any per-parcel CSV.
4. **Output.** `dist/nyc-civic-data-<date>/` with `datasets/`, `site/catalog.json`, `MANIFEST.json` and `SHA256SUMS`. The parcel database is built in the work directory and is not copied into the bundle or committed; the bundle holds its LFS pointer and the manifest records its sha256. Add `--publish` to copy datasets, catalog and pointer into this checkout (still uncommitted: upload the LFS object before pushing). Logs append to `dist/refresh.log`.
5. **How long it takes.** Measured on the desktop (4 feeds unchanged, downloads already on disk, `--force`): tax_roll stages 1 to 5 about 11 minutes (39 minutes when the machine was short of memory), combined join about 1 minute, subsets and catalog about 2 minutes, tests seconds. A housing-only refresh takes about 1 minute. A fresh download of every feed adds about 35 minutes (the original stage 1 took 08:06 to 08:40). No change: about 15 seconds of freshness checks.
6. **Idempotent.** A second run with unchanged feeds does nothing. `--force` rebuilds from existing downloads, `--force --redownload` starts from scratch.

When the pipeline moves to a new fiscal year, update `etl/dof_reference.json` (DOF figures) and the README headline numbers; the refresh warns when the README numbers no longer match.

**Housing facts.** `etl/crossover/fetch_hpd.py` asks NYC Open Data for counts per lot and writes `etl/crossover/hpd_counts.csv.gz`, with the feed dates and totals in `hpd_counts.json`. Both are committed, so the published extracts can be rebuilt exactly. A rerun gives newer counts, because HPD updates violations daily.

**CI.** GitHub Actions runs the tests, checks that no published column is empty and that the joins hold, then rebuilds every extract and compares it with the committed file.

**Scheduling.** Draft systemd user units for the thinkpad (weekly, not installed or enabled) are in `deploy/`.

## Docs

- [Data dictionary](docs/DATA_DICTIONARY.md): every file, column, unit, source and caveat
- [Architecture](docs/ARCHITECTURE.md): the ETL DAG, join key graph and layer boundaries
- [Sourcing and provenance](docs/SOURCING_AND_PROVENANCE.md): every upstream feed, identifier and known gotcha
- [Legal and privacy](docs/LEGAL_AND_PRIVACY.md): what is published, what is redacted, takedown workflow

## Privacy

`module3.sqlite` is published with the DOF `owner` column intact. This is a maintainer decision. The column is the public record exactly as NYC Finance publishes it on NYC Open Data (Property Valuation and Assessment Data, `8y4t-faws`), and about 813,000 of its 1,145,314 owner strings do not match the corporate-entity rule in `etl/crossover/build_subsets.py`, so the file holds on the order of 800,000 natural-person homeowner names next to their property addresses. Do not use it to contact, target or harass anyone. Corrections and takedown requests go through the workflow in [`docs/LEGAL_AND_PRIVACY.md`](docs/LEGAL_AND_PRIVACY.md#5-upstream-agency-correction-and-takedown-workflow).

If you do not need owner strings, run `make public-db`. It writes `module3.public.sqlite`, a copy with `owner` dropped and an integer `is_corporate_owner` flag added.

The CSV and JSON extracts under `datasets/` never carry owner strings, and no tenant or complainant identity is committed anywhere. Building tables carry `is_corporate_owner` instead. `tests/test_catalog_and_subsets.py` enforces this.

## Known data caveats

- **How `module3.sqlite` compares with DOF.** It is built by `etl/tax_roll` from the FY2026 final roll (`8y4t-faws`, `year='2026'`, `period='3'`, FIN* values; FIN* and CUR* agree on every row), taxing `txbtot - txbextot` at the FY2026 class rates and subtracting the TAXYR 2026 4Q abatement snapshot (`rgyu-ii48`). Against DOF's *Annual Report on the NYC Property Tax, FY2026*, Table 4 ($ millions):

  | Class | Billable AV | DOF | Net tax | DOF net levy billed | Abatements | DOF |
  | --- | ---: | ---: | ---: | ---: | ---: | ---: |
  | 1 | 26,947.5 | 26,947.4 | 5,296.4 | 5,306.9 | 50.8 | 50.7 |
  | 2 | 119,291.9 | 119,291.9 | 14,057.5 | 13,880.3 | 785.4 | 962.3 |
  | 3 | 28,313.9 | 28,313.9 | 3,117.2 | 3,145.0 | 27.9 | 0.0 |
  | 4 | 133,962.2 | 133,962.3 | 13,841.3 | 13,852.1 | 691.2 | 679.9 |
  | Total | 308,515.5 | 308,515.5 | 36,312.4 | 36,184.2 | 1,555.3 | 1,692.9 |

  Gross tax before abatements is $37,863.2M against DOF's levy less STAR of $37,877.2M. The remaining gaps: the abatement dataset carries $137.6M less than DOF's abatement line, mostly in class 2 ($176.9M), which is why class 2 net tax runs 1.3% high. Reconciled against DOF Table 5 (abatements by type), the whole gap is one program: **SCRIE/DRIE** (senior and disability rent increase exemption, paid to landlords as a tax abatement) is $181.2M in DOF's Table 5, $153.0M of it on class 2 rentals, and `rgyu-ii48` carries none of it. No parcel-level SCRIE/DRIE dataset is published on NYC Open Data (checked the Socrata catalog, DOF Annual Report and the exemption/abatement detail files), so it cannot be added without guessing and is not. Every other type ties within $1M except ICAP (+$12.9M here) and a $27.9M Con Edison abatement on class 3 that `rgyu-ii48` carries and DOF's table does not. Brooklyn Bridge Park is included ($25.4M, DOF $25.4M). Consequence: net tax and `monthly_tax_per_unit` for class 2 rentals that receive SCRIE/DRIE are overstated, and the abatement counts in the crossover files undercount them; STAR sits in `txbextot` as an assessed-value exemption while bills apply it as a capped credit, so STAR homes come out up to ~$150 low against their bills; and lots that hold records in two classes are labelled with the class of their largest record, which moves a little tax between class rows. Rolling sales (`sale_price`, `sale_date`) are the DOF rolling-sales files current at build time, not FY2026. Tract demographics are ACS 2019-2023; the Census API now needs a key (`CENSUS_API_KEY`), and this build reused the tract table of the previous database, which has the same ACS vintage.
- **DOF's own FY2026 figures.** NYC Department of Finance, *Annual Report on the NYC Property Tax, FY2026* (Fast Facts and Table 4): levy $37,976.6M, net levy billed after abatements and STAR $36,184.2M. Net levy over taxable market value: class 1 $5,306.9M on $781.3B (0.68%), class 2 $13,880.3M on $395.1B (3.51%), class 3 $3,145.0M on $63.2B (4.98%), class 4 $13,852.1M on $334.8B (4.14%). Class 2 pays about 5.2 times the class 1 effective rate.
- **Effective rates in the rollups include exempt property in the denominator.** `weighted_effective_rate` in `tax_class_summary.csv` and `borough_property_summary.csv` is total net tax over total market value of every parcel, including fully exempt ones. DOF excludes fully exempt property. The gap is largest for class 4 (2.19% for subclass 4 here, 4.14% from DOF). Over lots with billable value only, the database gives class 1 0.677% and class 2 3.558% (DOF: 0.679% and 3.513%).
- **Earlier versions of the database and rollups.** Until December 2026 the published `module3.sqlite` (1,085,019 parcels) mixed rolls (market values matched the FY2023 roll for 260 of 300 sampled parcels, none FY2026), used FY2021-23 class rates, did not subtract partial exemptions, dropped tax subclasses 1A-1D and 4A, kept one assessment record per lot, and labelled rental buildings `coop`. Before that, the tax rollups came from a `combined.sqlite` (1,101,373 parcels, $53.95B net tax) that taxed fully exempt parcels. All files that depend only on the parcel database have been regenerated from the FY2026 rebuild, and `tests/test_catalog_and_subsets.py` checks their totals against it.
- **Harassment counts.** `harassment_findings` counts HPD cases whose finding is "After Inquest" or "After Trial": 339 citywide. HPD records "No Harassment" in the same field (8,268 cases), and releases before 0.1.0rc1 counted those too. Do not use the harassment columns from those copies.
- **Housing and crossover extracts.** Tax columns come from `module3.sqlite`, housing counts from HPD's feeds, joined per building (see `etl/crossover/README.md`). HPD files condo violations under the condo's billing lot (7501 and up), which the assessment roll does not carry, so they are matched through the condo number (58,551 open class B/C violations). 1,052 of 1,999,520 open violations sit on lots that are not on the FY2026 roll. `open_bc` counts HPD's violation status "Open", which includes old violations the owner may have fixed but never certified. Abatement counts in these files omit SCRIE/DRIE.
- **Where the computed tax misses the bill.** `net_tax` is worked out from the final roll. `etl/tax_roll/check_bills.py` compares it with DOF's posted charges (`scjx-j6np`, extract of 2026-02-21). 9.7% of billed lots are off by $25 or more:
  - **Changed after the roll (41,116 lots, computed $389M too high).** The roll matched DOF's first bill, then DOF changed the account, for example an assessment cut or an exemption granted late. The effect is largest on **new rental buildings**. 101 Lincoln Avenue in the Bronx computes to $9.8M and was billed $0.13M. Look up the bill before writing about one building.
  - **Exempt lots that still pay (1,651 lots, $285M).** Subsidized housing and similar lots have no taxable value on the roll, but DOF bills them shelter rent or a payment in lieu of tax. `net_tax` is 0 for them.
  - **Everything else (57,787 lots).** Mostly STAR homes, about $150 to $300 a year too low.
- **`property_type`.** Co-ops are DOF building classes C6, C8, CC, D0, D4, DC and R9; every other C and D class (except CM, mobile homes) is `rental`, and RR (condominium rentals) is `rental`. The rebuild has 144,548 `rental` and 7,448 `coop` lots.
- **421-a flag.** 421-a is an exemption, so it comes from DOF's exemption file (`muvi-b6kx`), not the abatement file. `has_421a` is 1 for the 421-a exemption codes, including construction-period ones, and `exemption_421a_value` is the exempt taxable assessed value. The successor programs 467-m and 485-x are not included; look for them in `exemption_codes`. Before 0.1.0rc2 the flag was 0 on every row.
- **Units.** A condo apartment lot counts as 1 unit (`units_source = condo_unit`). Commercial, parking and storage lots have no unit count. `monthly_tax_per_unit` is for whole buildings only and stays blank for condo apartments.
- **Sales.** DOF repeats the whole price of a package sale on every lot in it. `sale_lot_count` counts lots on the same block with the same price and date, and `sale_scope` marks them `multi_lot` (5,151 of 52,938 records). A few are separate sales that happen to match, and packages across several blocks are missed. A co-op sale (`coop_unit`) is one apartment, while the tax on that row is the whole building's: never divide one by the other. The sales benchmarks use arms-length sales only and leave out package sales.
- **Heat complaints are not published.** `heat_complaints` is zero on every row of the housing join the extracts are built from, so the former `heat_complaints` and `total_heat_complaints` columns were all zero. They have been removed from the housing and crossover extracts rather than published as zero complaints.

## Citing

See [`CITATION.cff`](CITATION.cff). Please cite the upstream agencies as well.
