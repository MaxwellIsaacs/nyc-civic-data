# etl/tax_prep

Tooling behind letspaytaxes.nyc: match a taxpayer to local aid. The 2019 list of free tax prep sites and its fetcher are in `archive/tax_prep_2019/`. No intake data is stored; everything runs in memory.

```bash
python3 resource_matcher.py --demo                                           # synthetic profile
python3 resource_matcher.py --form intake.json
```

- `resource_matcher.py`: Python port of the TypeScript matcher. Hard filters first (undocumented taxpayers only see resources that serve them, age bounds, English proficiency), then weighted signals for language, borough, dependents, veteran status and disability.
- `datasets/tax_prep_and_aid/resources.json`: 58 curated organizations tagged against 13614-C fields.

The 377-field AcroForm mapping for the IRS Form 13614-C PDF lives in the letspaytaxes app and is not copied here yet.
