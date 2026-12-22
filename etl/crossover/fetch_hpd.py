#!/usr/bin/env python3
"""Count HPD violations and litigation per tax lot, straight from NYC Open Data.

    python3 -I etl/crossover/fetch_hpd.py            # writes hpd_counts.csv.gz and hpd_counts.json

Feeds (Socrata counts them on the server, so this takes about two minutes instead of
downloading 11.5 million rows):
  wvxf-dwi5  Housing Maintenance Code Violations
  59kj-x8nc  Housing Litigations

Columns of hpd_counts.csv.gz:
  bbl                  HPD's borough, block and lot as a 10-digit BBL
  alt_bbl              the feed's own `bbl` field when it differs (HPD geocodes it), else empty
  open_bc, open_c      violations with status Open and class B or C, and class C alone
  all_viol             every violation on record, any class and status
  litigations          housing court cases
  harassment_findings  cases whose finding is "After Inquest" or "After Trial"
                       ("No Harassment" is also recorded in that field and is not counted)

The feeds change daily, so a rerun gives newer counts. hpd_counts.json records when each feed
was last updated and its totals, and the committed pair is what the published extracts use.
Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import io
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = "https://data.cityofnewyork.us"
UA = "nyc-civic-data/0.1 (+https://github.com/MaxwellIsaacs/nyc-civic-data)"
LIMIT = 2_000_000
BBL_RE = re.compile(r"^[1-5][0-9]{9}$")
KEYS = ("boroid", "block", "lot", "bbl")
COUNTS = ("open_bc", "open_c", "all_viol", "litigations", "harassment_findings")

FEEDS = {
    "violations": {
        "id": "wvxf-dwi5",
        "select": {
            "open_bc": "sum(case(violationstatus='Open' AND class in('B','C'),1,true,0))",
            "open_c": "sum(case(violationstatus='Open' AND class='C',1,true,0))",
            "all_viol": "count(*)",
        },
        "rows": "all_viol",
    },
    "litigations": {
        "id": "59kj-x8nc",
        "select": {
            "litigations": "count(*)",
            "harassment_findings": "sum(case(findingofharassment in('After Inquest','After Trial'),1,true,0))",
        },
        "rows": "litigations",
    },
}


def get(url: str, params: dict | None = None, timeout: int = 300, tries: int = 3) -> bytes:
    if params:
        url += "?" + urllib.parse.urlencode(params)
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
                return r.read()
        except OSError as e:
            if attempt == tries - 1:
                raise
            print(f"retrying after {e}", file=sys.stderr)
            time.sleep(10 * (attempt + 1))
    raise AssertionError("unreachable")


def make_bbl(boro: str, block: str, lot: str) -> str:
    try:
        bbl = f"{int(boro)}{int(block):05d}{int(lot):04d}"
    except ValueError:
        return ""
    return bbl if BBL_RE.match(bbl) and int(block) and int(lot) else ""


def merge(feeds: dict[str, list[dict]]) -> dict[tuple[str, str], dict[str, int]]:
    """{feed: grouped rows} -> {(bbl, alt_bbl): counts}."""
    out: dict[tuple[str, str], dict[str, int]] = {}
    for name, rows in feeds.items():
        for r in rows:
            bbl = make_bbl(r["boroid"], r["block"], r["lot"])
            alt = (r["bbl"] or "").split(".")[0]
            alt = alt if BBL_RE.match(alt) and alt != bbl else ""
            rec = out.setdefault((bbl, alt), dict.fromkeys(COUNTS, 0))
            for c in FEEDS[name]["select"]:
                rec[c] += int(float(r[c] or 0))
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=HERE / "hpd_counts.csv.gz")
    args = ap.parse_args()

    data, meta = {}, {"fetched": dt.date.today().isoformat(), "feeds": {}}
    for name, feed in FEEDS.items():
        view = json.loads(get(f"{BASE}/api/views/{feed['id']}.json"))
        params = {
            "$select": ",".join(KEYS) + "," + ",".join(f"{sql} as {c}" for c, sql in feed["select"].items()),
            "$group": ",".join(KEYS), "$order": ",".join(KEYS), "$limit": LIMIT,
        }
        rows = list(csv.DictReader(io.StringIO(get(f"{BASE}/resource/{feed['id']}.csv", params).decode())))
        total = int(json.loads(get(f"{BASE}/resource/{feed['id']}.json", {"$select": "count(*) as n"}))[0]["n"])
        got = sum(int(r[feed["rows"]]) for r in rows)
        # A truncated response would silently lose violations, so the counts must add up to the feed.
        if len(rows) >= LIMIT or abs(got - total) > total * 0.001:
            sys.exit(f"{feed['id']}: grouped rows cover {got:,} of {total:,} records")
        data[name] = rows
        meta["feeds"][name] = {
            "id": feed["id"],
            "updated": dt.datetime.fromtimestamp(view["rowsUpdatedAt"], dt.timezone.utc).date().isoformat(),
            "records": got,
        }
        print(f"{name}: {got:,} records in {len(rows):,} groups")

    merged = merge(data)
    meta["totals"] = {c: sum(r[c] for r in merged.values()) for c in COUNTS}
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(("bbl", "alt_bbl") + COUNTS)
    w.writerows((*k, *(merged[k][c] for c in COUNTS)) for k in sorted(merged))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(gzip.compress(buf.getvalue().encode(), mtime=0))
    args.out.with_name(args.out.name.split(".")[0] + ".json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"wrote {args.out}: {len(merged):,} rows, {meta['totals']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
