"""Walk-the-book execution slippage and depth analytics."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import pandas as pd

from perp_bench.config import DEPTH_BANDS_BPS, NOTIONAL_TIERS_USD


@dataclass(frozen=True, slots=True)
class WalkResult:
    """Result of walking one side of an L2 orderbook for a target USD notional."""

    filled_notional_usd: float
    filled_base_qty: float
    vwap: float | None
    is_full_fill: bool
    levels_consumed: int
    slippage_bps: float | None
    price_impact_bps: float | None


def compute_walk_the_book(
    levels: Sequence[tuple[float, float]],
    notional_usd: float,
    side: Literal["buy", "sell"],
    mid_price: float,
    best_touch: float,
) -> WalkResult:
    """Simulate filling ``notional_usd`` against sorted L2 ``(price, size)`` levels.

    ``levels`` must be sorted best-to-worst (asks ascending for ``buy``, bids
    descending for ``sell``).
    """
    if notional_usd <= 0.0:
        raise ValueError("notional_usd must be positive")
    if mid_price <= 0.0 or best_touch <= 0.0:
        raise ValueError("mid_price and best_touch must be positive")

    remaining = float(notional_usd)
    filled_notional = 0.0
    filled_base = 0.0
    levels_consumed = 0

    for price, size in levels:
        if price <= 0.0 or size <= 0.0 or remaining <= 1e-12:
            continue
        lvl_notional = price * size
        take_notional = min(lvl_notional, remaining)
        filled_notional += take_notional
        filled_base += take_notional / price
        remaining -= take_notional
        levels_consumed += 1
        if remaining <= 1e-12:
            break

    if filled_base <= 0.0:
        return WalkResult(
            filled_notional_usd=0.0,
            filled_base_qty=0.0,
            vwap=None,
            is_full_fill=False,
            levels_consumed=0,
            slippage_bps=None,
            price_impact_bps=None,
        )

    vwap = filled_notional / filled_base
    if side == "buy":
        slippage_bps = ((vwap - mid_price) / mid_price) * 10_000.0
        price_impact_bps = ((vwap - best_touch) / best_touch) * 10_000.0
    elif side == "sell":
        slippage_bps = ((mid_price - vwap) / mid_price) * 10_000.0
        price_impact_bps = ((best_touch - vwap) / best_touch) * 10_000.0
    else:
        raise ValueError(f"Unsupported side: {side!r}")

    return WalkResult(
        filled_notional_usd=filled_notional,
        filled_base_qty=filled_base,
        vwap=vwap,
        is_full_fill=(filled_notional >= notional_usd - 1e-6),
        levels_consumed=levels_consumed,
        slippage_bps=slippage_bps,
        price_impact_bps=price_impact_bps,
    )


def compute_snapshot_slippage(
    df_levels: pd.DataFrame,
    tiers: Sequence[float] = NOTIONAL_TIERS_USD,
    taker_fees_bps: dict[str, float] | None = None,
) -> pd.DataFrame:
    """Compute walk-the-book metrics across all snapshots, tiers, and buy/sell sides.

    Produces rows matching ``dbt_project/models/intermediate/int_walk_the_book.sql``.
    """
    if df_levels.empty:
        return pd.DataFrame()

    fees = taker_fees_bps or {}
    clean = df_levels[(df_levels["price"] > 0) & (df_levels["size"] > 0)].copy()
    rows: list[dict] = []

    for (snapshot_id, venue, symbol), group in clean.groupby(
        ["snapshot_id", "venue", "symbol"], sort=False
    ):
        bids_df = group[group["side"] == "bid"].sort_values("price", ascending=False)
        asks_df = group[group["side"] == "ask"].sort_values("price", ascending=True)
        if bids_df.empty or asks_df.empty:
            continue

        bids = list(zip(bids_df["price"].astype(float), bids_df["size"].astype(float), strict=True))
        asks = list(zip(asks_df["price"].astype(float), asks_df["size"].astype(float), strict=True))
        best_bid = bids[0][0]
        best_ask = asks[0][0]
        mid_price = (best_bid + best_ask) / 2.0
        spread_bps = ((best_ask - best_bid) / mid_price) * 10_000.0
        taker_fee = float(fees.get(venue, 0.0))
        data_source = str(group["data_source"].iloc[0]) if "data_source" in group.columns else "mainnet"

        for tier in tiers:
            for trade_side, book_levels, touch in (
                ("buy", asks, best_ask),
                ("sell", bids, best_bid),
            ):
                res = compute_walk_the_book(
                    levels=book_levels,
                    notional_usd=float(tier),
                    side=trade_side,
                    mid_price=mid_price,
                    best_touch=touch,
                )
                total_cost = (res.slippage_bps + taker_fee) if res.slippage_bps is not None else None
                rows.append(
                    {
                        "walk_key": f"{snapshot_id}|{venue}|{symbol}|{int(tier)}|{trade_side}",
                        "snapshot_id": snapshot_id,
                        "venue": venue,
                        "symbol": symbol,
                        "data_source": data_source,
                        "size_tier_usd": float(tier),
                        "side": trade_side,
                        "best_bid": best_bid,
                        "best_ask": best_ask,
                        "mid_price": mid_price,
                        "spread_bps": spread_bps,
                        "filled_notional_usd": res.filled_notional_usd,
                        "filled_base_qty": res.filled_base_qty,
                        "vwap": res.vwap,
                        "is_full_fill": res.is_full_fill,
                        "levels_consumed": res.levels_consumed,
                        "slippage_bps": res.slippage_bps,
                        "price_impact_bps": res.price_impact_bps,
                        "taker_fee_bps": taker_fee,
                        "total_execution_cost_bps": total_cost,
                    }
                )

    return pd.DataFrame(rows)


def compute_depth_profile(
    df_levels: pd.DataFrame,
    bands_bps: Sequence[float] = DEPTH_BANDS_BPS,
) -> pd.DataFrame:
    """Compute cumulative USD liquidity within +/- bps bands around mid price."""
    if df_levels.empty:
        return pd.DataFrame()

    clean = df_levels[(df_levels["price"] > 0) & (df_levels["size"] > 0)].copy()
    snap_rows: list[dict] = []

    for (snapshot_id, venue, symbol), group in clean.groupby(
        ["snapshot_id", "venue", "symbol"], sort=False
    ):
        bids_df = group[group["side"] == "bid"]
        asks_df = group[group["side"] == "ask"]
        if bids_df.empty or asks_df.empty:
            continue
        best_bid = float(bids_df["price"].max())
        best_ask = float(asks_df["price"].min())
        mid = (best_bid + best_ask) / 2.0
        dist_bps = ((group["price"] - mid).abs() / mid) * 10_000.0
        notional = group["price"] * group["size"]

        for band in bands_bps:
            depth_usd = float(notional[dist_bps <= band].sum())
            snap_rows.append(
                {
                    "snapshot_id": snapshot_id,
                    "venue": venue,
                    "symbol": symbol,
                    "band_bps": float(band),
                    "depth_usd": depth_usd,
                }
            )

    return pd.DataFrame(snap_rows)
