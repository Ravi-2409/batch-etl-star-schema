# Batch ETL and Dimensional Modeling - common tasks.
# Usage: make help

PYTHON ?= python3
VENV   ?= .venv
PY      = PYTHONPATH=src $(PYTHON)
CLI     = $(PY) -m retail_dw
START  ?= 2026-01-01
END    ?= 2026-01-14
DATE   ?= 2026-01-14

.PHONY: help setup data init run backfill rerun-check rebuild status check analyze demo \
        test lint fmt clean up down pg-load run-pg docker-demo

help:            ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

setup:           ## Create a virtualenv and install dev dependencies
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install --upgrade pip
	$(VENV)/bin/pip install -r requirements-dev.txt
	$(VENV)/bin/pip install -e .
	@echo "Now run: source $(VENV)/bin/activate"

data:            ## Generate deterministic source data into data/source
	$(CLI) generate

init:            ## Create warehouse schemas and tables (idempotent)
	$(CLI) init

run:             ## Process one day: make run DATE=2026-01-03
	$(CLI) run --date $(DATE)

backfill:        ## Process a range day by day: make backfill START=.. END=..
	$(CLI) backfill --start $(START) --end $(END)

rerun-check:     ## Re-run DATE and prove the warehouse did not change
	$(CLI) rerun-check --date $(DATE)

rebuild:         ## Drop the warehouse and replay every day (full refresh)
	$(CLI) rebuild

status:          ## Show runs, watermarks and row counts
	$(CLI) status

check:           ## Run post-load data quality checks
	$(CLI) check

analyze:         ## List teaching queries (make analyze Q=top_products_per_category)
	$(CLI) analyze $(Q)

demo: clean-data data backfill rerun-check status   ## End-to-end demo from scratch

test:            ## Run the test suite
	$(PY) -m pytest -q

lint:            ## Lint with ruff
	$(PYTHON) -m ruff check src tests scripts

fmt:             ## Auto-format with ruff
	$(PYTHON) -m ruff format src tests scripts

clean-data:
	rm -rf data

clean: clean-data ## Remove generated data, caches and the warehouse
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	rm -rf .pytest_cache .ruff_cache logs *.egg-info src/*.egg-info

# ---- optional: Postgres as the OLTP source (docker compose) -------------------------
up:              ## Start the optional Postgres source
	docker compose up -d postgres

down:            ## Stop containers and remove volumes
	docker compose down -v

pg-load: data    ## Load generated CSVs into Postgres
	$(PY) scripts/load_source_to_postgres.py

run-pg:          ## Backfill reading from Postgres instead of CSV
	RETAIL_DW_SOURCE_TYPE=postgres $(CLI) backfill --start $(START) --end $(END)

docker-demo:     ## Run the full demo inside a container (no local Python needed)
	docker compose run --rm etl
