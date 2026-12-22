.PHONY: help test catalog subsets tax-subsets tax-roll validate public-db combined refresh refresh-dry hpd-counts check-bills

TAX_DB ?= module3.sqlite
COMBINED_DB ?= work/combined.sqlite
PYTHON ?= python3
REFRESH_ARGS ?=

help:
	@echo "nyc-civic-data build targets:"
	@echo "  make test       Run test suite against pkg/nyc_civic and published datasets"
	@echo "  make validate   Validate schemas, invariants, and legal/privacy guardrails"
	@echo "  make tax-subsets Rebuild tax/sales extracts and stage-5 JSON from module3.sqlite"
	@echo "  make refresh    Check upstream feeds, rebuild what changed, validate, write dist/ bundle"
	@echo "  make refresh-dry  Same checks, prints the plan and builds nothing"
	@echo "  make combined   Join the parcel DB with HPD counts, one row per building (TAX_DB, COMBINED_DB)"
	@echo "  make hpd-counts Recount HPD violations and litigation per lot from NYC Open Data"
	@echo "  make check-bills Compare computed tax with DOF's actual charges, every lot"
	@echo "  make subsets    Rebuild all CSVs from the combined DB (NYC_COMBINED_SQLITE)"
	@echo "  make tax-roll   Run full FY2026 NYC property tax roll ETL pipeline"
	@echo "  make public-db  Optional: write module3.public.sqlite without the owner column"

test:
	PYTHONPATH=pkg pytest -q tests

catalog:
	python3 etl/crossover/build_catalog.py

subsets:
	PYTHONPATH=pkg python3 etl/crossover/build_subsets.py

combined:
	python3 -I etl/crossover/build_combined.py --tax-db $(TAX_DB) --out $(COMBINED_DB)

hpd-counts:
	python3 -I etl/crossover/fetch_hpd.py

check-bills:
	python3 -I etl/tax_roll/check_bills.py --db $(TAX_DB)

refresh:
	$(PYTHON) -I etl/refresh.py --python $(PYTHON) $(REFRESH_ARGS)

refresh-dry:
	$(PYTHON) -I etl/refresh.py --dry-run --python $(PYTHON) $(REFRESH_ARGS)

tax-subsets:
	PYTHONPATH=pkg python3 etl/crossover/build_subsets.py --sqlite module3.sqlite --only tax
	python3 etl/tax_roll/rebuild_from_sqlite.py --sqlite module3.sqlite

public-db:
	python3 etl/crossover/build_public_db.py --src module3.sqlite --out module3.public.sqlite

tax-roll:
	cd etl/tax_roll && python3 run_pipeline.py --fiscal-year fy2026 --stages all

validate:
	PYTHONPATH=pkg pytest -q tests
