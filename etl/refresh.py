#!/usr/bin/env python3
"""Refresh the dataset end to end: check upstream feeds, rebuild only what changed, validate, bundle.

    make refresh                       # check feeds, rebuild if anything changed
    make refresh-dry                   # show what would run, change nothing
    python3 etl/refresh.py --help

What it does
  1. Reads each upstream feed's freshness: Socrata `rowsUpdatedAt` for the tax-roll
     datasets, HTTP Last-Modified/ETag/length for the DOF rolling-sales workbooks, and a
     sha256 for the local housing snapshot (`--housing-db`) and etl/crossover/harassment_findings.csv.
     Values are compared with etl/refresh_state.json (committed). Nothing changed means exit 0.
  2. Re-runs only affected stages:
        tax feed changed   -> etl/tax_roll stages 1-5 (re-downloads just the changed feeds,
                              then cleans, joins, computes, writes module3.sqlite and the JSON)
                              -> combined join -> build_subsets (all) -> catalog
        housing changed    -> combined join -> build_subsets (housing + crossover) -> catalog
  3. Validates; any failure exits 1 and leaves the state file untouched, so the next run retries:
        - roll year matches etl/dof_reference.json
        - parcel count inside the sane range and within 3% of the last run
        - billable AV by class within 0.5% of DOF Table 4
        - net tax within 3% of DOF net levy billed
        - housing join: at least 85% of wml rows match a parcel
        - privacy: pytest privacy/consistency tests on the bundle plus a scan that no owner
          string from the database appears in any CSV
  4. Writes dist/nyc-civic-data-<date>/ (datasets/, site/catalog.json, MANIFEST.json,
     SHA256SUMS). The parcel database is built under the work dir and NOT copied into the bundle
     or committed; the bundle holds its LFS pointer text and the manifest records its sha256.
  5. Updates etl/refresh_state.json. `--publish` additionally copies datasets/, the catalog and
     the pointer into this checkout (still uncommitted; upload the LFS object before pushing).

Everything is idempotent: a second run with unchanged feeds does nothing. Logs append to
dist/refresh.log. This script never writes to the thinkpad; the optional rml export
(etl/crossover/export_rml.py) is read-only.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
STATE_PATH = REPO / "etl" / "refresh_state.json"
REF_PATH = REPO / "etl" / "dof_reference.json"
TAX_ROLL = REPO / "etl" / "tax_roll"
sys.path.insert(0, str(TAX_ROLL))
from pipeline import config as tr_config  # noqa: E402

UA = "nyc-civic-data-refresh/0.1 (+https://github.com/MaxwellIsaacs/nyc-civic-data)"
SOCRATA_FEEDS = {
    "pvad": tr_config.PVAD_DATASET_ID,
    "pluto": tr_config.PLUTO_DATASET_ID,
    "hpd": tr_config.HPD_REGISTRATION_DATASET_ID,
    "hpd_buildings": tr_config.HPD_BUILDINGS_DATASET_ID,
    "abatement_detail": tr_config.ABATEMENT_DETAIL_DATASET_ID,
    "exemption_detail": tr_config.EXEMPTION_DETAIL_DATASET_ID,
    "j51_current": tr_config.J51_CURRENT_DATASET_ID,
}
SALES_FEED = "acris_sales"  # DOF rolling-sales xlsx, five boroughs, plain HTTP
# NTA 2020 boundaries (t4u8-ceg4) and ACS 5-year tables are pinned vintages, not checked as live feeds.
# ACS 5-year tables are pinned by vintage in the tax_roll config (ACS_YEAR), not a live feed.
HOUSING_FEEDS = ("housing_wml", "harassment_findings")
TAX_FEEDS = tuple(SOCRATA_FEEDS) + (SALES_FEED,)


class ValidationError(Exception):
    pass


# ----------------------------------------------------------------------------- logging
LOG_FH = None


def log(msg: str) -> None:
    line = f"{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    print(line, flush=True)
    if LOG_FH:
        LOG_FH.write(line + "\n")
        LOG_FH.flush()


# ----------------------------------------------------------------------------- helpers
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def http(url: str, method: str = "GET", timeout: int = 30):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=timeout)


def check_socrata(dataset_id: str) -> dict:
    with http(f"https://data.cityofnewyork.us/api/views/{dataset_id}.json") as r:
        meta = json.load(r)
    return {"kind": "socrata", "id": dataset_id, "rowsUpdatedAt": meta.get("rowsUpdatedAt")}


def newer_final_roll() -> str | None:
    """Fiscal year of a complete final roll newer than the configured one, if DOF has published it.

    The pipeline is pinned to one roll, so a new year never shows up as a changed feed.
    """
    query = urllib.parse.urlencode({
        "$select": "year,count(*) as n", "$group": "year",
        "$where": f"period='3' AND year>'{tr_config.PVAD_YEAR}'", "$order": "year DESC",
    })
    with http(f"https://data.cityofnewyork.us/resource/{tr_config.PVAD_DATASET_ID}.json?{query}", timeout=90) as r:
        years = [x["year"] for x in json.load(r) if int(x["n"]) > 1_000_000]
    return years[0] if years else None


def check_sales() -> dict:
    files = {}
    for name in tr_config.ACRIS_SALES_BOROUGH_FILES.values():
        try:
            with http(tr_config.ACRIS_SALES_BASE_URL + name, method="HEAD") as r:
                files[name] = {
                    "last_modified": r.headers.get("Last-Modified"),
                    "etag": r.headers.get("ETag"),
                    "length": r.headers.get("Content-Length"),
                }
        except Exception as e:  # nyc.gov sometimes refuses HEAD; unknown is not "changed"
            files[name] = {"error": str(e)[:80]}
    # nyc.gov may refuse HEAD requests from this client (403). Then freshness cannot be
    # verified and the feed is re-checked by age instead (DOF republishes monthly).
    return {"kind": "http", "files": files, "unverifiable": all("error" in f for f in files.values())}


def check_file(path: Path) -> dict:
    return {"kind": "file", "name": path.name, "bytes": path.stat().st_size, "sha256": sha256_file(path)}


UNVERIFIABLE_MAX_AGE_DAYS = 30


def feed_changed(old: dict | None, new: dict) -> bool:
    if old is None:
        return True
    if new["kind"] == "http" and new.get("unverifiable"):
        seen = old.get("seen_at")
        if not seen:
            return True
        return (dt.date.today() - dt.date.fromisoformat(seen)).days >= UNVERIFIABLE_MAX_AGE_DAYS
    if new["kind"] == "http":
        for name, cur in new["files"].items():
            prev = old.get("files", {}).get(name, {})
            if "error" in cur or "error" in prev:
                continue  # cannot tell
            if cur != prev:
                return True
        return False
    key = {"socrata": "rowsUpdatedAt", "file": "sha256"}[new["kind"]]
    return old.get(key) != new.get(key)


def load_state() -> dict:
    if STATE_PATH.exists():
        return json.loads(STATE_PATH.read_text())
    return {"schema": 1, "feeds": {}, "last_run": None}


def run(cmd: list, *, cwd: Path | None = None, env: dict | None = None, what: str) -> None:
    t0 = time.time()
    log(f"RUN {what}: {' '.join(str(c) for c in cmd)}")
    full_env = {**os.environ, **(env or {})}
    p = subprocess.Popen(cmd, cwd=cwd, env=full_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    tail: list[str] = []
    for line in p.stdout:  # type: ignore[union-attr]
        if LOG_FH:
            LOG_FH.write("    " + line)
        tail = (tail + [line.rstrip()])[-15:]
    rc = p.wait()
    if LOG_FH:
        LOG_FH.flush()
    log(f"DONE {what}: rc={rc} in {time.time() - t0:.0f}s")
    if rc != 0:
        raise ValidationError(f"{what} failed (rc={rc}); last output:\n" + "\n".join(tail))


# ----------------------------------------------------------------------------- validation
def validate_db(db: Path, state: dict, ref: dict) -> dict:
    out: dict = {}
    chk = ref["checks"]
    if ref["fiscal_year"] != f"FY{tr_config.PVAD_YEAR}":
        raise ValidationError(
            f"etl/dof_reference.json is for {ref['fiscal_year']} but the pipeline taxes FY{tr_config.PVAD_YEAR}; update it"
        )
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    n = con.execute("SELECT COUNT(*) FROM properties").fetchone()[0]
    out["parcels"] = n
    lo, hi = chk["parcel_count_range"]
    if not lo <= n <= hi:
        raise ValidationError(f"parcel count {n:,} outside sane range {lo:,} to {hi:,}")
    last = (state.get("last_run") or {}).get("parcels")
    if last and abs(n - last) / last > chk["parcel_count_max_drift_vs_last_run"]:
        raise ValidationError(f"parcel count {n:,} drifted more than {chk['parcel_count_max_drift_vs_last_run']:.0%} from last run {last:,}")
    av = dict(con.execute(
        "SELECT substr(taxclass,1,1), SUM(taxable_assessed) FROM properties GROUP BY 1"
    ).fetchall())
    for cls, want in ref["billable_av_usd_by_class"].items():
        got = av.get(cls, 0)
        rel = abs(got - want) / want
        out[f"billable_av_class{cls}_vs_dof"] = round((got - want) / want, 5)
        if rel > chk["billable_av_tolerance"]:
            raise ValidationError(f"billable AV class {cls}: {got/1e6:,.1f}M vs DOF {want/1e6:,.1f}M ({rel:.2%} off)")
    net = con.execute("SELECT SUM(net_tax) FROM properties").fetchone()[0]
    rel = (net - ref["net_levy_billed_usd"]) / ref["net_levy_billed_usd"]
    out["net_tax_usd"], out["net_tax_vs_dof_net_levy"] = net, round(rel, 5)
    if abs(rel) > chk["net_levy_tolerance"]:
        raise ValidationError(f"net tax {net/1e6:,.1f}M vs DOF net levy billed {ref['net_levy_billed_usd']/1e6:,.1f}M ({rel:+.2%}, limit {chk['net_levy_tolerance']:.0%})")
    abat = con.execute("SELECT SUM(total_abatement_amount) FROM properties").fetchone()[0]
    out["abatements_usd"], out["abatements_vs_dof"] = abat, round((abat - ref["abatements_usd"]) / ref["abatements_usd"], 5)
    con.close()
    return out


def validate_combined(combined: Path, ref: dict) -> dict:
    con = sqlite3.connect(f"file:{combined}?mode=ro", uri=True)
    prov = dict(con.execute("SELECT key, value FROM combined_provenance").fetchall())
    con.close()
    src, matched = int(prov["wml_source_rows"]), int(prov["wml_rows_matched"])
    share = matched / src if src else 0
    if share < ref["checks"]["min_housing_match_share"]:
        raise ValidationError(f"housing join matched only {share:.1%} of {src:,} wml rows")
    return {"housing_rows_matched": matched, "housing_rows_source": src, "housing_match_share": round(share, 4)}


def scan_owner_leak(db: Path, datasets: Path) -> int:
    """No distinct owner string from the database may appear as a field of a per-parcel CSV."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    owners = {o.strip().upper() for (o,) in con.execute("SELECT DISTINCT owner FROM properties WHERE owner IS NOT NULL") if o and len(o.strip()) >= 6}
    con.close()
    checked = 0
    skip_cols = {"full_address", "address", "site_name", "provider", "nta2020", "nta"}
    for p in sorted(datasets.rglob("*.csv")):
        if "tax_prep_and_aid" in p.parts:
            continue
        with open(p, newline="", encoding="utf-8") as f:
            r = csv.reader(f)
            header = next(r)
            if "bbl" not in header:
                continue  # aggregates carry no per-parcel strings
            skip = {i for i, c in enumerate(header) if c in skip_cols}
            for row in r:
                for i, v in enumerate(row):
                    if i not in skip and v.strip().upper() in owners:
                        raise ValidationError(f"privacy: owner string {v!r} appears in {p.relative_to(datasets)}")
        checked += 1
    return checked


def run_privacy_tests(python: str, bundle: Path, db: Path) -> None:
    run(
        [python, "-I", "-m", "pytest", "-q", "-x", str(REPO / "tests"), "-k", "not headline and not versions_consistent"],
        env={"NYC_CIVIC_ROOT": str(bundle), "NYC_MODULE3_SQLITE": str(db), "PYTHONPATH": str(REPO / "pkg")},
        what="privacy and consistency tests",
    )


def readme_headline_warning(db: Path) -> str | None:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    r = {c: nt / mv for c, nt, mv in con.execute(
        "SELECT substr(taxclass,1,1), SUM(net_tax), SUM(market_value) FROM properties "
        "WHERE taxable_assessed > 0 AND substr(taxclass,1,1) IN ('1','2') GROUP BY 1")}
    con.close()
    text = (REPO / "README.md").read_text()
    want = (f"**{r['1']*100:.2f}%**", f"**{r['2']*100:.2f}%**", f"about **{r['2']/r['1']:.1f}**")
    missing = [w for w in want if w not in text]
    return f"README headline numbers differ from the new data (expected {', '.join(want)}); update README" if missing else None


# ----------------------------------------------------------------------------- main
def main() -> int:
    global LOG_FH
    ap = argparse.ArgumentParser(description="Refresh nyc-civic-data end to end.", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="check feeds and print the plan; build and write nothing")
    ap.add_argument("--force", action="store_true", help="treat every tax feed as changed (rebuild stages 2-5; with --redownload also stage 1)")
    ap.add_argument("--force-housing", action="store_true", help="treat the housing feeds as changed")
    ap.add_argument("--redownload", action="store_true", help="with --force: delete raw downloads in the work dir first")
    ap.add_argument("--housing-db", type=Path, default=os.environ.get("NYC_HOUSING_DB"), help="SQLite file with the wml table ($NYC_HOUSING_DB)")
    ap.add_argument("--tax-db", type=Path, help="parcel DB to use when no tax stages run (default: work dir build, then ./module3.sqlite)")
    ap.add_argument("--workdir", type=Path, default=os.environ.get("NYC_REFRESH_WORKDIR", REPO / "dist" / ".work"), help="downloads, intermediates and the built DB (never committed)")
    ap.add_argument("--dof-reference", type=Path, default=REF_PATH, help="DOF figures and tolerances (default: etl/dof_reference.json)")
    ap.add_argument("--dist", type=Path, default=REPO / "dist")
    ap.add_argument("--python", default=sys.executable, help="interpreter for the tax_roll pipeline (needs pandas, pyarrow, geopandas)")
    ap.add_argument("--offline", action="store_true", help="skip network freshness checks (feeds counted as unchanged unless --force)")
    ap.add_argument("--seed-state", action="store_true", help="record current feed freshness as the baseline and exit (no build)")
    ap.add_argument("--publish", action="store_true", help="copy the validated bundle's datasets, catalog and LFS pointer into this checkout (uncommitted)")
    args = ap.parse_args()

    args.dist.mkdir(parents=True, exist_ok=True)
    LOG_FH = open(args.dist / "refresh.log", "a", encoding="utf-8")
    log(f"=== refresh start (dry_run={args.dry_run}, force={args.force}) ===")
    t_start = time.time()
    try:
        return _run(args, t_start)
    except ValidationError as e:
        log(f"FAILED: {e}")
        return 1
    except Exception as e:  # noqa: BLE001
        log(f"ERROR: {type(e).__name__}: {e}")
        return 2
    finally:
        log(f"=== refresh end after {time.time() - t_start:.0f}s ===")
        LOG_FH.close()


def _run(args, t_start: float) -> int:
    state = load_state()
    ref = json.loads(Path(args.dof_reference).read_text())
    today = dt.date.today().isoformat()

    # 1. freshness
    current: dict[str, dict] = {}
    if not args.offline:
        for name, ds in SOCRATA_FEEDS.items():
            current[name] = check_socrata(ds)
        current[SALES_FEED] = check_sales()
        try:
            newer = newer_final_roll()
        except Exception as e:  # noqa: BLE001  informational only
            log(f"could not check for a newer final roll: {e}")
        else:
            if newer:
                log(f"WARNING: DOF has published the FY{newer} final roll; this build is still {tr_config.FISCAL_YEAR_LABEL}. "
                    f"See 'Moving to a new fiscal year' in etl/tax_roll/README.md")
    housing_db = Path(args.housing_db) if args.housing_db else None
    if housing_db:
        if not housing_db.exists():
            raise ValidationError(f"--housing-db {housing_db} not found")
        current["housing_wml"] = check_file(housing_db)
    hcsv = REPO / "etl" / "crossover" / "harassment_findings.csv"
    if hcsv.exists():
        current["harassment_findings"] = check_file(hcsv)

    if args.seed_state:
        state["feeds"] = {**state.get("feeds", {}), **{k: {**v, "seen_at": today, "seeded": True} for k, v in current.items()}}
        STATE_PATH.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
        log(f"seeded {len(current)} feeds into {STATE_PATH.relative_to(REPO)}")
        return 0

    changed = [k for k, v in current.items() if feed_changed(state["feeds"].get(k), v)]
    tax_changed = [k for k in changed if k in TAX_FEEDS]
    housing_changed = [k for k in changed if k in HOUSING_FEEDS]
    if args.force:
        tax_changed = sorted(set(tax_changed) | set(TAX_FEEDS))
    if args.force_housing:
        housing_changed = sorted(set(housing_changed) | set(HOUSING_FEEDS))
    for k, v in sorted(current.items()):
        flag = "CHANGED" if k in tax_changed or k in housing_changed else "same"
        detail = v.get("rowsUpdatedAt") or v.get("sha256", "")[:12] or ("headers unverifiable, checked by age" if v.get("unverifiable") else "http headers")
        log(f"feed {k:20s} {flag:8s} {detail}")

    do_tax = bool(tax_changed)
    do_housing_only = bool(housing_changed) and not do_tax
    if not do_tax and not housing_changed:
        log("up to date: no upstream feed changed; nothing to do")
        return 0

    plan = []
    if do_tax:
        plan.append(f"tax_roll stages 1-5 (changed: {', '.join(tax_changed)}"
                    + ("; raw downloads deleted first" if args.redownload or not args.force else "; reusing raw downloads") + ")")
    plan += ["combined join (build_combined.py)", "build_subsets.py " + ("(housing + crossover)" if do_housing_only else "(all)"),
             "catalog (build_catalog.py)", "validation: DOF tie-out, parcel count, join rate, privacy tests + owner scan",
             f"bundle dist/nyc-civic-data-{today}/ + state update" + (" + publish into checkout" if args.publish else "")]
    log("PLAN:\n  - " + "\n  - ".join(plan))
    if args.dry_run:
        log("dry run: nothing executed")
        return 0

    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    env = {"NYC_TAX_ROLL_WORKDIR": str(work)}
    py = args.python
    fy = tr_config.FISCAL_YEAR

    # 2. tax stages
    if do_tax:
        if args.redownload or not args.force:
            raw_dir = work / "data" / "raw"
            for feed in tax_changed:
                if feed in ("housing_wml", "harassment_findings"):
                    continue
                src = raw_dir / feed
                if src.exists():
                    log(f"removing stale raw download {src.relative_to(work)}")
                    shutil.rmtree(src)
        run([py, "-I", str(TAX_ROLL / "run_pipeline.py"), "--fiscal-year", fy, "--stages", "1,2,3,4,5"],
            cwd=TAX_ROLL, env=env, what="tax_roll stages 1-5")
        db = work / "output" / "module3.sqlite"
    else:
        db = args.tax_db or (work / "output" / "module3.sqlite")
        if not db.exists():
            db = REPO / "module3.sqlite"
        if not db.exists() or db.stat().st_size < 1024:
            raise ValidationError("no parcel database available: pass --tax-db or run a tax refresh first")
    log(f"parcel DB: {db} ({db.stat().st_size/1e6:.0f} MB)")
    results = {"db": validate_db(db, state, ref)}

    # 3. combined join
    if not housing_db:
        raise ValidationError("--housing-db (or $NYC_HOUSING_DB) is required to rebuild housing and crossover files")
    combined = work / "combined.sqlite"
    run([py, "-I", str(REPO / "etl/crossover/build_combined.py"), "--tax-db", str(db), "--housing-db", str(housing_db), "--out", str(combined)],
        what="combined join")
    results["housing"] = validate_combined(combined, ref)

    # 4. bundle: start from the checked-in datasets, overlay regenerated files
    bundle = args.dist / f"nyc-civic-data-{today}"
    if bundle.exists():
        shutil.rmtree(bundle)
    shutil.copytree(REPO / "datasets", bundle / "datasets")
    run([py, "-I", str(REPO / "etl/crossover/build_subsets.py"), "--sqlite", str(combined), "--out-dir", str(bundle / "datasets"),
         "--only", "housing" if do_housing_only else "all"], env={"PYTHONPATH": str(REPO / "pkg")}, what="build_subsets")
    if do_tax:
        # condo_index, replay_stats and lottery_pairs are rebuilt from the parcel DB itself (the same path
        # as `make tax-subsets`), so they are exactly reproducible from the published database.
        # albany_drain.json is hand-entered content and is carried over from the checked-in copy.
        run([py, "-I", str(TAX_ROLL / "rebuild_from_sqlite.py"), "--sqlite", str(db), "--out-dir", str(bundle / "datasets" / "tax_and_budget")],
            what="stage 5 JSON from the parcel DB")
    run([py, "-I", str(REPO / "etl/crossover/build_catalog.py"), "--root", str(bundle), "--db", str(db), "--write-pointer"], what="catalog")

    # 5. privacy and consistency
    results["privacy"] = {"csv_files_scanned_for_owner_strings": scan_owner_leak(db, bundle / "datasets")}
    run_privacy_tests(py, bundle, db)
    warn = readme_headline_warning(db)
    if warn:
        log(f"WARNING: {warn}")
        results["warnings"] = [warn]

    # 6. manifest, checksums, state
    cat = json.loads((bundle / "site" / "catalog.json").read_text())
    manifest = {
        "bundle": bundle.name, "built": dt.datetime.now().isoformat(timespec="seconds"),
        "fiscal_year": ref["fiscal_year"], "tax_feeds_changed": tax_changed, "housing_feeds_changed": housing_changed,
        "parcel_db": {"file": "module3.sqlite (not in bundle; Git LFS)", **{k: cat["lfs"]["module3.sqlite"][k] for k in ("parcels", "bytes", "sha256")}},
        "feeds": current, "validation": results, "elapsed_seconds": round(time.time() - t_start),
    }
    (bundle / "MANIFEST.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    lines = [f"{sha256_file(p)}  {p.relative_to(bundle).as_posix()}" for p in sorted(bundle.rglob("*")) if p.is_file() and p.name != "SHA256SUMS"]
    (bundle / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    log(f"bundle written: {bundle} ({len(lines)} files)")

    state["feeds"] = {**state.get("feeds", {}), **{k: {**v, "seen_at": today} for k, v in current.items()}}
    state["last_run"] = {"date": today, "parcels": results["db"]["parcels"], "db_sha256": cat["lfs"]["module3.sqlite"]["sha256"], "bundle": bundle.name}
    STATE_PATH.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    log(f"state updated: {STATE_PATH.relative_to(REPO)}")

    if args.publish:
        shutil.copytree(bundle / "datasets", REPO / "datasets", dirs_exist_ok=True)
        shutil.copy2(bundle / "site" / "catalog.json", REPO / "site" / "catalog.json")
        shutil.copy2(bundle / "module3.sqlite", REPO / "module3.sqlite")
        log("published into checkout (uncommitted). Upload the LFS object for the new module3.sqlite before pushing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
