"""Parquet and DuckDB persistence layer for raw orderbook and funding snapshots."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

from perp_bench.models import FundingSnapshot, OrderbookSnapshot

ORDERBOOK_ARROW_SCHEMA = pa.schema(
    [
        ("snapshot_id", pa.string()),
        ("collected_at_utc", pa.timestamp("us", tz="UTC")),
        ("exchange_ts_ms", pa.int64()),
        ("venue", pa.string()),
        ("symbol", pa.string()),
        ("native_symbol", pa.string()),
        ("side", pa.string()),
        ("level_idx", pa.int32()),
        ("price", pa.float64()),
        ("size", pa.float64()),
        ("latency_ms", pa.float64()),
        ("data_source", pa.string()),
    ]
)

FUNDING_ARROW_SCHEMA = pa.schema(
    [
        ("snapshot_id", pa.string()),
        ("collected_at_utc", pa.timestamp("us", tz="UTC")),
        ("venue", pa.string()),
        ("symbol", pa.string()),
        ("native_symbol", pa.string()),
        ("funding_rate", pa.float64()),
        ("funding_interval_hours", pa.int32()),
        ("mark_price", pa.float64()),
        ("index_price", pa.float64()),
        ("open_interest", pa.float64()),
        ("volume_24h_usd", pa.float64()),
        ("next_funding_time_ms", pa.int64()),
        ("data_source", pa.string()),
    ]
)


def orderbooks_to_table(snapshots: list[OrderbookSnapshot]) -> pa.Table:
    """Flatten OrderbookSnapshot objects into a typed PyArrow Table."""
    rows: list[dict] = []
    for snap in snapshots:
        for idx, lvl in enumerate(snap.bids):
            rows.append(
                {
                    "snapshot_id": snap.snapshot_id,
                    "collected_at_utc": snap.collected_at_utc,
                    "exchange_ts_ms": snap.exchange_ts_ms,
                    "venue": snap.venue,
                    "symbol": snap.symbol,
                    "native_symbol": snap.native_symbol,
                    "side": "bid",
                    "level_idx": idx,
                    "price": lvl.price,
                    "size": lvl.size,
                    "latency_ms": snap.latency_ms,
                    "data_source": snap.data_source,
                }
            )
        for idx, lvl in enumerate(snap.asks):
            rows.append(
                {
                    "snapshot_id": snap.snapshot_id,
                    "collected_at_utc": snap.collected_at_utc,
                    "exchange_ts_ms": snap.exchange_ts_ms,
                    "venue": snap.venue,
                    "symbol": snap.symbol,
                    "native_symbol": snap.native_symbol,
                    "side": "ask",
                    "level_idx": idx,
                    "price": lvl.price,
                    "size": lvl.size,
                    "latency_ms": snap.latency_ms,
                    "data_source": snap.data_source,
                }
            )
    if not rows:
        return pa.Table.from_pylist([], schema=ORDERBOOK_ARROW_SCHEMA)
    return pa.Table.from_pylist(rows, schema=ORDERBOOK_ARROW_SCHEMA)


def funding_to_table(snapshots: list[FundingSnapshot]) -> pa.Table:
    """Convert FundingSnapshot objects into a typed PyArrow Table."""
    if not snapshots:
        return pa.Table.from_pylist([], schema=FUNDING_ARROW_SCHEMA)
    rows = [
        {
            "snapshot_id": snap.snapshot_id,
            "collected_at_utc": snap.collected_at_utc,
            "venue": snap.venue,
            "symbol": snap.symbol,
            "native_symbol": snap.native_symbol,
            "funding_rate": snap.funding_rate,
            "funding_interval_hours": snap.funding_interval_hours,
            "mark_price": snap.mark_price,
            "index_price": snap.index_price,
            "open_interest": snap.open_interest,
            "volume_24h_usd": snap.volume_24h_usd,
            "next_funding_time_ms": snap.next_funding_time_ms,
            "data_source": snap.data_source,
        }
        for snap in snapshots
    ]
    return pa.Table.from_pylist(rows, schema=FUNDING_ARROW_SCHEMA)


class StorageManager:
    """Writes partitioned Parquet snapshots and materializes raw DuckDB tables."""

    def __init__(self, raw_dir: Path, duckdb_path: Path) -> None:
        self.raw_dir = Path(raw_dir)
        self.duckdb_path = Path(duckdb_path)
        self.orderbook_dir = self.raw_dir / "orderbooks"
        self.funding_dir = self.raw_dir / "funding"
        self.orderbook_dir.mkdir(parents=True, exist_ok=True)
        self.funding_dir.mkdir(parents=True, exist_ok=True)
        self.duckdb_path.parent.mkdir(parents=True, exist_ok=True)

    def write_parquet_batch(
        self,
        orderbooks: list[OrderbookSnapshot],
        funding: list[FundingSnapshot],
        batch_tag: str | None = None,
    ) -> list[Path]:
        """Write snapshots partitioned by venue and UTC date as Parquet files."""
        tag = batch_tag or datetime.now(UTC).strftime("%Y%m%dT%H%M%S_%f")
        written: list[Path] = []

        ob_by_part: dict[tuple[str, str], list[OrderbookSnapshot]] = defaultdict(list)
        for snap in orderbooks:
            dt_str = snap.collected_at_utc.astimezone(UTC).strftime("%Y-%m-%d")
            ob_by_part[(snap.venue, dt_str)].append(snap)

        for (venue, dt_str), snaps in ob_by_part.items():
            out_dir = self.orderbook_dir / f"venue={venue}" / f"dt={dt_str}"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"batch_{tag}.parquet"
            pq.write_table(orderbooks_to_table(snaps), out_path, compression="snappy")
            written.append(out_path)

        f_by_part: dict[tuple[str, str], list[FundingSnapshot]] = defaultdict(list)
        for snap in funding:
            dt_str = snap.collected_at_utc.astimezone(UTC).strftime("%Y-%m-%d")
            f_by_part[(snap.venue, dt_str)].append(snap)

        for (venue, dt_str), snaps in f_by_part.items():
            out_dir = self.funding_dir / f"venue={venue}" / f"dt={dt_str}"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"batch_{tag}.parquet"
            pq.write_table(funding_to_table(snaps), out_path, compression="snappy")
            written.append(out_path)

        return written

    def sync_duckdb(self) -> dict[str, int]:
        """Rebuild raw DuckDB tables idempotently from all Parquet partitions."""
        ob_glob = str((self.orderbook_dir / "**" / "*.parquet").as_posix())
        f_glob = str((self.funding_dir / "**" / "*.parquet").as_posix())

        ob_files = list(self.orderbook_dir.rglob("*.parquet"))
        f_files = list(self.funding_dir.rglob("*.parquet"))

        con = duckdb.connect(str(self.duckdb_path))
        try:
            if ob_files:
                con.execute(
                    f"""
                    CREATE OR REPLACE TABLE raw_orderbook_levels AS
                    SELECT
                        snapshot_id,
                        collected_at_utc,
                        exchange_ts_ms,
                        venue,
                        symbol,
                        native_symbol,
                        side,
                        level_idx,
                        price,
                        size,
                        latency_ms,
                        data_source
                    FROM read_parquet('{ob_glob}', hive_partitioning=false)
                    """
                )
            else:
                con.execute(
                    """
                    CREATE OR REPLACE TABLE raw_orderbook_levels (
                        snapshot_id VARCHAR,
                        collected_at_utc TIMESTAMPTZ,
                        exchange_ts_ms BIGINT,
                        venue VARCHAR,
                        symbol VARCHAR,
                        native_symbol VARCHAR,
                        side VARCHAR,
                        level_idx INTEGER,
                        price DOUBLE,
                        size DOUBLE,
                        latency_ms DOUBLE,
                        data_source VARCHAR
                    )
                    """
                )

            if f_files:
                con.execute(
                    f"""
                    CREATE OR REPLACE TABLE raw_funding_rates AS
                    SELECT
                        snapshot_id,
                        collected_at_utc,
                        venue,
                        symbol,
                        native_symbol,
                        funding_rate,
                        funding_interval_hours,
                        mark_price,
                        index_price,
                        open_interest,
                        volume_24h_usd,
                        next_funding_time_ms,
                        data_source
                    FROM read_parquet('{f_glob}', hive_partitioning=false)
                    """
                )
            else:
                con.execute(
                    """
                    CREATE OR REPLACE TABLE raw_funding_rates (
                        snapshot_id VARCHAR,
                        collected_at_utc TIMESTAMPTZ,
                        venue VARCHAR,
                        symbol VARCHAR,
                        native_symbol VARCHAR,
                        funding_rate DOUBLE,
                        funding_interval_hours INTEGER,
                        mark_price DOUBLE,
                        index_price DOUBLE,
                        open_interest DOUBLE,
                        volume_24h_usd DOUBLE,
                        next_funding_time_ms BIGINT,
                        data_source VARCHAR
                    )
                    """
                )

            ob_count = con.execute("SELECT COUNT(*) FROM raw_orderbook_levels").fetchone()[0]
            f_count = con.execute("SELECT COUNT(*) FROM raw_funding_rates").fetchone()[0]
            return {"raw_orderbook_levels": int(ob_count), "raw_funding_rates": int(f_count)}
        finally:
            con.close()

    def persist_batch(
        self,
        orderbooks: list[OrderbookSnapshot],
        funding: list[FundingSnapshot],
        batch_tag: str | None = None,
    ) -> dict[str, int]:
        """Write Parquet batch and refresh raw DuckDB tables."""
        self.write_parquet_batch(orderbooks, funding, batch_tag=batch_tag)
        return self.sync_duckdb()
