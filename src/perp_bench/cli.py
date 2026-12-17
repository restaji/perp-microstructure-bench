"""CLI entrypoint for collecting live exchange snapshots or seeding synthetic data."""

from __future__ import annotations

import argparse
import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import numpy as np

from perp_bench.collectors import build_collectors
from perp_bench.config import SYMBOLS, get_venue_configs
from perp_bench.dashboard import serve_dashboard
from perp_bench.models import FundingSnapshot, OrderbookLevel, OrderbookSnapshot
from perp_bench.storage import StorageManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("perp_bench.cli")


async def run_collection(
    *,
    snapshots: int,
    interval_s: float,
    venues: list[str],
    symbols: list[str],
    raw_dir: Path,
    db_path: Path,
    binance_fallback_testnet: bool,
    timeout_s: float,
) -> dict[str, int]:
    """Run N concurrent multi-venue collection rounds and persist to Parquet + DuckDB."""
    collectors = build_collectors(
        venues=venues,
        timeout_s=timeout_s,
        binance_fallback_testnet=binance_fallback_testnet,
    )
    storage = StorageManager(raw_dir=raw_dir, duckdb_path=db_path)

    async with httpx.AsyncClient(
        headers={"User-Agent": "perp-microstructure-bench/0.1"},
        follow_redirects=True,
    ) as client:
        for round_idx in range(1, snapshots + 1):
            round_id = f"snap_{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
            logger.info("Round %d/%d (%s) across %s", round_idx, snapshots, round_id, list(collectors.keys()))

            batches = await asyncio.gather(
                *[
                    collector.collect_batch(client, symbols, round_id)
                    for collector in collectors.values()
                ],
                return_exceptions=True,
            )

            all_obs: list[OrderbookSnapshot] = []
            all_funding: list[FundingSnapshot] = []
            for venue_name, batch in zip(collectors.keys(), batches, strict=True):
                if isinstance(batch, Exception):
                    logger.error("Collector %s crashed in round %d: %s", venue_name, round_idx, batch)
                    continue
                for err in batch.errors:
                    logger.warning("Partial error (%s): %s", venue_name, err)
                all_obs.extend(batch.orderbooks)
                all_funding.extend(batch.funding)

            storage.write_parquet_batch(
                all_obs,
                all_funding,
                batch_tag=f"r{round_idx:03d}_{round_id}",
            )
            logger.info(
                "Round %d persisted: %d orderbooks, %d funding rows",
                round_idx,
                len(all_obs),
                len(all_funding),
            )

            if round_idx < snapshots and interval_s > 0:
                await asyncio.sleep(interval_s)

    counts = storage.sync_duckdb()
    logger.info("DuckDB warehouse synced: %s", counts)
    return counts


def seed_synthetic_data(
    *,
    snapshots: int,
    raw_dir: Path,
    db_path: Path,
    seed: int = 42,
) -> dict[str, int]:
    """Generate deterministic realistic L2 orderbook and funding snapshots for offline testing/CI."""
    rng = np.random.default_rng(seed)
    configs = get_venue_configs()
    storage = StorageManager(raw_dir=raw_dir, duckdb_path=db_path)

    base_prices = {"BTC": 45_750.0, "ETH": 1_435.0, "SOL": 57.0}
    venue_profiles = {
        "binance": {"half_spread_bps": 0.4, "step_bps": 0.5, "base_lvl_usd": 45_000.0, "funding_8h": 0.00010, "oi_mult": 1.0},
        "hyperliquid": {"half_spread_bps": 0.9, "step_bps": 0.8, "base_lvl_usd": 32_000.0, "funding_8h": 0.00010, "oi_mult": 0.45},
        "dydx": {"half_spread_bps": 1.6, "step_bps": 1.4, "base_lvl_usd": 18_000.0, "funding_8h": 0.00013, "oi_mult": 0.08},
        "orderly": {"half_spread_bps": 2.2, "step_bps": 1.8, "base_lvl_usd": 12_000.0, "funding_8h": 0.00009, "oi_mult": 0.03},
    }

    t0 = datetime(2026, 12, 17, 12, 0, 0, tzinfo=UTC)
    all_obs: list[OrderbookSnapshot] = []
    all_funding: list[FundingSnapshot] = []

    for i in range(snapshots):
        ts = t0 + timedelta(seconds=2 * i)
        snap_id = f"seed_{i:04d}"
        for sym in SYMBOLS:
            mid = base_prices[sym] * (1.0 + rng.normal(0.0, 0.0003))
            sym_scale = {"BTC": 1.0, "ETH": 0.65, "SOL": 0.30}[sym]
            for venue_name, spec in configs.items():
                prof = venue_profiles[venue_name]
                half_sp = (prof["half_spread_bps"] / 10_000.0) * (1.0 + rng.uniform(-0.15, 0.20))
                step = prof["step_bps"] / 10_000.0
                best_bid = mid * (1.0 - half_sp)
                best_ask = mid * (1.0 + half_sp)

                bids: list[OrderbookLevel] = []
                asks: list[OrderbookLevel] = []
                for lvl in range(25):
                    bid_px = best_bid * (1.0 - lvl * step)
                    ask_px = best_ask * (1.0 + lvl * step)
                    lvl_usd = prof["base_lvl_usd"] * sym_scale * (1.0 + 0.12 * lvl) * rng.uniform(0.75, 1.30)
                    bids.append(OrderbookLevel(price=round(bid_px, 4), size=round(lvl_usd / bid_px, 6)))
                    asks.append(OrderbookLevel(price=round(ask_px, 4), size=round(lvl_usd / ask_px, 6)))

                all_obs.append(
                    OrderbookSnapshot(
                        snapshot_id=snap_id,
                        collected_at_utc=ts,
                        exchange_ts_ms=int(ts.timestamp() * 1000),
                        venue=venue_name,
                        symbol=sym,
                        native_symbol=spec.symbol_map[sym],
                        bids=bids,
                        asks=asks,
                        latency_ms=float(rng.uniform(25.0, 120.0)),
                        data_source="synthetic",
                    )
                )

                # Convert 8h reference funding to venue native interval
                rate = prof["funding_8h"] * (spec.funding_interval_hours / 8.0) * (1.0 + rng.normal(0.0, 0.05))
                all_funding.append(
                    FundingSnapshot(
                        snapshot_id=snap_id,
                        collected_at_utc=ts,
                        venue=venue_name,
                        symbol=sym,
                        native_symbol=spec.symbol_map[sym],
                        funding_rate=float(rate),
                        funding_interval_hours=spec.funding_interval_hours,
                        mark_price=round(mid * (1.0 + rng.normal(0.0, 0.0001)), 4),
                        index_price=round(mid, 4),
                        open_interest=round(500_000_000.0 * sym_scale * prof["oi_mult"], 2),
                        volume_24h_usd=round(1_200_000_000.0 * sym_scale * prof["oi_mult"], 2),
                        next_funding_time_ms=int((ts + timedelta(hours=1)).timestamp() * 1000),
                        data_source="synthetic",
                    )
                )

    return storage.persist_batch(all_obs, all_funding, batch_tag="synthetic_seed")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="perp-bench",
        description="Cross-venue perpetual futures microstructure benchmark CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    collect_p = sub.add_parser("collect", help="Collect live orderbook and funding snapshots")
    collect_p.add_argument("--snapshots", type=int, default=15, help="Number of polling rounds (default: 15)")
    collect_p.add_argument("--interval", type=float, default=2.0, help="Seconds between rounds (default: 2.0)")
    collect_p.add_argument(
        "--venues",
        type=str,
        default="hyperliquid,dydx,orderly,binance",
        help="Comma-separated venues",
    )
    collect_p.add_argument(
        "--symbols",
        type=str,
        default="BTC,ETH,SOL",
        help="Comma-separated symbols",
    )
    collect_p.add_argument(
        "--binance-fallback-testnet",
        action="store_true",
        help="Allow fallback to Binance Futures testnet if fapi.binance.com is blocked",
    )
    collect_p.add_argument("--timeout", type=float, default=12.0, help="Per-request timeout in seconds")
    collect_p.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    collect_p.add_argument("--db-path", type=Path, default=Path("data/warehouse.duckdb"))

    seed_p = sub.add_parser("seed", help="Generate deterministic synthetic data for offline CI/testing")
    seed_p.add_argument("--snapshots", type=int, default=12)
    seed_p.add_argument("--seed", type=int, default=42)
    seed_p.add_argument("--raw-dir", type=Path, default=Path("data/raw"))
    seed_p.add_argument("--db-path", type=Path, default=Path("data/warehouse.duckdb"))

    ui_p = sub.add_parser("ui", help="Launch local interactive web dashboard")
    ui_p.add_argument("--host", type=str, default="127.0.0.1")
    ui_p.add_argument("--port", type=int, default=8501)
    ui_p.add_argument("--db-path", type=Path, default=Path("data/warehouse.duckdb"))
    ui_p.add_argument("--docs-dir", type=Path, default=Path("docs"))

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "collect":
        venues = [v.strip() for v in args.venues.split(",") if v.strip()]
        symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
        asyncio.run(
            run_collection(
                snapshots=args.snapshots,
                interval_s=args.interval,
                venues=venues,
                symbols=symbols,
                raw_dir=args.raw_dir,
                db_path=args.db_path,
                binance_fallback_testnet=args.binance_fallback_testnet,
                timeout_s=args.timeout,
            )
        )
        return 0

    if args.command == "seed":
        counts = seed_synthetic_data(
            snapshots=args.snapshots,
            raw_dir=args.raw_dir,
            db_path=args.db_path,
            seed=args.seed,
        )
        logger.info("Synthetic seed complete: %s", counts)
        return 0

    if args.command == "ui":
        serve_dashboard(
            db_path=args.db_path,
            docs_dir=args.docs_dir,
            host=args.host,
            port=args.port,
        )
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
