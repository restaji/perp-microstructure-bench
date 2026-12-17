"""Venue configuration, symbol mappings, and benchmark parameters."""

from __future__ import annotations

import os
from dataclasses import dataclass

SYMBOLS: tuple[str, ...] = ("BTC", "ETH", "SOL")
NOTIONAL_TIERS_USD: tuple[float, ...] = (1_000.0, 10_000.0, 50_000.0, 100_000.0)
DEPTH_BANDS_BPS: tuple[float, ...] = (5.0, 10.0, 25.0, 50.0)


@dataclass(frozen=True, slots=True)
class VenueSpec:
    """Static metadata and endpoint configuration for a perpetual futures venue."""

    name: str
    display_name: str
    venue_type: str
    funding_interval_hours: int
    taker_fee_bps: float
    symbol_map: dict[str, str]
    rest_base_url: str
    ws_url: str | None = None
    fallback_rest_base_url: str | None = None


def get_venue_configs() -> dict[str, VenueSpec]:
    """Return venue specifications with optional environment variable overrides."""
    return {
        "hyperliquid": VenueSpec(
            name="hyperliquid",
            display_name="Hyperliquid",
            venue_type="AppChain CLOB",
            funding_interval_hours=1,
            taker_fee_bps=4.5,
            symbol_map={"BTC": "BTC", "ETH": "ETH", "SOL": "SOL"},
            rest_base_url=os.environ.get("HYPERLIQUID_REST_URL", "https://api.hyperliquid.xyz"),
        ),
        "dydx": VenueSpec(
            name="dydx",
            display_name="dYdX v4",
            venue_type="Cosmos AppChain CLOB",
            funding_interval_hours=1,
            taker_fee_bps=5.0,
            symbol_map={"BTC": "BTC-USD", "ETH": "ETH-USD", "SOL": "SOL-USD"},
            rest_base_url=os.environ.get("DYDX_INDEXER_URL", "https://indexer.dydx.trade"),
        ),
        "orderly": VenueSpec(
            name="orderly",
            display_name="Orderly Network",
            venue_type="Shared EVM CLOB",
            funding_interval_hours=8,
            taker_fee_bps=6.0,
            symbol_map={
                "BTC": "PERP_BTC_USDC",
                "ETH": "PERP_ETH_USDC",
                "SOL": "PERP_SOL_USDC",
            },
            rest_base_url=os.environ.get("ORDERLY_REST_URL", "https://api-evm.orderly.org"),
            ws_url=os.environ.get(
                "ORDERLY_WS_URL",
                "wss://ws-evm.orderly.org/ws/stream/OqdphuyCtYWxwzhxyLLjOWNdFP7sQt8RPWzmb5xY",
            ),
        ),
        "binance": VenueSpec(
            name="binance",
            display_name="Binance Futures",
            venue_type="CEX CLOB",
            funding_interval_hours=8,
            taker_fee_bps=5.0,
            symbol_map={"BTC": "BTCUSDT", "ETH": "ETHUSDT", "SOL": "SOLUSDT"},
            rest_base_url=os.environ.get("BINANCE_FAPI_BASE_URL", "https://fapi.binance.com"),
            fallback_rest_base_url=os.environ.get(
                "BINANCE_FALLBACK_URL", "https://testnet.binancefuture.com"
            ),
        ),
    }
