"""Unit tests for the local dashboard payload builder and static UI asset."""

from __future__ import annotations

from pathlib import Path

import duckdb

from perp_bench.dashboard import STATIC_DIR, build_dashboard_payload


def test_dashboard_static_index_exists() -> None:
    index_path = STATIC_DIR / "index.html"
    assert index_path.exists()
    text = index_path.read_text(encoding="utf-8")
    assert "/api/overview" in text
    assert "perp-microstructure-bench" in text


def test_build_dashboard_payload_from_warehouse(tmp_path: Path) -> None:
    db_path = tmp_path / "warehouse.duckdb"
    con = duckdb.connect(str(db_path))
    try:
        con.execute(
            """
            CREATE TABLE mart_execution_cost_by_tier AS
            SELECT
                'hyperliquid|BTC|1000|buy' AS tier_key,
                'hyperliquid' AS venue,
                'BTC' AS symbol,
                1000.0 AS size_tier_usd,
                'buy' AS side,
                'mainnet' AS data_source,
                1 AS n_snapshots,
                1.0 AS full_fill_rate,
                45700.0 AS avg_mid_price,
                0.25 AS avg_spread_bps,
                0.15 AS avg_slippage_bps,
                4.5 AS taker_fee_bps,
                4.65 AS avg_total_execution_cost_bps,
                1.0 AS avg_levels_consumed,
                5000000.0 AS avg_depth_10bps_usd,
                8000000.0 AS avg_depth_50bps_usd
            """
        )
        con.execute(
            """
            CREATE TABLE mart_funding_comparison AS
            SELECT
                'hyperliquid|BTC' AS venue_symbol_key,
                'hyperliquid' AS venue,
                'BTC' AS symbol,
                'mainnet' AS data_source,
                1 AS n_snapshots,
                1 AS funding_interval_hours,
                1.0 AS avg_funding_rate_8h_bps,
                10.95 AS avg_annualized_funding_apr_pct,
                0.0 AS std_annualized_funding_apr_pct,
                -1.2 AS avg_basis_bps,
                1000000000.0 AS avg_open_interest_usd,
                3000000000.0 AS avg_volume_24h_usd
            """
        )
        con.execute(
            """
            CREATE TABLE stg_bbo_snapshots AS
            SELECT
                's1' AS snapshot_id,
                TIMESTAMPTZ '2026-12-17 12:00:00+00' AS collected_at_utc,
                'hyperliquid' AS venue,
                'BTC' AS symbol,
                'mainnet' AS data_source,
                45699.0 AS best_bid,
                45701.0 AS best_ask,
                45700.0 AS mid_price,
                0.44 AS spread_bps,
                0.22 AS half_spread_bps,
                1000000.0 AS depth_5bps_usd,
                5000000.0 AS depth_10bps_usd,
                7000000.0 AS depth_25bps_usd,
                8000000.0 AS depth_50bps_usd
            """
        )
        con.execute(
            """
            CREATE TABLE stg_orderbook_levels AS
            SELECT
                's1' AS snapshot_id,
                TIMESTAMPTZ '2026-12-17 12:00:00+00' AS collected_at_utc,
                'hyperliquid' AS venue,
                'BTC' AS symbol,
                'ask' AS side,
                1 AS book_level,
                45701.0 AS price,
                2.0 AS size,
                91402.0 AS level_notional_usd,
                91402.0 AS cum_notional_usd,
                'mainnet' AS data_source
            """
        )
        con.execute(
            """
            CREATE TABLE int_walk_the_book AS
            SELECT
                's1|hyperliquid|BTC|1000|buy' AS walk_key,
                's1' AS snapshot_id,
                'hyperliquid' AS venue,
                'BTC' AS symbol,
                1000.0 AS size_tier_usd,
                'buy' AS side,
                TRUE AS is_full_fill,
                0.44 AS spread_bps,
                4.5 AS taker_fee_bps,
                0.15 AS slippage_bps,
                4.65 AS total_execution_cost_bps,
                'mainnet' AS data_source
            """
        )
    finally:
        con.close()

    payload = build_dashboard_payload(db_path)
    assert payload["meta"]["n_snapshots"] == 1
    assert payload["meta"]["data_sources"]["hyperliquid"] == "mainnet"
    assert len(payload["execution_by_side"]) == 1
    assert len(payload["execution_with_ci"]) == 1
    assert len(payload["funding_comparison"]) == 1
    assert len(payload["depth_profile"]) == 4
    assert len(payload["orderbook_ladder"]) == 1
