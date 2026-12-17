.PHONY: setup collect seed dbt-run dbt-test dbt-build analyze ui test lint pipeline clean

export PYTHONPATH := $(CURDIR)/src
DB_PATH := $(CURDIR)/data/warehouse.duckdb
RAW_DIR := $(CURDIR)/data/raw
SNAPSHOTS ?= 15
INTERVAL ?= 2.0

setup:
	uv sync --python 3.12 --all-extras

collect:
	uv run perp-bench collect --snapshots $(SNAPSHOTS) --interval $(INTERVAL) --binance-fallback-testnet --raw-dir "$(RAW_DIR)" --db-path "$(DB_PATH)"

seed:
	uv run perp-bench seed --snapshots $(SNAPSHOTS) --raw-dir "$(RAW_DIR)" --db-path "$(DB_PATH)"

dbt-run:
	cd dbt_project && DBT_DUCKDB_PATH="$(DB_PATH)" uv run dbt run --profiles-dir .

dbt-test:
	cd dbt_project && DBT_DUCKDB_PATH="$(DB_PATH)" uv run dbt test --profiles-dir .

dbt-build:
	cd dbt_project && DBT_DUCKDB_PATH="$(DB_PATH)" uv run dbt build --profiles-dir .

analyze:
	uv run python scripts/run_analysis.py --db-path "$(DB_PATH)" --docs-dir docs

ui:
	uv run perp-bench ui --host 127.0.0.1 --port 8501 --db-path "$(DB_PATH)" --docs-dir docs

test:
	uv run pytest -v

lint:
	uv run ruff check src tests scripts

pipeline: collect dbt-build analyze

clean:
	rm -rf data/raw data/*.duckdb* dbt_project/target dbt_project/logs .pytest_cache .ruff_cache
	mkdir -p data/raw
