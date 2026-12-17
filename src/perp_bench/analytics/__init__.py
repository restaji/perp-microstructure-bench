"""Microstructure analytics, bootstrap CIs, and chart generation."""

from perp_bench.analytics.bootstrap import BootstrapResult, bootstrap_ci
from perp_bench.analytics.charts import (
    plot_execution_cost_by_tier,
    plot_funding_rate_comparison,
    plot_liquidity_depth_profile,
    plot_slippage_curves,
)
from perp_bench.analytics.slippage import (
    WalkResult,
    compute_depth_profile,
    compute_snapshot_slippage,
    compute_walk_the_book,
)

__all__ = [
    "BootstrapResult",
    "WalkResult",
    "bootstrap_ci",
    "compute_depth_profile",
    "compute_snapshot_slippage",
    "compute_walk_the_book",
    "plot_execution_cost_by_tier",
    "plot_funding_rate_comparison",
    "plot_liquidity_depth_profile",
    "plot_slippage_curves",
]
