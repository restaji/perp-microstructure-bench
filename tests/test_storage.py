"""Unit tests for partitioned Parquet storage and DuckDB ingestion."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import duckdb

from perp_bench.models import FundingSnapshot, OrderbookLevel, OrderbookSnapshot
from perp_bench.storage import StorageManager


def test_parquet_and_duckdb_persistence(tmp_path: Path) -> None:
    raw_dir = tmp_path / "raw"
    db_path = tmp_path / "warehouse.duckdb"
    storage = StorageManager(raw_dir=raw_dir, duckdb_path=db_path)

    now = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
    ob = OrderbookSnapshot(
        snapshot_id="s_001",
        collected_at_utc=now,
        exchange_ts_ms=1797508800000,
        venue="hyperliquid",
        symbol="BTC",
        native_symbol="BTC",
        bids=[OrderbookLevel(45700.0, 1.5), OrderbookLevel(45699.0, 2.0)],
        asks=[OrderbookLevel(45701.0, 1.2)],
        latency_ms=42.5,
        data_source="mainnet",
    )
    funding = FundingSnapshot(
        snapshot_id="s_001",
        collected_at_utc=now,
        venue="hyperliquid",
        symbol="BTC",
        native_symbol="BTC",
        funding_rate=0.0000125,
        funding_interval_hours=1,
        mark_price=45700.5,
        index_price=45701.0,
        open_interest=100_000_000.0,
        volume_24h_usd=500_000_000.0,
        next_funding_time_ms=None,
        data_source="mainnet",
    )

    counts = storage.persist_batch([ob], [funding], batch_tag="test1")
    assert counts == {"raw_orderbook_levels": 3, "raw_funding_rates": 1}

    parquet_files = list(raw_dir.rglob("*.parquet"))
    assert len(parquet_files) == 2

    # Idempotent re-sync yields identical row counts
    counts2 = storage.sync_duckdb()
    assert counts2 == counts

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        rows = con.execute("SELECT side, COUNT(*) FROM raw_orderbook_levels GROUP BY side ORDER BY side").fetchall()
        assert rows == [("ask", 1), ("bid", 2)]
    finally:
        con.close()
