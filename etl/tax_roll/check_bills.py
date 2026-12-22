#!/usr/bin/env python3
"""Compare the computed net tax of every lot with what DOF actually charged.

    python3 -I etl/tax_roll/check_bills.py --db module3.sqlite

Source: DOF "Property Charges Balance" (NYC Open Data scjx-j6np), a quarterly extract of each
lot's account. Rows with code CHG are property tax charges, after exemptions and abatements.
This is a check only: the parcel database does not use the charges.

Two extracts of the fiscal year are read. The last one is the comparison. The first one (June)
was billed from the same final roll at the previous year's rates, so dividing it by those rates
gives the assessed value DOF started from. When that equals the roll and the last extract does
not, DOF changed the account after the roll was published (a Tax Commission reduction, or an
exemption granted late), and the roll cannot show it.

Writes datasets/tax_and_budget/bill_check.csv: lots and dollars per tax class and outcome.
  exact               within $1
  within_25           within $25
  within_1pct         within 1% of the bill
  exempt_but_billed   no taxable value on the roll, but DOF bills a payment (shelter rent, PILOT)
  changed_after_roll  the first bill matched the roll, DOF changed the account later
  other               everything else, mostly STAR and abatements the published file lacks
Standard library only. Downloads are kept in --workdir and reused.
"""
from __future__ import annotations

import argparse
import csv
import json
import sqlite3
import statistics
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
URL = "https://data.cityofnewyork.us/resource/scjx-j6np"
UA = "nyc-civic-data/0.1 (+https://github.com/MaxwellIsaacs/nyc-civic-data)"
OUTCOMES = ("exact", "within_25", "within_1pct", "exempt_but_billed", "changed_after_roll", "other")


def query(ext: str, params: dict) -> bytes:
    req = urllib.request.Request(f"{URL}.{ext}?{urllib.parse.urlencode(params)}", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=600) as r:
        return r.read()


def extracts(year: int) -> tuple[str, str]:
    """First and last extract DOF published during the fiscal year."""
    rows = json.loads(query("json", {
        "$select": "extractdt,count(*) as n", "$where": f"taxyear='{year}'", "$group": "extractdt", "$order": "extractdt"}))
    days = [r["extractdt"][:10] for r in rows if int(r["n"]) > 1_000_000]
    if len(days) < 2:
        sys.exit(f"DOF has published fewer than two charge extracts for FY{year}")
    return days[0], days[-1]


def load(day: str, year: int, work: Path) -> dict[str, float]:
    """{bbl: tax charged for the fiscal year} from one extract."""
    def one(boro: int) -> Path:
        path = work / f"bills_{day}_{boro}.csv"
        if not path.exists():
            path.write_bytes(query("csv", {
                "$select": "parid,sum(sum_liab) as liab",
                "$where": f"code='CHG' AND extractdt='{day}T00:00:00' AND starts_with(parid,'{boro}') AND "
                          f"dt_pd_begin between '{year - 1}-07-01T00:00:00' and '{year}-06-30T00:00:00'",
                "$group": "parid", "$order": "parid", "$limit": 2_000_000}))
        return path

    bills = {}
    with ThreadPoolExecutor(5) as pool:
        for path in pool.map(one, range(1, 6)):
            with open(path, newline="") as f:
                for r in csv.DictReader(f):
                    if len(r["parid"].strip()) == 10:  # 11 characters is an easement account
                        bills[r["parid"].strip()] = float(r["liab"])
    return bills


def outcome(net: float, bill: float, taxable: float, abated: float, first: float | None, first_rate: float) -> str:
    gap = abs(net - bill)
    if gap < 1:
        return "exact"
    if gap < 25:
        return "within_25"
    if gap < 0.01 * bill:
        return "within_1pct"
    if not taxable:
        return "exempt_but_billed"
    if first is not None:
        slack = max(0.002 * taxable, 150)
        if any(abs((first + credit) / first_rate - taxable) < slack for credit in (0, abated)):
            return "changed_after_roll"
    return "other"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=REPO / "module3.sqlite")
    ap.add_argument("--fiscal-year", type=int, default=2026)
    ap.add_argument("--workdir", type=Path, default=REPO / "dist" / ".work" / "bills")
    ap.add_argument("--out", type=Path, default=REPO / "datasets" / "tax_and_budget" / "bill_check.csv")
    args = ap.parse_args()
    args.workdir.mkdir(parents=True, exist_ok=True)

    first_day, last_day = extracts(args.fiscal_year)
    first, last = (load(d, args.fiscal_year, args.workdir) for d in (first_day, last_day))
    con = sqlite3.connect(f"file:{args.db.resolve()}?mode=ro&immutable=1", uri=True)
    lots = con.execute(
        "SELECT bbl, substr(taxclass,1,1), net_tax, taxable_assessed, total_abatement_amount, exempt_assessed FROM properties"
    ).fetchall()

    # The first bill uses last year's rates. Read them off plain lots: no exemption, no abatement.
    seen = defaultdict(list)
    for bbl, cls, _, taxable, abated, exempt in lots:
        if taxable and taxable > 50_000 and not abated and not exempt and bbl in first:
            seen[cls].append(first[bbl] / taxable)
    first_rate = {cls: statistics.median(v) for cls, v in seen.items()}

    stats = defaultdict(lambda: [0, 0.0, 0.0])
    unbilled, unbilled_tax = 0, 0.0
    for bbl, cls, net, taxable, abated, _ in lots:
        if bbl not in last:
            unbilled, unbilled_tax = unbilled + 1, unbilled_tax + (net or 0)
            continue
        s = stats[cls, outcome(net or 0, last[bbl], taxable or 0, abated or 0, first.get(bbl), first_rate[cls])]
        s[0], s[1], s[2] = s[0] + 1, s[1] + (net or 0), s[2] + last[bbl]

    with open(args.out, "w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(("taxclass", "outcome", "lots", "computed_tax", "billed_tax"))
        for cls in sorted({c for c, _ in stats}):
            for o in OUTCOMES:
                n, net, bill = stats.get((cls, o), (0, 0, 0))
                w.writerow((cls, o, n, round(net), round(bill)))
    total = sum(s[0] for s in stats.values())
    close = sum(s[0] for (_, o), s in stats.items() if o in ("exact", "within_25"))
    print(f"extracts {first_day} and {last_day}; first-bill rates {({k: round(v, 5) for k, v in first_rate.items()})}")
    print(f"{total:,} lots billed, {close:,} within $25 ({close / total:.1%}); {unbilled:,} lots have no charge (computed tax ${unbilled_tax:,.0f})")
    print(f"computed ${sum(s[1] for s in stats.values()) / 1e6:,.1f}M, billed ${sum(s[2] for s in stats.values()) / 1e6:,.1f}M")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
