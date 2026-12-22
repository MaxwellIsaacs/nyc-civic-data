# Sourcing, Upstream Registry, and Hard-Won NYC Open Data Gotchas

Every figure in `nyc-civic-data` traces directly to an official New York City, New York State, federal, or published academic primary record. We do not scrape private real-estate portals, purchase commercial data-broker lists, or commingle user-submitted anecdotes with public filings.

```mermaid
flowchart LR
    S1["NYC Open Data SODA v2 (24 Active 4x4 Views)"] --> V["Schema & Freshness Gate"]
    S2["NYC DOF Rolling Sales & 421-a Releases (XLSX)"] --> V
    S3["NYC DCP PLUTO & NTA2020 Releases"] --> V
    S4["US Census ACS5 & Batch Geocoder"] --> V
    S5["NYS Senate OpenLeg API v3 & FEA Statutes"] --> V
    S6["NYC CFB Bulk, DCWP VITA, IRS 13614-C"] --> V
    S7["MTA Keyless GTFS-RT (LIRR & MNR Protobuf)"] --> V
    V --> N["Canonical Normalizers (pkg/nyc_civic)"]
    N --> P["Provenance Stamp (source_dataset, source_pk, source_row_url, source_timestamp)"]
```

---

## Master Upstream Source Registry (34 Public Feeds)

For any NYC Open Data Socrata 4x4 identifier below, fetch live JSON rows at `https://data.cityofnewyork.us/resource/<4x4>.json` or inspect view metadata and `rowsUpdatedAt` at `https://data.cityofnewyork.us/api/views/<4x4>.json`.

### A. Property Taxes, Valuation, Land Use, and Fiscal Flows

| Canonical Slug | Official Dataset / Publication | Agency / Publisher | Identifier / Endpoint | Cadence | Primary Join Key |
| --- | --- | --- | --- | --- | --- |
| `dof_pvad_rpad` | Property Valuation and Assessment Data (Tax Classes 1, 2, 3, 4) | NYC Dept. of Finance (DOF) | Socrata `8y4t-faws` (`year='2026'`, `period='3'`) | Annual / Roll | `parid` -> `bbl` |
| `dof_abatements` | Property Abatement Detail | NYC DOF | Socrata `rgyu-ii48` | Monthly | `parid` -> `bbl` |
| `dof_exemptions` | Property Exemption Detail | NYC DOF | Socrata `muvi-b6kx` | Monthly | `parid` -> `bbl` |
| `dof_exemption_codes` | Exemption Classification Codes | NYC DOF | Socrata `myn9-hwsy` | As amended | `exmp_code` |
| `dof_j51` | J-51 Exemption and Abatement (Current & Historical) | NYC DOF | Socrata `y7az-s7wc` | Quarterly | `(boro, block, lot)` -> `bbl` |
| `dof_421a` | 421-a Tax Exemption Benefit Rolls | NYC DOF | `nyc.gov/site/finance/property/benefits-421a.page` | Annual | `(boro, block, lot)` -> `bbl` |
| `dcp_pluto` | Primary Land Use Tax Lot Output (PLUTO) | NYC Dept. of City Planning (DCP) | Socrata `64uk-42ks` & DCP versioned release (`26v1`) | Quarterly | `bbl`, `ct2020`, `nta2020` |
| `dcp_nta2020` | 2020 Neighborhood Tabulation Areas (NTA) | NYC DCP | Socrata `t4u8-ceg4` (GeoJSON) | Decennial | `nta2020` |
| `dof_rolling_sales` | NYC Rolling Sales (5 Borough XLSX Workbooks) | NYC DOF | `nyc.gov/assets/finance/downloads/pdf/rolling_sales/` | Monthly | `(borough, block, lot)` -> `bbl` |
| `nyc_adopted_budget` | FY2026 Adopted Expense Budget Resolution (Schedule A) | NYC Council Finance Division | `council.nyc.gov/budget/fy2026/` | Annual | `agency_code` |
| `cuny_islg_drain` | *Fiscal Flow Between NYC and Albany* (SFY 2021-22) | CUNY Institute for State & Local Governance | `islg.cuny.edu/resources/fiscal-flow-nyc-albany` | Periodic | Fiscal flow ledger |
| `fea_1975_ledger` | NYS Financial Emergency Act for The City of New York & MAC Reports | NYS Legislature / FCB | L. 1975, ch. 868 (as amended through 2033) | Historical / Statutory | Chronological ledger |

### B. Rental Housing Enforcement, Deeds, Mortgages, and Accountability

| Canonical Slug | Official Dataset / Publication | Agency / Publisher | Identifier / Endpoint | Cadence | Primary Join Key |
| --- | --- | --- | --- | --- | --- |
| `hpd_registrations` | Multiple Dwelling Registrations | NYC HPD | Socrata `tesw-yqqr` | Daily | `(boroid, block, lot)` -> `bbl`, `registrationid` |
| `hpd_contacts` | Registration Contacts (Corporate Owners, Officers, Agents) | NYC HPD | Socrata `feu5-w2e2` | Daily | `registrationid` |
| `hpd_buildings` | Buildings Subject to HPD Jurisdiction (`legalclassa` units) | NYC HPD | Socrata `kj4p-ruqc` | Monthly | `(boroid, block, lot)` -> `bbl` |
| `hpd_violations` | Housing Maintenance Code Violations (Classes A, B, C, I) | NYC HPD | Socrata `wvxf-dwi5` | Daily | `violationid`, `bbl` |
| `hpd_complaints` | Complaints and Problems (Complaint Header Projection) | NYC HPD | Socrata `ygpa-z7cr` | Monthly | `complaintid`, `bbl` |
| `hpd_complaint_problems` | Complaints and Problems (Problem-Level Projection) | NYC HPD | Socrata `ygpa-z7cr` | Monthly | `problemid`, `complaintid` |
| `hpd_litigations` | Housing Litigations (Heat, Comprehensive, 7A, Harassment) | NYC HPD | Socrata `59kj-x8nc` | Daily | `litigationid`, `bbl` |
| `dob_violations` | DOB Violations (BIS-Era Building Violations) | NYC Dept. of Buildings (DOB) | Socrata `3h2n-5cm9` | Daily | `isn_dob_bis_viol`, `bbl` |
| `dob_ecb` | DOB ECB Violations (OATH-Adjudicated Construction/Safety) | NYC DOB | Socrata `6bgk-3dad` | Daily | `isn_dob_bis_extract`, `bbl` |
| `dob_complaints` | DOB Complaints Received | NYC DOB | Socrata `eabe-havv` | Daily | `complaint_number`, `bin` |
| `oath_hearings` | OATH Hearings Division Case Status | NYC OATH | Socrata `rjte-hkhv` (family `jz4z-kudi`) | Daily | `ticket_number`, `bbl` |
| `oath_ecb` | OATH ECB Hearings View | NYC OATH | Socrata `a3tu-zh2h` | Daily | `ticket_number` |
| `acris_master` | ACRIS Real Property Master (Recorded Instruments) | NYC DOF | Socrata `bnx9-e6tj` | Weekly | `document_id` |
| `acris_legals` | ACRIS Real Property Legals (Document-to-Parcel Links) | NYC DOF | Socrata `8h5j-fqxa` | Weekly | `document_id`, `bbl` |
| `acris_parties` | ACRIS Real Property Parties (Grantors, Grantees, Borrowers) | NYC DOF | Socrata `636b-3b5g` | Weekly | `document_id` |
| `acris_mortgages` | ACRIS Mortgages View | NYC DOF | Socrata `qjp4-ri2f` | Weekly | `document_id`, `bbl` |
| `marshals_evictions` | NYC Marshals Executed Evictions | NYC Dept. of Investigation (DOI) | Socrata `6z8x-wfk4` | Daily | `docket_number`, geocoded `bbl` |
| `311_housing` | 311 Service Requests (Filtered to 12 Housing Types) | NYC OTI / 311 | Socrata `erm2-nwe9` | Daily | `unique_key`, normalized `bbl` |
| `cfb_donations` | Follow the Money Bulk Campaign Contributions (4 Cycles) | NYC Campaign Finance Board | `nyccfb.info` bulk CSVs | Monthly | Exact normalized contributor name |

### C. Census, Statutory Law, Taxpayer Aid, and Regional Transit

| Canonical Slug | Official Dataset / Publication | Agency / Publisher | Identifier / Endpoint | Cadence | Primary Join Key |
| --- | --- | --- | --- | --- | --- |
| `census_acs5` | American Community Survey 5-Year Estimates (`B19013`, `B03002`, `B25064`, `B25003`) | US Census Bureau | `api.census.gov/data/2023/acs/acs5` | Annual | `ct2020` (`11`-digit GEOID) |
| `census_geocoder` | US Census Public Address Batch Geocoder | US Census Bureau | `geocoding.geo.census.gov/geocoder/` | On-demand | Street address + ZIP |
| `dof_property_charges` | DOF: Property Charges Balance (used only to check computed tax) | NYC DOF | Socrata `scjx-j6np` | Quarterly extracts, stacked: filter on `extractdt` | `parid` (BBL) |
| `dcwp_vita_sites` | NYC Free Tax Prep (VITA) Sites | NYC DCWP | Socrata `5kqf-fg3n` / Data.gov `nyc-free-tax-prep-sites` | Frozen: rows last updated 2019-07-24 (2019 season). Archived in `archive/tax_prep_2019/` | `site_name`, `zip` |
| `irs_form_13614c` | IRS Form 13614-C Intake/Interview & Quality Review Sheet | Internal Revenue Service | Official 6-page AcroForm PDF (`377` named fields) | Annual | AcroForm XFA/field path |
| `nys_openleg_v3` | Consolidated Laws of New York (`RPTL`, `TAX`, `MDL`, `RPAPL`, `PHF`) | NYS Senate | `legislation.nysenate.gov/api/3/laws/{LAW_ID}` | Continuous | Canonical `STATUTE_CITE` |
| `mta_gtfs_rt` | LIRR & Metro-North Keyless GTFS-Realtime Feeds | MTA | `api-endpoint.mta.info/Dataservice/mtagtfsfeeds/lirr%2Fgtfs-lirr` & `mnr%2Fgtfs-mnr` | Real-time (15-30s) | `trip_id`, `stop_id`, ext `1005` |

---

## Hard-Won NYC Open Data Gotchas

Anyone building directly on NYC and NYS public feeds will eventually trip over silent data traps that produce wildly wrong numbers without throwing a single HTTP or SQL error. Every pipeline in `nyc-civic-data` encodes explicit defenses against the eleven gotchas below.

### 1. Silent Retirement of Socrata 4x4 Identifiers

NYC agencies periodically replace Socrata datasets under brand-new 4x4 identifiers while leaving the old endpoints online and frozen years in the past.

- **DOF Property Valuation (RPAD / PVAD):** Legacy tutorials and older `nycdb` configurations reference `yjxr-fw8i`. That view is frozen. Always use **`8y4t-faws`** (*Property Valuation and Assessment Data Tax Classes 1,2,3,4*), and explicitly filter to a single roll (`year='2026' AND period='3'` for the FY2026 final roll), because `8y4t-faws` stacks every tentative and final roll since 2023 (`11.7M+` cumulative rows).
- **HPD Complaints and Problems:** Legacy pipelines ingest `uwyv-629c` (Complaints) and `a2nx-4u46` (Problems). Both were retired upstream when HPD merged them into **`ygpa-z7cr`**. Both our `hpd_complaints` (deduplicated by `complaintid`) and `hpd_complaint_problems` (keyed by `problemid`) projections read from `ygpa-z7cr`.

### 2. Taxable Billable AV Is `txbtot - txbextot`, Summed Over Every Record on the Lot

In DOF's `8y4t-faws` roll, `txbtot` is taxable assessed value *before* exemptions. Fully exempt properties (public schools, NYCHA developments, churches, hospitals, parks) carry a positive `txbtot` with an equal or larger `txbextot`, and partially exempt ones (abatement-era 421-a, J-51, senior and veteran exemptions, STAR) carry a smaller one.

- **Impact if unhandled:** Multiplying `txbtot * class_tax_rate` bills billions of phantom dollars to City Hall and Central Park and overtaxes every partially exempt parcel.
- **Pipeline rule:** `taxable_assessed = max(txbtot - txbextot, 0)`, read from the FIN* columns of the final roll (`period='3'`; `period='1'` is the tentative roll and has FIN* = 0). Summed by class over the FY2026 roll this equals the "Assessment Roll" line of DOF's FY2026 Annual Report Table 4 (26,947.4 / 119,291.9 / 28,313.9 / 133,962.3 $M).
- **One lot, several records.** A BBL can carry a base record (`rectype='1'`, blank `easement`), easement records and REUC sub-idents (`rectype='3'`, utility equipment), sometimes in different tax classes. Together they hold about $9.9B of billable AV. Sum them into the lot and tax each at its own class rate; keeping one record per BBL drops that value.
- **STAR.** `txbextot` includes STAR as an assessed-value exemption, while bills apply STAR as a capped tax credit. Taxing `txbtot - txbextot` therefore understates tax on STAR homes by the cap difference (about $14M citywide; up to ~$150 on a sampled bill).
- **Subclasses.** `taxclass` values include `1A`-`1D` and `4A` as well as `2A`-`2C`. They are taxed at their class rate and must not be filtered out.

### 3. `has_421a` Exemptions vs. `total_abatement_amount` Bill Credits

New York tax law draws a strict statutory boundary between an **exemption** (which reduces `taxable_assessed` value before the class tax rate is applied) and an **abatement** (a direct dollar credit subtracted from `gross_tax` at the bottom of the bill).

- **421-a is an exemption, not an abatement.** Its dollar subsidy already appears inside the gap between `assessed_value` and `taxable_assessed` (sourced from DOF Exemption Detail `muvi-b6kx`, flagged by `has_421a = 1` from the codes in `EXEMPTION_CODES_421A`). It does **not** appear as an abatement credit in `total_abatement_amount` unless the parcel also carries a separate abatement code.
- **J-51 spans both.** Historically, J-51 granted both an assessed-value exemption (on rehabilitation value increases) and an annual tax-bill abatement credit; the reformed J-51 R program (`RPTL § 467-m`) operates through DOF exemption case rolls (`muvi-b6kx`).
- **Deduplication rule:** In `rgyu-ii48` (Abatement Detail), `tccode` is free-form text (`"J51"` prefix; no 421-a code ever appears there). In `muvi-b6kx` (Exemption Detail), rows repeat across roll years and periods; filter to the same `year`/`period` as the PVAD roll. Abatement Detail is one snapshot per quarter keyed by `taxyr` (fiscal year) and `period` (`1Q`-`4Q`); the newest extract is already the next fiscal year, so pin `taxyr` (the pipeline uses `taxyr='2026' AND period='4Q'`).

### 4. Richmond County (Staten Island) Is Excluded from ACRIS

NYC DOF's Automated City Register Information System (`bnx9-e6tj`, `8h5j-fqxa`, `636b-3b5g`, `qjp4-ri2f`) covers Manhattan, the Bronx, Brooklyn, and Queens (Boroughs `1` through `4`) **only**. Real-property deeds and mortgages in Staten Island (Borough `5`, Richmond County) are recorded separately by the Richmond County Clerk.

- **Impact if unhandled:** Joining ACRIS deeds or mortgages onto a citywide parcel table silently treats all `~130,000` Staten Island lots as having zero recorded deeds and zero mortgages.
- **Pipeline rule:** For any BBL starting with `'5'`, deed and mortgage lookup helpers return an explicit `excluded_richmond_county` sentinel rather than `NULL` or `$0`. For arms-length residential sales across all five boroughs, use DOF's five-borough Rolling Sales workbooks (`rollingsales_statenisland.xlsx` includes Richmond County; note that every DOF Rolling Sales `.xlsx` has 4 decorative title rows requiring `header=4`).

### 5. HPD Violations: `violationstatus` vs. `currentstatus` (and Class `I`)

In `wvxf-dwi5`, HPD publishes two easily confused status columns:

- **`violationstatus`:** Binary lifecycle flag (`Open` or `Close`). Use `violationstatus = 'Open'` when counting active unresolved violations.
- **`currentstatus` / `currentstatusid`:** Granular administrative stage (`NOV SENT`, `CIV14 MAIL`, `VIOLATION WILL BE REINSPECTED`, `CERTIFICATION INVALID`, `VIOLATION DISMISSED`, `VIOLATION CLOSED`). Filtering on `currentstatus` strings misses active open violations sitting in certification review or reinspection queues.
- **Hazard classes:** HPD violations carry four classes, not three: `A` (non-hazardous), `B` (hazardous), `C` (immediately hazardous, such as lead paint, lack of heat/hot water, rodents, or structural hazards), and `I` (information orders, vacate orders, and harassment/litigation orders). Naive `WHERE class IN ('A','B','C')` filters drop vacate orders.

### 6. Year-`9999` Socrata Dates, Offset Timeouts, and Duplicate Batch Keys

Socrata SODA v2 endpoints exhibit three operational hazards on multi-million-row tables:

- **Sentinel and typo years:** Upstream agency clerks frequently enter `9999-12-31`, `2099-01-01`, or `0202-05-14` in date columns (`approveddate`, `currentstatusdate`, `certifieddate`). Naive watermark queries (`SELECT max(currentstatusdate)`) latch onto `9999-12-31` and permanently blind future delta pulls! Always bound watermarks to `<= CURRENT_DATE + INTERVAL '1 day'`.
- **Offset collapse:** `$offset` above `100,000` causes Socrata servers to scan and discard rows on every request, timing out or skipping records as concurrent edits shift offsets. Always paginate by Socrata's internal row identifier: `$select=*,:id&$order=:id&$where=(...) AND (:id > '<last_id>')`.
- **Duplicate primary keys inside one batch:** Socrata views occasionally emit the same business primary key twice in a single page. PostgreSQL throws `ON CONFLICT DO UPDATE command cannot affect row a second time` unless you deduplicate each Python batch by primary key (keeping the last occurrence in `:id` order) before `jsonb_to_recordset`.

### 7. Split `(boroid, block, lot)` in `tesw-yqqr` and Missing BBLs in `eabe-havv`

- **HPD Registrations (`tesw-yqqr`):** Does not ship a 10-digit `bbl` column. It ships separate `boroid` (1 digit), `block` (unpadded integer), and `lot` (unpadded integer) columns in mixed/CamelCase. Always construct the BBL via `nyc_civic.bbl.join_bbl(boroid, block, lot)` (`f"{int(boro):1d}{int(block):05d}{int(lot):04d}"`).
- **DOB Complaints (`eabe-havv`):** Ships house number, street name, and 7-digit `bin` (Building Identification Number) with **no BBL column at all**, and recycles `complaint_number` across DOB batch runs. Deduplicate to the latest run per `complaint_number` and resolve BBLs via `bin` or normalized address lookup.

### 8. Condo Billing Lots (`7501+`) vs. Condo Unit Lots (`1001+`)

NYC DOF assesses individual condominium apartments on unit lots (`lot >= 1001`, building class `R1`-`R9` / `RB`-`RZ`), while DCP PLUTO and HPD often record the physical building footprint on a single condominium **billing BBL** (`lot` between `7501` and `7599`).

- Joining unit-level DOF tax bills (`8y4t-faws`) directly to lot-level PLUTO (`64uk-42ks`) on `bbl` drops latitude, longitude, census tract (`ct2020`), and `nta2020` for hundreds of thousands of condo units unless you backfill geography via `condo_no` or block-level condo billing lot mapping (`is_condo_unit_lot` in `pkg/nyc_civic/bbl.py`).
- HPD violations and litigation for a condo also sit on the billing lot. A plain BBL join does not fail, it reports zero violations for every condo. `module3.sqlite` ships the bridge as `condo_billing_lots`; PLUTO condo numbers repeat across boroughs, so prefix the borough digit.

### 9. 311 Unnormalized BBLs and Multi-Call Inflation (`erm2-nwe9`)

- **Unnormalized BBL strings:** 311 `bbl` values arrive with trailing `.0` float artifacts, leading spaces, `0000000000` placeholders, or borough digits inconsistent with the borough column. Pass every 311 BBL through `normalize_bbl()` and reject invalid sentinels to `NULL`.
- **Reporter propensity & duplication:** One boiler failure in a 60-unit Bronx walkup routinely generates 40 separate 311 requests across `HEAT/HOT WATER`, `PLUMBING`, and `UNSANITARY CONDITION` on the same weekend. Never sum raw 311 counts alongside HPD inspector-verified violations (`wvxf-dwi5`) without labeling 311 counts as unverified service-request volume, and always filter `erm2-nwe9` server-side to the 12 housing complaint types rather than downloading 35M+ noise/parking rows.

### 10. OATH / DOB ECB Cross-Agency Penalty Double-Counting (and `penalityimposed`)

The same DOB-issued safety violation appears in **three** separate Socrata datasets:

1. `dob_ecb` (`6bgk-3dad`), where the penalty column is literally misspelled **`penalityimposed`** upstream.
2. `oath_hearings` (`rjte-hkhv` / `jz4z-kudi`), where `penaltyimposed` is spelled correctly (and where upstream dropped `respondentfirstname`, stuffing full names into `respondentlastname`).
3. `oath_ecb` (`a3tu-zh2h`), a filtered view of the OATH case-status family.

**Pipeline rule:** Never sum penalties across `dob_ecb`, `oath_hearings`, and `oath_ecb` for the same building. Use `oath_hearings.penaltyimposed` as the single authoritative penalty ledger (do not add `totalviolationamount` and `balancedue` together), and exclude `oath_ecb` from BBL rollups.

### 11. Census Tract Collisions Across NYC's Five Counties

Tract numbers (`000100`, `001800`, `010500`) repeat in Manhattan (`061`), Brooklyn (`047`), Queens (`081`), the Bronx (`005`), and Staten Island (`085`). Joining PLUTO to Census ACS on a 6-digit tract string scrambles neighborhood incomes across boroughs. Always join on the full **11-digit `ct2020` GEOID** (`"36" + 3-digit_county_fips + 6-digit_tract`).

### 12. Metro-North GTFS-RT Repeated Protobuf Extension Field `1005`

Both LIRR and Metro-North extend GTFS-Realtime `StopTimeUpdate` messages using private proto2 extension tag `1005` (`MtaRailroadStopTimeUpdate`, carrying `track` in tag `1` and `train_status` in tag `2`).

- While LIRR packs `track` and `train_status` inside a single `1005` sub-message, **Metro-North emits multiple separate `1005` wire blocks on the same `StopTimeUpdate`** (one `1005` block containing `track`, followed by a second `1005` block containing `train_status`).
- Standard single-field decoders overwrite the first block with the second, losing platform track assignments at Grand Central. Our decoder in `etl/transit/` merges all repeated `1005` wire blocks per stop so both `track` and `train_status` survive intact.
