"""Unit tests for walk-the-book slippage and depth calculations."""

from __future__ import annotations

import pandas as pd
import pytest

from perp_bench.analytics.slippage import (
    compute_depth_profile,
    compute_snapshot_slippage,
    compute_walk_the_book,
)


def test_single_level_buy_and_sell() -> None:
    asks = [(100.5, 20.0), (101.0, 50.0)]
    bids = [(99.5, 20.0), (99.0, 50.0)]
    mid = 100.0

    buy_res = compute_walk_the_book(asks, 1000.0, "buy", mid_price=mid, best_touch=100.5)
    assert buy_res.is_full_fill
    assert buy_res.levels_consumed == 1
    assert buy_res.vwap == pytest.approx(100.5)
    assert buy_res.slippage_bps == pytest.approx(50.0)
    assert buy_res.price_impact_bps == pytest.approx(0.0, abs=1e-9)

    sell_res = compute_walk_the_book(bids, 1000.0, "sell", mid_price=mid, best_touch=99.5)
    assert sell_res.is_full_fill
    assert sell_res.levels_consumed == 1
    assert sell_res.vwap == pytest.approx(99.5)
    assert sell_res.slippage_bps == pytest.approx(50.0)
    assert sell_res.price_impact_bps == pytest.approx(0.0, abs=1e-9)


def test_multi_level_walk_exact_vwap() -> None:
    # Level 1: $1,000 notional @ 100.0 (size=10)
    # Level 2: $2,020 notional @ 101.0 (size=20) -> need $1,000 from L2 => base qty = 1000 / 101
    asks = [(100.0, 10.0), (101.0, 20.0)]
    mid = 99.5
    res = compute_walk_the_book(asks, 2000.0, "buy", mid_price=mid, best_touch=100.0)

    expected_base = 10.0 + (1000.0 / 101.0)
    expected_vwap = 2000.0 / expected_base
    expected_slippage_bps = ((expected_vwap - mid) / mid) * 10_000.0

    assert res.is_full_fill
    assert res.levels_consumed == 2
    assert res.filled_notional_usd == pytest.approx(2000.0)
    assert res.vwap == pytest.approx(expected_vwap)
    assert res.slippage_bps == pytest.approx(expected_slippage_bps)


def test_partial_fill_and_empty_book() -> None:
    asks = [(100.0, 5.0)]  # only $500 available
    res = compute_walk_the_book(asks, 2000.0, "buy", mid_price=99.5, best_touch=100.0)
    assert not res.is_full_fill
    assert res.filled_notional_usd == pytest.approx(500.0)
    assert res.vwap == pytest.approx(100.0)

    empty_res = compute_walk_the_book([], 1000.0, "buy", mid_price=100.0, best_touch=100.0)
    assert not empty_res.is_full_fill
    assert empty_res.levels_consumed == 0
    assert empty_res.vwap is None
    assert empty_res.slippage_bps is None


def test_monotonic_slippage_across_tiers_and_depth_profile() -> None:
    df = pd.DataFrame(
        [
            {"snapshot_id": "s1", "venue": "hyperliquid", "symbol": "BTC", "side": "bid", "price": 99.9, "size": 200.0, "data_source": "mainnet"},
            {"snapshot_id": "s1", "venue": "hyperliquid", "symbol": "BTC", "side": "bid", "price": 99.5, "size": 2000.0, "data_source": "mainnet"},
            {"snapshot_id": "s1", "venue": "hyperliquid", "symbol": "BTC", "side": "ask", "price": 100.1, "size": 200.0, "data_source": "mainnet"},
            {"snapshot_id": "s1", "venue": "hyperliquid", "symbol": "BTC", "side": "ask", "price": 100.5, "size": 2000.0, "data_source": "mainnet"},
        ]
    )
    walk = compute_snapshot_slippage(
        df,
        tiers=(1000.0, 10000.0, 50000.0, 100000.0),
        taker_fees_bps={"hyperliquid": 4.5},
    )
    buy_slips = walk[walk["side"] == "buy"].sort_values("size_tier_usd")["slippage_bps"].tolist()
    assert buy_slips == sorted(buy_slips)
    assert all(walk["total_execution_cost_bps"] > 0.0)

    depth = compute_depth_profile(df, bands_bps=(10.0, 50.0))
    d10 = float(depth.loc[depth["band_bps"] == 10.0, "depth_usd"].iloc[0])
    d50 = float(depth.loc[depth["band_bps"] == 50.0, "depth_usd"].iloc[0])
    assert d50 >= d10 > 0.0
