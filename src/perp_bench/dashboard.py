"""Local interactive web dashboard backend for perp-microstructure-bench."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import duckdb
import numpy as np
import pandas as pd

from perp_bench.analytics.bootstrap import bootstrap_ci
from perp_bench.config import get_venue_configs

STATIC_DIR = Path(__file__).resolve().parent / "static"

VENUE_META: dict[str, dict[str, Any]] = {
    "hyperliquid": {"label": "Hyperliquid", "color": "#009E73"},
    "dydx": {"label": "dYdX v4", "color": "#56B4E9"},
    "orderly": {"label": "Orderly", "color": "#E69F00"},
    "binance": {"label": "Binance Futures", "color": "#0072B2"},
}


def _clean_value(val: Any) -> Any:
    """Convert pandas/numpy scalars and NaNs into clean JSON-serializable Python types."""
    if val is None:
        return None
    if isinstance(val, (pd.Timestamp, datetime)):
        return val.isoformat()
    if isinstance(val, (np.integer,)):
        return int(val)
    if isinstance(val, (np.floating, float)):
        fval = float(val)
        return None if (math.isnan(fval) or math.isinf(fval)) else fval
    if isinstance(val, (np.bool_, bool)):
        return bool(val)
    return val


def _df_to_records(df: pd.DataFrame) -> list[dict[str, Any]]:
    return [
        {col: _clean_value(val) for col, val in row.items()}
        for row in df.to_dict(orient="records")
    ]


def build_dashboard_payload(
    db_path: Path,
    summary_json_path: Path | None = None,
) -> dict[str, Any]:
    """Read DuckDB marts/staging and summary metadata into a JSON-ready UI payload."""
    if not db_path.exists():
        raise FileNotFoundError(f"DuckDB warehouse not found: {db_path}")

    configs = get_venue_configs()
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        exec_by_side_df = con.execute(
            """
            SELECT
                venue,
                symbol,
                CAST(size_tier_usd AS DOUBLE) AS size_tier_usd,
                side,
                data_source,
                n_snapshots,
                full_fill_rate,
                avg_mid_price,
                avg_spread_bps,
                avg_slippage_bps,
                taker_fee_bps,
                avg_total_execution_cost_bps,
                avg_levels_consumed,
                avg_depth_10bps_usd,
                avg_depth_50bps_usd
            FROM mart_execution_cost_by_tier
            ORDER BY symbol, size_tier_usd, side, avg_total_execution_cost_bps
            """
        ).fetchdf()

        funding_df = con.execute(
            """
            SELECT
                venue,
                symbol,
                data_source,
                n_snapshots,
                CAST(funding_interval_hours AS INTEGER) AS funding_interval_hours,
                avg_funding_rate_8h_bps,
                avg_annualized_funding_apr_pct,
                std_annualized_funding_apr_pct,
                avg_basis_bps,
                avg_open_interest_usd,
                avg_volume_24h_usd
            FROM mart_funding_comparison
            ORDER BY symbol, avg_annualized_funding_apr_pct DESC
            """
        ).fetchdf()

        depth_df = con.execute(
            """
            SELECT
                venue,
                symbol,
                AVG(depth_5bps_usd) AS depth_5bps_usd,
                AVG(depth_10bps_usd) AS depth_10bps_usd,
                AVG(depth_25bps_usd) AS depth_25bps_usd,
                AVG(depth_50bps_usd) AS depth_50bps_usd,
                AVG(spread_bps) AS avg_spread_bps,
                AVG(mid_price) AS avg_mid_price,
                COUNT(DISTINCT snapshot_id) AS n_snapshots,
                ANY_VALUE(data_source) AS data_source
            FROM stg_bbo_snapshots
            GROUP BY venue, symbol
            ORDER BY symbol, venue
            """
        ).fetchdf()

        ladder_df = con.execute(
            """
            WITH latest_snap AS (
                SELECT
                    venue,
                    symbol,
                    snapshot_id,
                    collected_at_utc,
                    ROW_NUMBER() OVER (
                        PARTITION BY venue, symbol
                        ORDER BY collected_at_utc DESC, snapshot_id DESC
                    ) AS rn
                FROM stg_bbo_snapshots
            )
            SELECT
                l.venue,
                l.symbol,
                l.side,
                CAST(l.book_level AS INTEGER) AS book_level,
                l.price,
                l.size,
                l.level_notional_usd,
                l.cum_notional_usd,
                l.collected_at_utc,
                l.data_source
            FROM stg_orderbook_levels l
            INNER JOIN latest_snap s
                ON l.venue = s.venue
               AND l.symbol = s.symbol
               AND l.snapshot_id = s.snapshot_id
            WHERE s.rn = 1
              AND l.book_level <= 10
            ORDER BY l.symbol, l.venue, l.side, l.book_level
            """
        ).fetchdf()

        summary_data: dict[str, Any] | None = None
        if summary_json_path and summary_json_path.exists():
            summary_data = json.loads(summary_json_path.read_text(encoding="utf-8"))

        if summary_data and "execution_cost_by_tier" in summary_data:
            execution_with_ci = summary_data["execution_cost_by_tier"]
            parity_check = summary_data.get("parity_check")
            generated_at = summary_data.get("generated_at_utc") or datetime.now(UTC).isoformat()
            n_snapshots = int(summary_data.get("n_snapshots") or 0)
        else:
            walk_df = con.execute(
                """
                SELECT
                    venue,
                    symbol,
                    CAST(size_tier_usd AS DOUBLE) AS size_tier_usd,
                    snapshot_id,
                    is_full_fill,
                    spread_bps,
                    taker_fee_bps,
                    slippage_bps,
                    total_execution_cost_bps,
                    data_source
                FROM int_walk_the_book
                """
            ).fetchdf()
            execution_with_ci = []
            for (venue, symbol, tier), grp in walk_df.groupby(
                ["venue", "symbol", "size_tier_usd"], sort=True
            ):
                slip_bs = bootstrap_ci(
                    grp["slippage_bps"].dropna().to_numpy(dtype=float),
                    stat_fn=np.mean,
                    n_resamples=1000,
                    seed=42,
                )
                cost_bs = bootstrap_ci(
                    grp["total_execution_cost_bps"].dropna().to_numpy(dtype=float),
                    stat_fn=np.mean,
                    n_resamples=1000,
                    seed=42,
                )
                execution_with_ci.append(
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
            parity_check = None
            generated_at = datetime.now(UTC).isoformat()
            n_snapshots = int(walk_df["snapshot_id"].nunique()) if not walk_df.empty else 0
    finally:
        con.close()

    data_sources = (
        {str(row["venue"]): str(row["data_source"]) for row in _df_to_records(depth_df)}
        if not depth_df.empty
        else {}
    )

    depth_profile_rows: list[dict[str, Any]] = []
    for rec in _df_to_records(depth_df):
        for band, col in (
            (5.0, "depth_5bps_usd"),
            (10.0, "depth_10bps_usd"),
            (25.0, "depth_25bps_usd"),
            (50.0, "depth_50bps_usd"),
        ):
            depth_profile_rows.append(
                {
                    "venue": rec["venue"],
                    "symbol": rec["symbol"],
                    "band_bps": band,
                    "depth_mean_usd": rec[col],
                }
            )

    venues_meta = {
        name: {
            "name": name,
            "label": VENUE_META.get(name, {}).get("label", spec.display_name),
            "color": VENUE_META.get(name, {}).get("color", "#6E7781"),
            "venue_type": spec.venue_type,
            "taker_fee_bps": spec.taker_fee_bps,
            "funding_interval_hours": spec.funding_interval_hours,
            "data_source": data_sources.get(name, "mainnet"),
        }
        for name, spec in configs.items()
    }

    return {
        "meta": {
            "generated_at_utc": generated_at,
            "n_snapshots": n_snapshots,
            "data_sources": data_sources,
            "parity_check": parity_check,
            "venues": venues_meta,
        },
        "execution_by_side": _df_to_records(exec_by_side_df),
        "execution_with_ci": execution_with_ci,
        "funding_comparison": _df_to_records(funding_df),
        "depth_profile": depth_profile_rows,
        "orderbook_ladder": _df_to_records(ladder_df),
    }


class _DashboardHandler(BaseHTTPRequestHandler):
    """Minimal read-only HTTP handler serving index.html and /api/overview."""

    def __init__(
        self,
        *args: Any,
        db_path: Path,
        summary_json_path: Path | None,
        **kwargs: Any,
    ) -> None:
        self.db_path = db_path
        self.summary_json_path = summary_json_path
        super().__init__(*args, **kwargs)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path == "/favicon.ico":
            self.send_response(HTTPStatus.NO_CONTENT)
            self.end_headers()
            return

        if path == "/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return

        if path == "/api/overview":
            try:
                payload = build_dashboard_payload(self.db_path, self.summary_json_path)
            except Exception as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.OK, payload)
            return

        if path in ("/", "/index.html"):
            index_file = STATIC_DIR / "index.html"
            if not index_file.exists():
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "index.html missing"})
                return
            body = index_file.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown path: {path}"})


def serve_dashboard(
    db_path: Path,
    docs_dir: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8501,
) -> None:
    """Start blocking ThreadingHTTPServer for the local microstructure dashboard."""
    summary_json = docs_dir / "analysis_summary.json"
    handler = partial(
        _DashboardHandler,
        db_path=Path(db_path),
        summary_json_path=summary_json if summary_json.exists() else None,
    )
    server = ThreadingHTTPServer((host, port), handler)
    print(f"perp-microstructure-bench UI running at http://{host}:{port} (Ctrl+C to stop)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
