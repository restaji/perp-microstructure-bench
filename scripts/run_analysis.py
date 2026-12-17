"""Run cross-venue microstructure analysis, DuckDB/dbt parity verification, bootstrap 95% CIs, and charts."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

from perp_bench.analytics import (
    bootstrap_ci,
    compute_depth_profile,
    compute_snapshot_slippage,
    plot_execution_cost_by_tier,
    plot_funding_rate_comparison,
    plot_liquidity_depth_profile,
    plot_slippage_curves,
)
from perp_bench.config import DEPTH_BANDS_BPS, NOTIONAL_TIERS_USD, get_venue_configs


def run_analysis(db_path: Path, docs_dir: Path, n_resamples: int = 5000, seed: int = 42) -> dict:
    """Execute Python vs dbt SQL parity check, bootstrap inference, and chart export."""
    if not db_path.exists():
        raise FileNotFoundError(f"DuckDB warehouse not found: {db_path}")

    configs = get_venue_configs()
    taker_fees = {name: spec.taker_fee_bps for name, spec in configs.items()}

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        df_levels = con.execute("SELECT * FROM raw_orderbook_levels").fetchdf()
        df_funding_stg = con.execute("SELECT * FROM stg_funding_rates").fetchdf()
        df_walk_sql = con.execute("SELECT * FROM int_walk_the_book").fetchdf()
    finally:
        con.close()

    if df_levels.empty:
        raise RuntimeError("raw_orderbook_levels is empty; run collect or seed first.")

    # 1. Python walk-the-book & parity check against DuckDB int_walk_the_book
    df_walk_py = compute_snapshot_slippage(
        df_levels,
        tiers=NOTIONAL_TIERS_USD,
        taker_fees_bps=taker_fees,
    )

    merged = df_walk_py.merge(
        df_walk_sql[["walk_key", "slippage_bps", "total_execution_cost_bps"]],
        on="walk_key",
        suffixes=("_py", "_sql"),
        how="inner",
    )
    if merged.empty or len(merged) != len(df_walk_sql):
        raise AssertionError(
            f"Walk-the-book row mismatch: python={len(df_walk_py)}, sql={len(df_walk_sql)}, matched={len(merged)}"
        )

    max_slippage_diff = float(
        (merged["slippage_bps_py"] - merged["slippage_bps_sql"]).abs().max()
    )
    max_cost_diff = float(
        (merged["total_execution_cost_bps_py"] - merged["total_execution_cost_bps_sql"])
        .abs()
        .max()
    )
    if max(max_slippage_diff, max_cost_diff) >= 1e-4:
        raise AssertionError(
            f"Python vs DuckDB parity check failed: max_slippage_diff={max_slippage_diff}, max_cost_diff={max_cost_diff}"
        )

    # 2. Bootstrap 95% CI across (venue, symbol, size_tier_usd) combining buy & sell walks
    exec_rows: list[dict] = []
    for (venue, symbol, tier), grp in df_walk_py.groupby(
        ["venue", "symbol", "size_tier_usd"], sort=True
    ):
        slip_vals = grp["slippage_bps"].dropna().to_numpy(dtype=float)
        cost_vals = grp["total_execution_cost_bps"].dropna().to_numpy(dtype=float)
        slip_bs = bootstrap_ci(slip_vals, stat_fn=np.mean, n_resamples=n_resamples, seed=seed)
        cost_bs = bootstrap_ci(cost_vals, stat_fn=np.mean, n_resamples=n_resamples, seed=seed)
        exec_rows.append(
            {
                "venue": venue,
                "symbol": symbol,
                "size_tier_usd": float(tier),
                "n_walks": int(len(grp)),
                "n_snapshots": int(grp["snapshot_id"].nunique()),
                "full_fill_rate": float(grp["is_full_fill"].mean()),
                "avg_spread_bps": float(grp["spread_bps"].mean()),
                "taker_fee_bps": float(grp["taker_fee_bps"].iloc[0]),
                "slippage_mean_bps": slip_bs.estimate,
                "slippage_ci_low_bps": slip_bs.ci_low,
                "slippage_ci_high_bps": slip_bs.ci_high,
                "cost_mean_bps": cost_bs.estimate,
                "cost_ci_low_bps": cost_bs.ci_low,
                "cost_ci_high_bps": cost_bs.ci_high,
                "data_source": str(grp["data_source"].iloc[0]),
            }
        )
    exec_summary_df = pd.DataFrame(exec_rows).sort_values(["symbol", "size_tier_usd", "cost_mean_bps"])

    # 3. Funding rate bootstrap 95% CI
    funding_rows: list[dict] = []
    for (venue, symbol), grp in df_funding_stg.groupby(["venue", "symbol"], sort=True):
        apr_vals = grp["annualized_funding_apr_pct"].dropna().to_numpy(dtype=float)
        apr_bs = bootstrap_ci(apr_vals, stat_fn=np.mean, n_resamples=n_resamples, seed=seed)
        funding_rows.append(
            {
                "venue": venue,
                "symbol": symbol,
                "n_snapshots": int(len(grp)),
                "funding_interval_hours": int(grp["funding_interval_hours"].iloc[0]),
                "funding_8h_bps": float(grp["funding_rate_8h"].mean() * 10_000.0),
                "apr_mean_pct": apr_bs.estimate,
                "apr_ci_low_pct": apr_bs.ci_low,
                "apr_ci_high_pct": apr_bs.ci_high,
                "avg_basis_bps": float(grp["basis_bps"].mean()) if grp["basis_bps"].notna().any() else None,
                "avg_open_interest_usd": float(grp["open_interest_usd"].mean())
                if grp["open_interest_usd"].notna().any()
                else None,
                "avg_volume_24h_usd": float(grp["volume_24h_usd"].mean())
                if grp["volume_24h_usd"].notna().any()
                else None,
                "data_source": str(grp["data_source"].iloc[0]),
            }
        )
    funding_summary_df = pd.DataFrame(funding_rows)

    # 4. Depth profile summary
    df_depth = compute_depth_profile(df_levels, bands_bps=DEPTH_BANDS_BPS)
    depth_summary_df = (
        df_depth.groupby(["venue", "symbol", "band_bps"], as_index=False)["depth_usd"]
        .mean()
        .rename(columns={"depth_usd": "depth_mean_usd"})
    )

    # 5. Export CSV, JSON, and 4 publication charts
    docs_dir.mkdir(parents=True, exist_ok=True)
    charts_dir = docs_dir / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)

    exec_csv_path = docs_dir / "execution_cost_summary.csv"
    exec_summary_df.to_csv(exec_csv_path, index=False, float_format="%.6f")

    testnet_venues = set(
        df_levels.loc[df_levels["data_source"] == "testnet_fallback", "venue"].unique()
    )
    n_rounds = int(df_walk_py["snapshot_id"].nunique())

    chart_paths = [
        plot_execution_cost_by_tier(
            exec_summary_df,
            charts_dir / "execution_cost_by_tier.png",
            n_snapshots=n_rounds,
            testnet_venues=testnet_venues,
        ),
        plot_slippage_curves(
            exec_summary_df,
            charts_dir / "slippage_curves.png",
            n_snapshots=n_rounds,
            testnet_venues=testnet_venues,
        ),
        plot_funding_rate_comparison(
            funding_summary_df,
            charts_dir / "funding_rate_comparison.png",
            n_snapshots=n_rounds,
            testnet_venues=testnet_venues,
        ),
        plot_liquidity_depth_profile(
            depth_summary_df,
            charts_dir / "liquidity_depth_profile.png",
            n_snapshots=n_rounds,
            testnet_venues=testnet_venues,
        ),
    ]

    summary_payload = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "n_snapshots": n_rounds,
        "parity_check": {
            "rows_matched": int(len(merged)),
            "max_slippage_diff_bps": max_slippage_diff,
            "max_total_cost_diff_bps": max_cost_diff,
            "status": "PASS",
        },
        "data_sources": (
            df_levels.groupby("venue")["data_source"].first().to_dict()
        ),
        "execution_cost_by_tier": exec_summary_df.to_dict(orient="records"),
        "funding_comparison": funding_summary_df.to_dict(orient="records"),
        "depth_profile": depth_summary_df.to_dict(orient="records"),
        "charts": [str(p) for p in chart_paths],
    }

    summary_json_path = docs_dir / "analysis_summary.json"
    summary_json_path.write_text(json.dumps(summary_payload, indent=2), encoding="utf-8")

    # Print concise Markdown table
    print(
        f"Parity Check: PASS (matched={len(merged)} rows, max_diff={max(max_slippage_diff, max_cost_diff):.2e} bps)"
    )
    print(f"Summary JSON: {summary_json_path}")
    print(f"Summary CSV:  {exec_csv_path}")
    print("\n### Execution Cost Summary (Mean All-In Cost in bps, 95% Bootstrap CI)\n")
    print(
        exec_summary_df[
            [
                "symbol",
                "size_tier_usd",
                "venue",
                "avg_spread_bps",
                "slippage_mean_bps",
                "taker_fee_bps",
                "cost_mean_bps",
                "cost_ci_low_bps",
                "cost_ci_high_bps",
                "full_fill_rate",
            ]
        ].to_markdown(index=False, floatfmt=".3f")
    )
    return summary_payload


def main() -> int:
    parser = argparse.ArgumentParser(description="Run microstructure analytics and chart generation")
    parser.add_argument("--db-path", type=Path, default=Path("data/warehouse.duckdb"))
    parser.add_argument("--docs-dir", type=Path, default=Path("docs"))
    parser.add_argument("--resamples", type=int, default=5000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    run_analysis(
        db_path=args.db_path,
        docs_dir=args.docs_dir,
        n_resamples=args.resamples,
        seed=args.seed,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
