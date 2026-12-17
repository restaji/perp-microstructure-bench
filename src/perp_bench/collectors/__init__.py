"""Async exchange collectors registry."""

from perp_bench.collectors.base import BaseCollector
from perp_bench.collectors.binance import BinanceCollector
from perp_bench.collectors.dydx import DydxCollector
from perp_bench.collectors.hyperliquid import HyperliquidCollector
from perp_bench.collectors.orderly import OrderlyCollector
from perp_bench.config import get_venue_configs


def build_collectors(
    venues: list[str] | None = None,
    *,
    timeout_s: float = 10.0,
    binance_fallback_testnet: bool = False,
) -> dict[str, BaseCollector]:
    """Instantiate enabled venue collectors."""
    configs = get_venue_configs()
    selected = venues or list(configs.keys())
    registry: dict[str, BaseCollector] = {}
    for venue in selected:
        if venue not in configs:
            raise ValueError(f"Unknown venue: {venue!r}. Valid venues: {list(configs.keys())}")
        spec = configs[venue]
        if venue == "hyperliquid":
            registry[venue] = HyperliquidCollector(spec, timeout_s=timeout_s)
        elif venue == "dydx":
            registry[venue] = DydxCollector(spec, timeout_s=timeout_s)
        elif venue == "orderly":
            registry[venue] = OrderlyCollector(spec, timeout_s=timeout_s)
        elif venue == "binance":
            registry[venue] = BinanceCollector(
                spec,
                timeout_s=timeout_s,
                allow_testnet_fallback=binance_fallback_testnet,
            )
    return registry


__all__ = [
    "BaseCollector",
    "BinanceCollector",
    "DydxCollector",
    "HyperliquidCollector",
    "OrderlyCollector",
    "build_collectors",
]
