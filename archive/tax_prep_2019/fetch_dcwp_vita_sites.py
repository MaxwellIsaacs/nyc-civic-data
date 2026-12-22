#!/usr/bin/env python3
"""Fetch the NYC DCWP "Free Tax Prep Sites" dataset (Socrata 5kqf-fg3n) and write normalized JSON + CSV.

Standard library only. Retries transient 5xx. Works offline with --from-file.
NOTE: the upstream dataset's rows were last refreshed in 2019 (metadata rowsUpdatedAt), so
treat site lists as a starting point and confirm hours and status with the provider.

Usage:
  python3 fetch_dcwp_vita_sites.py --out-dir out/
  python3 fetch_dcwp_vita_sites.py --from-file raw.json --out-dir out/
  python3 fetch_dcwp_vita_sites.py --dry-run          # print the URL and exit
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DATASET = "5kqf-fg3n"
URL = f"https://data.cityofnewyork.us/resource/{DATASET}.json?$limit=5000"
FIELDS = [
    "site_key", "status", "provider", "site_name", "address", "borough", "zip", "phone", "website",
    "income_limit", "languages", "itin", "self_employed", "amended_return", "prior_year", "aarp",
    "appointment_or_walk_in", "open_date", "close_date", "bbl", "nta", "latitude", "longitude",
]
# Upstream `postcode` and `ada_accessible` are empty on every row. The ZIP is recovered from
# `mappedaddress` ("89-17 139th Street, Queens NY, 11435"); `ada_accessible` is not published.
MAPPED_ZIP = re.compile(r",\s*(\d{5})\s*$")


def fetch(url: str, tries: int = 4) -> list[dict]:
    last: Exception | None = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "nyc-civic-data/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = e
            time.sleep(2 ** i)
    raise SystemExit(f"fetch failed after {tries} tries: {last}")


def clean(v: object) -> str:
    return str(v or "").strip().strip('"').strip()


def zip_code(r: dict) -> str:
    z = clean(r.get("postcode"))
    if z:
        return z
    m = MAPPED_ZIP.search(clean(r.get("mappedaddress")))
    return m.group(1) if m else ""


def normalize(r: dict) -> dict:
    addr = " ".join(x for x in (clean(r.get("building")), clean(r.get("street")), clean(r.get("unit"))) if x)
    return {
        "site_key": clean(r.get("sitekey")), "status": clean(r.get("sitestatus")),
        "provider": clean(r.get("providername")), "site_name": clean(r.get("sitename")),
        "address": addr, "borough": clean(r.get("borough")), "zip": zip_code(r),
        "phone": clean(r.get("phone")), "website": clean(r.get("website")),
        "income_limit": clean(r.get("incomelimit")), "languages": clean(r.get("l1")),
        "itin": clean(r.get("itin")), "self_employed": clean(r.get("selfemployed")),
        "amended_return": clean(r.get("amendedreturn")), "prior_year": clean(r.get("prioryear")),
        "aarp": clean(r.get("aarp")), "appointment_or_walk_in": clean(r.get("s1")),
        "open_date": clean(r.get("opendateiso")), "close_date": clean(r.get("closedateiso")),
        "bbl": clean(r.get("bbl")), "nta": clean(r.get("nta")),
        "latitude": clean(r.get("latitude")), "longitude": clean(r.get("longitude")),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out-dir", default=".")
    ap.add_argument("--from-file", help="read raw Socrata JSON instead of fetching")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.dry_run:
        print(URL)
        return 0
    raw = json.loads(Path(a.from_file).read_text()) if a.from_file else fetch(URL)
    rows = sorted((normalize(r) for r in raw), key=lambda r: (r["borough"], r["provider"], r["site_key"]))
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "vita_sites.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False) + "\n")
    with open(out / "vita_sites.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} sites to {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
