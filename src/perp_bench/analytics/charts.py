"""Publication-grade Matplotlib charts for cross-venue microstructure comparison."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker as mtick  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from perp_bench.config import SYMBOLS  # noqa: E402

VENUE_ORDER = ["hyperliquid", "dydx", "orderly", "binance"]
VENUE_LABELS = {
    "hyperliquid": "Hyperliquid",
    "dydx": "dYdX v4",
    "orderly": "Orderly",
    "binance": "Binance Futures",
}
# Colorblind-safe Okabe-Ito inspired palette
VENUE_COLORS = {
    "hyperliquid": "#009E73",
    "dydx": "#56B4E9",
    "orderly": "#E69F00",
    "binance": "#0072B2",
}
VENUE_MARKERS = {
    "hyperliquid": "o",
    "dydx": "s",
    "orderly": "^",
    "binance": "D",
}


def _apply_style() -> None:
    plt.rcParams.update(
        {
            "figure.facecolor": "#FFFFFF",
            "axes.facecolor": "#FAFBFC",
            "axes.edgecolor": "#D0D7DE",
            "axes.linewidth": 0.8,
            "axes.grid": True,
            "grid.color": "#E6EBF1",
            "grid.linestyle": "-",
            "grid.linewidth": 0.6,
            "font.family": "sans-serif",
            "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
            "font.size": 10,
            "axes.titlesize": 11.5,
            "axes.titleweight": "bold",
            "axes.labelsize": 10,
            "xtick.labelsize": 9,
            "ytick.labelsize": 9,
            "legend.fontsize": 9.5,
            "figure.titlesize": 13.5,
            "figure.titleweight": "bold",
        }
    )


def _format_tier_label(tier_usd: float) -> str:
    return f"${int(tier_usd / 1000)}k"


def _venue_display(venue: str, testnet_venues: set[str]) -> str:
    label = VENUE_LABELS.get(venue, venue)
    if venue in testnet_venues:
        return f"{label}*"
    return label


def _add_footnote(fig: plt.Figure, testnet_venues: set[str], extra: str = "") -> None:
    notes: list[str] = []
    if testnet_venues:
        names = ", ".join(VENUE_LABELS.get(v, v) for v in sorted(testnet_venues))
        notes.append(f"*{names} collected via testnet fallback due to local mainnet network block.")
    if extra:
        notes.append(extra)
    if notes:
        fig.text(
            0.02,
            0.02,
            "  ".join(notes),
            fontsize=8.2,
            color="#57606A",
            ha="left",
            va="bottom",
        )


def plot_execution_cost_by_tier(
    summary_df: pd.DataFrame,
    output_path: Path,
    *,
    n_snapshots: int,
    testnet_venues: set[str],
) -> Path:
    """Plot all-in one-way execution cost (slippage + taker fee) by tier with 95% CI."""
    _apply_style()
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 5.8), sharey=False)

    tiers = sorted(summary_df["size_tier_usd"].unique())
    x = np.arange(len(tiers))
    venues = [v for v in VENUE_ORDER if v in summary_df["venue"].unique()]
    bar_width = 0.19
    offsets = np.linspace(-(len(venues) - 1) / 2, (len(venues) - 1) / 2, len(venues)) * bar_width

    for ax, symbol in zip(axes, SYMBOLS, strict=True):
        sub = summary_df[summary_df["symbol"] == symbol]
        for idx, venue in enumerate(venues):
            v_sub = sub[sub["venue"] == venue].set_index("size_tier_usd").reindex(tiers)
            means = v_sub["cost_mean_bps"].to_numpy(dtype=float)
            err_low = np.clip(means - v_sub["cost_ci_low_bps"].to_numpy(dtype=float), 0.0, None)
            err_high = np.clip(v_sub["cost_ci_high_bps"].to_numpy(dtype=float) - means, 0.0, None)

            ax.bar(
                x + offsets[idx],
                means,
                width=bar_width * 0.92,
                color=VENUE_COLORS[venue],
                alpha=0.92,
                label=_venue_display(venue, testnet_venues) if symbol == "BTC" else None,
                yerr=[err_low, err_high],
                capsize=2.5,
                error_kw={"elinewidth": 1.0, "ecolor": "#24292F"},
                zorder=3,
            )

        ax.set_title(f"{symbol}-PERP", pad=8)
        ax.set_xticks(x)
        ax.set_xticklabels([_format_tier_label(t) for t in tiers])
        ax.set_xlabel("Order Notional Size", labelpad=6)
        if symbol == "BTC":
            ax.set_ylabel("All-in Execution Cost (bps)")
        ax.set_ylim(bottom=0)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    fig.suptitle(
        f"All-in One-Way Execution Cost by Notional Tier (Slippage + Taker Fee, n={n_snapshots} rounds)",
        y=0.96,
    )
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.90),
        ncol=len(venues),
        frameon=False,
    )
    fig.subplots_adjust(left=0.055, right=0.985, top=0.79, bottom=0.16, wspace=0.18)
    _add_footnote(fig, testnet_venues, "Error bars: 95% non-parametric bootstrap CI (5,000 resamples).")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=300)
    plt.close(fig)
    return output_path


def plot_slippage_curves(
    summary_df: pd.DataFrame,
    output_path: Path,
    *,
    n_snapshots: int,
    testnet_venues: set[str],
) -> Path:
    """Plot walk-the-book slippage curves (excluding fee) across notional sizes with 95% CI bands."""
    _apply_style()
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 5.8), sharey=False)

    tiers = sorted(summary_df["size_tier_usd"].unique())
    venues = [v for v in VENUE_ORDER if v in summary_df["venue"].unique()]

    for ax, symbol in zip(axes, SYMBOLS, strict=True):
        sub = summary_df[summary_df["symbol"] == symbol]
        for venue in venues:
            v_sub = sub[sub["venue"] == venue].set_index("size_tier_usd").reindex(tiers)
            means = v_sub["slippage_mean_bps"].to_numpy(dtype=float)
            ci_low = v_sub["slippage_ci_low_bps"].to_numpy(dtype=float)
            ci_high = v_sub["slippage_ci_high_bps"].to_numpy(dtype=float)
            color = VENUE_COLORS[venue]

            ax.plot(
                tiers,
                means,
                marker=VENUE_MARKERS[venue],
                linewidth=2.0,
                markersize=6,
                color=color,
                label=_venue_display(venue, testnet_venues) if symbol == "BTC" else None,
                zorder=4,
            )
            ax.fill_between(tiers, ci_low, ci_high, color=color, alpha=0.16, zorder=2)

        ax.set_xscale("log")
        ax.set_xticks(tiers)
        ax.set_xticklabels([_format_tier_label(t) for t in tiers])
        ax.minorticks_off()
        ax.set_title(f"{symbol}-PERP", pad=8)
        ax.set_xlabel("Order Notional Size (log scale)", labelpad=6)
        if symbol == "BTC":
            ax.set_ylabel("Mid-Referenced Slippage (bps)")
        ax.set_ylim(bottom=0)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    fig.suptitle(
        f"Walk-the-Book Orderbook Slippage Curves (Excluding Taker Fees, n={n_snapshots} rounds)",
        y=0.96,
    )
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.90),
        ncol=len(venues),
        frameon=False,
    )
    fig.subplots_adjust(left=0.055, right=0.985, top=0.79, bottom=0.16, wspace=0.18)
    _add_footnote(fig, testnet_venues, "Shaded bands: 95% bootstrap CI across buy & sell walks.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=300)
    plt.close(fig)
    return output_path


def plot_funding_rate_comparison(
    funding_summary_df: pd.DataFrame,
    output_path: Path,
    *,
    n_snapshots: int,
    testnet_venues: set[str],
) -> Path:
    """Plot annualized funding rates (APR %) across venues and symbols with 95% CI whiskers."""
    _apply_style()
    fig, ax = plt.subplots(figsize=(11.0, 5.6))

    venues = [v for v in VENUE_ORDER if v in funding_summary_df["venue"].unique()]
    x = np.arange(len(SYMBOLS))
    bar_width = 0.19
    offsets = np.linspace(-(len(venues) - 1) / 2, (len(venues) - 1) / 2, len(venues)) * bar_width

    for idx, venue in enumerate(venues):
        v_sub = funding_summary_df[funding_summary_df["venue"] == venue].set_index("symbol").reindex(SYMBOLS)
        means = v_sub["apr_mean_pct"].to_numpy(dtype=float)
        err_low = np.clip(means - v_sub["apr_ci_low_pct"].to_numpy(dtype=float), 0.0, None)
        err_high = np.clip(v_sub["apr_ci_high_pct"].to_numpy(dtype=float) - means, 0.0, None)

        ax.bar(
            x + offsets[idx],
            means,
            width=bar_width * 0.92,
            color=VENUE_COLORS[venue],
            alpha=0.92,
            label=_venue_display(venue, testnet_venues),
            yerr=[err_low, err_high],
            capsize=3,
            error_kw={"elinewidth": 1.0, "ecolor": "#24292F"},
            zorder=3,
        )

    ax.axhline(0.0, color="#24292F", linewidth=0.9, zorder=2)
    ax.set_xticks(x)
    ax.set_xticklabels([f"{s}-PERP" for s in SYMBOLS])
    ax.set_ylabel("Annualized Funding Rate (APR %)")
    ax.set_title(
        f"Normalized Annualized Perpetual Funding Rates (1h & 8h Standardized, n={n_snapshots} rounds)",
        pad=12,
    )
    ax.legend(loc="upper right", frameon=True, facecolor="#FFFFFF", edgecolor="#D0D7DE")
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    fig.subplots_adjust(left=0.08, right=0.97, top=0.88, bottom=0.14)
    _add_footnote(fig, testnet_venues, "APR = funding_rate * (8760 / interval_hours) * 100%.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=300)
    plt.close(fig)
    return output_path


def plot_liquidity_depth_profile(
    depth_summary_df: pd.DataFrame,
    output_path: Path,
    *,
    n_snapshots: int,
    testnet_venues: set[str],
) -> Path:
    """Plot cumulative resting orderbook depth (USD, log scale) within +/- 5, 10, 25, 50 bps."""
    _apply_style()
    fig, axes = plt.subplots(1, 3, figsize=(15.5, 5.8), sharey=False)

    bands = sorted(depth_summary_df["band_bps"].unique())
    x = np.arange(len(bands))
    venues = [v for v in VENUE_ORDER if v in depth_summary_df["venue"].unique()]
    bar_width = 0.19
    offsets = np.linspace(-(len(venues) - 1) / 2, (len(venues) - 1) / 2, len(venues)) * bar_width

    def _usd_fmt(val: float, _pos: int) -> str:
        if val >= 1_000_000_000:
            return f"${val / 1_000_000_000:.1f}B"
        if val >= 1_000_000:
            return f"${val / 1_000_000:.0f}M" if val >= 10_000_000 else f"${val / 1_000_000:.1f}M"
        if val >= 1_000:
            return f"${val / 1_000:.0f}k"
        return f"${val:.0f}"

    for ax, symbol in zip(axes, SYMBOLS, strict=True):
        sub = depth_summary_df[depth_summary_df["symbol"] == symbol]
        for idx, venue in enumerate(venues):
            v_sub = sub[sub["venue"] == venue].set_index("band_bps").reindex(bands)
            means = np.clip(v_sub["depth_mean_usd"].to_numpy(dtype=float), 1.0, None)
            ax.bar(
                x + offsets[idx],
                means,
                width=bar_width * 0.92,
                color=VENUE_COLORS[venue],
                alpha=0.92,
                label=_venue_display(venue, testnet_venues) if symbol == "BTC" else None,
                zorder=3,
            )

        ax.set_yscale("log")
        ax.set_title(f"{symbol}-PERP", pad=8)
        ax.set_xticks(x)
        ax.set_xticklabels([f"±{int(b)} bps" for b in bands])
        ax.set_xlabel("Distance from Mid Price", labelpad=6)
        ax.yaxis.set_major_formatter(mtick.FuncFormatter(_usd_fmt))
        if symbol == "BTC":
            ax.set_ylabel("Cumulative Resting Depth (USD, log scale)")
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)

    fig.suptitle(
        f"Top-of-Book & Near-Touch Liquidity Depth Profile (Bid + Ask USD, n={n_snapshots} rounds)",
        y=0.96,
    )
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.90),
        ncol=len(venues),
        frameon=False,
    )
    fig.subplots_adjust(left=0.065, right=0.985, top=0.79, bottom=0.16, wspace=0.22)
    _add_footnote(fig, testnet_venues, "Y-axis on log10 scale to preserve visibility across CEX/DEX liquidity tiers.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=300)
    plt.close(fig)
    return output_path
