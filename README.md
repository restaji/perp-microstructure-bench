# perp-microstructure-bench

[![Live Demo](https://img.shields.io/badge/Live%20Demo-perp--microstructure--bench.vercel.app-009E73?logo=vercel&logoColor=white)](https://perp-microstructure-bench.vercel.app)
[![CI](https://github.com/restaji/perp-microstructure-bench/actions/workflows/ci.yml/badge.svg)](https://github.com/restaji/perp-microstructure-bench/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)
![DuckDB](https://img.shields.io/badge/DuckDB-warehouse-FFF000.svg)
![dbt-duckdb](https://img.shields.io/badge/dbt--duckdb-analytics-FF694B.svg)
![pytest](https://img.shields.io/badge/tests-pytest-0A9EDC.svg)

A cross-venue perpetual futures microstructure benchmark measuring **all-in one-way execution cost** (walk-the-book slippage + taker fee), **orderbook liquidity depth**, and **interval-normalized funding rates** across **Hyperliquid**, **dYdX v4**, **Orderly Network**, and **Binance Futures** (`BTC`, `ETH`, `SOL`).

---

## Executive Summary

Execution quality on perpetual DEXs vs. centralized venues cannot be evaluated from top-of-book quoted spread alone. This repository implements an end-to-end, reproducible data engineering and quantitative microstructure pipeline:

1. **Async Multi-Venue Ingestion (`httpx` + `websockets`)** — Concurrently polls public L2 orderbooks and funding/OI metadata across all four venues, writing Hive-partitioned Parquet files and materializing idempotent raw tables in DuckDB.
2. **Analytics Engineering (`dbt-duckdb`)** — Transforms raw L2 levels into cleaned BBO/depth snapshots, cross-venue 1h/8h standardized funding rates, an exact SQL walk-the-book simulation (`int_walk_the_book`) across **$1k / $10k / $50k / $100k** notional tiers, and production mart tables guarded by schema and singular invariant tests.
3. **Quantitative Verification & Statistical Inference (`scipy` + `matplotlib`)** — Verifies exact numerical parity (`max_diff = 3.19e-12 bps` across 1,440 walks) between Python and DuckDB SQL, computes 5,000-resample non-parametric **95% bootstrap confidence intervals**, and exports publication-grade visualizations to `docs/charts/`.

---

## Architecture

```
+-----------------------+     +-----------------------+     +-----------------------+     +-----------------------+
|   Hyperliquid (REST)  |     |     dYdX v4 (REST)    |     | Orderly (WS + REST)   |     | Binance Futures (REST)|
|  l2Book + assetCtxs   |     | orderbooks + markets  |     | @orderbook + futures  |     | depth + premiumIndex  |
+-----------+-----------+     +-----------+-----------+     +-----------+-----------+     +-----------+-----------+
            |                             |                             |                             |
            +-----------------------------+--------------+--------------+-----------------------------+
                                                         v
                                    Async Collector (asyncio + httpx + websockets)
                                                         |
                                                         v
                                  Partitioned Parquet (data/raw/{orderbooks,funding}/)
                                                         |
                                                         v
                                       DuckDB Raw Tables (data/warehouse.duckdb)
                                                         |
                                                         v
                      dbt-duckdb Pipeline (staging -> int_walk_the_book -> marts + 67 tests)
                                                         |
                                                         v
                     Python Analytics (SQL parity check + 5,000-resample bootstrap 95% CI)
                                                         |
                                                         v
                         docs/charts/*.png + docs/analysis_summary.json + CSV
```

---

## Venue Specifications

| Venue | Architecture | Native Symbols | Orderbook Feed | Funding Interval | Taker Fee (bps) |
| :--- | :--- | :--- | :--- | :---: | :---: |
| **Hyperliquid** | AppChain CLOB | `BTC`, `ETH`, `SOL` | `POST /info` (`l2Book`, top 20 levels/side) | 1h | 4.5 |
| **dYdX v4** | Cosmos AppChain CLOB | `BTC-USD`, `ETH-USD`, `SOL-USD` | `GET /v4/orderbooks/perpetualMarket/{ticker}` | 1h | 5.0 |
| **Orderly Network** | Shared EVM CLOB | `PERP_BTC_USDC`, `PERP_ETH_USDC`, `PERP_SOL_USDC` | Public WebSocket `wss://ws-evm.orderly.org/ws/stream/...` (`{symbol}@orderbook`) | 8h | 6.0 |
| **Binance Futures** | CEX CLOB | `BTCUSDT`, `ETHUSDT`, `SOLUSDT` | `GET /fapi/v1/depth?limit=100` | 8h | 5.0 |

> **Data Provenance Note (`binance`):** The Binance collector targets `https://fapi.binance.com` by default and records a `data_source` column on every row. On networks where `fapi.binance.com` is geo-restricted or TLS-blocked (as observed on the local host during the live run below), passing `--binance-fallback-testnet` routes Binance Futures requests to `https://testnet.binancefuture.com` and tags those rows `data_source = 'testnet_fallback'`. Hyperliquid, dYdX v4, and Orderly were all collected from **mainnet**.

---

## Methodology

### 1. Walk-the-Book Execution Cost
For each snapshot $(s, \text{venue}, \text{symbol})$ with mid-price $m = \frac{p_{\text{bid},0} + p_{\text{ask},0}}{2}$ and target notional $Q \in \{\$1\text{k}, \$10\text{k}, \$50\text{k}, \$100\text{k}\}$:
- **Buy walks** consume resting ask levels $p_1 \le p_2 \le \dots$; **sell walks** consume resting bid levels $p_1 \ge p_2 \ge \dots$
- At level $k$ with price $p_k$, size $q_k$, and cumulative prior USD notional $C_{k-1}$:
  $$\text{fill\_usd}_k = \max\left(0, \min\left(p_k q_k,\; Q - C_{k-1}\right)\right), \qquad \text{vwap} = \frac{\sum_k \text{fill\_usd}_k}{\sum_k (\text{fill\_usd}_k / p_k)}$$
- **Mid-referenced slippage (bps)** and **all-in one-way cost (bps)**:
  $$\text{slippage\_bps} = \begin{cases} \frac{\text{vwap} - m}{m} \times 10^4 & \text{(buy)} \\ \frac{m - \text{vwap}}{m} \times 10^4 & \text{(sell)} \end{cases}, \qquad \text{total\_cost\_bps} = \text{slippage\_bps} + \text{taker\_fee\_bps}$$

### 2. Interval-Normalized Funding Rate
To compare 1-hour funding venues (Hyperliquid, dYdX v4) against 8-hour funding venues (Orderly, Binance), raw funding rates $r$ with interval $h$ hours are standardized to **8-hour bps** and **annualized APR (%)**:
$$\text{APR (\%)} = r \times \frac{8760}{h} \times 100$$

### 3. Non-Parametric Bootstrap Confidence Intervals
For each `(venue, symbol, size_tier_usd)` bucket (combining buy and sell walks across snapshots), `scipy.stats.bootstrap` computes **95% percentile bootstrap CIs** over **5,000 resamples** (`seed=42`).

---

## dbt Data Lineage & Quality Gates

| Layer | Model / Test | Materialization | Purpose |
| :--- | :--- | :---: | :--- |
| **Raw** | `raw_orderbook_levels`, `raw_funding_rates` | DuckDB Table | Loaded idempotently from Hive-partitioned Parquet |
| **Staging** | `stg_orderbook_levels` | View | Positive level filter, bid/ask ranking, cumulative USD depth |
| **Staging** | `stg_bbo_snapshots` | View | BBO, spread (bps), ±5/10/25/50 bps depth, top-5 imbalance |
| **Staging** | `stg_funding_rates` | View | Standardized 1h/8h/APR funding rates & mark/index basis |
| **Intermediate** | `int_walk_the_book` | View | SQL walk-the-book across 4 tiers × 2 sides + taker fees |
| **Mart** | `mart_execution_cost_by_tier` | Table | Mean, median, p95 slippage & all-in cost by tier & side |
| **Mart** | `mart_funding_comparison` | Table | Mean/std APR, 8h funding (bps), basis, OI, 24h volume |
| **Tests** | `assert_no_crossed_books`, `assert_non_negative_execution_cost`, `assert_monotonic_slippage_by_tier` + 64 schema tests | dbt Test | Invariant checks across all 67 dbt data tests |

---

## Empirical Findings (Live Snapshot Run, `n=15` Rounds, 2026-12-17 UTC)

- **Python vs. DuckDB SQL Parity:** `1,440 / 1,440` walk-the-book rows matched with `max_abs_diff = 3.19e-12 bps`.
- **Full-Fill Rate:** `100.0%` across every venue, symbol, and tier (`$1k` through `$100k`).

### All-in One-Way Execution Cost by Tier (Mean bps, [95% Bootstrap CI])

| Symbol | Venue | `$1k` Cost (bps) | `$10k` Cost (bps) | `$50k` Cost (bps) | `$100k` Cost (bps) | Avg Spread (bps) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| **BTC** | **Hyperliquid** | **4.677** [4.609, 4.766] | **4.693** [4.620, 4.790] | **4.720** [4.627, 4.838] | **4.749** [4.646, 4.883] | 0.263 |
| **BTC** | **Binance Futures*** | 5.911 [5.677, 6.163] | 5.929 [5.689, 6.181] | 5.936 [5.696, 6.191] | 5.939 [5.698, 6.196] | 1.530 |
| **BTC** | **Orderly** | 6.119 [6.044, 6.219] | 6.158 [6.064, 6.280] | 6.184 [6.071, 6.334] | 6.288 [6.167, 6.450] | **0.150** |
| **BTC** | **dYdX v4** | 6.691 [6.225, 7.216] | 6.817 [6.361, 7.326] | 9.248 [8.805, 9.700] | 11.608 [11.001, 12.222] | 2.350 |
| **ETH** | **Hyperliquid** | **4.866** [4.850, 4.898] | **4.886** [4.850, 4.959] | **4.943** [4.861, 5.057] | **5.026** [4.899, 5.179] | 0.699 |
| **ETH** | **Binance Futures*** | 5.954 [5.460, 6.602] | 6.057 [5.535, 6.713] | 6.231 [5.613, 6.954] | 6.259 [5.627, 7.000] | 0.485 |
| **ETH** | **Orderly** | 6.108 [6.035, 6.209] | 6.293 [6.149, 6.459] | 6.353 [6.167, 6.574] | 6.448 [6.225, 6.711] | **0.177** |
| **ETH** | **dYdX v4** | 7.355 [6.959, 7.821] | 7.355 [6.959, 7.821] | 9.845 [9.374, 10.462] | 12.089 [11.069, 13.167] | 4.710 |
| **SOL** | **Hyperliquid** | **4.621** [4.591, 4.656] | **4.947** [4.743, 5.207] | **5.443** [5.137, 5.809] | **5.943** [5.581, 6.350] | **0.211** |
| **SOL** | **Binance Futures*** | 5.880 [5.880, 5.880] | 6.225 [6.088, 6.373] | 6.794 [6.438, 7.152] | 6.865 [6.481, 7.249] | 1.760 |
| **SOL** | **Orderly** | 6.668 [6.548, 6.775] | 6.916 [6.734, 7.113] | 7.074 [6.838, 7.314] | 7.402 [7.115, 7.686] | 1.115 |
| **SOL** | **dYdX v4** | 7.287 [7.141, 7.434] | 7.406 [7.214, 7.602] | 9.900 [9.627, 10.207] | 12.234 [11.813, 12.672] | 4.575 |

*\*Binance Futures collected via `testnet_fallback` due to local network restriction on `fapi.binance.com`; Hyperliquid, dYdX v4, and Orderly reflect live mainnet books.*

### Key Takeaways
- **Fee vs. Book Depth Dominance:** At `$1k–$10k` on BTC and ETH, taker fees account for **80%–98%** of all-in execution cost on Hyperliquid (`4.5 bps` fee + `0.18–0.39 bps` slippage) and Orderly (`6.0 bps` fee + `0.11–0.29 bps` slippage).
- **Tightest Touch vs. Lowest All-in Cost:** Orderly exhibited the tightest quoted BTC (`0.150 bps`) and ETH (`0.177 bps`) spreads, yet Hyperliquid delivered the lowest all-in execution cost across all 12 `(symbol, tier)` cells due to its lower `4.5 bps` base taker fee and deep near-touch liquidity (`$9.67M` BTC / `$14.04M` ETH within ±10 bps).
- **Depth Degradation at `$50k–$100k`:** dYdX v4 slippage rose steeply from `1.69 bps` (`$1k`) to `6.61 bps` (`$100k`) on BTC and `2.29 bps` to `7.23 bps` on SOL because top-10-bps depth (`$901k` BTC, `$190k` SOL) was exhausted earlier than on Hyperliquid (`$9.67M` BTC, `$505k` SOL) or Orderly (`$3.39M` BTC, `$1.56M` SOL).
- **Funding Divergence:** Standardized funding APR clustered near **10.95%** on Hyperliquid (BTC/ETH/SOL) and Orderly (BTC/ETH), while dYdX v4 showed elevated ETH funding (**33.04% APR**) and lower SOL funding (**4.46% APR**).

---

## Visual Benchmark Gallery

### 1. All-in One-Way Execution Cost by Notional Tier
![All-in Execution Cost by Tier](docs/charts/execution_cost_by_tier.png)

### 2. Walk-the-Book Slippage Curves (Excluding Taker Fees)
![Walk-the-Book Slippage Curves](docs/charts/slippage_curves.png)

### 3. Normalized Annualized Funding Rates (1h & 8h Standardized)
![Annualized Funding Rate Comparison](docs/charts/funding_rate_comparison.png)

### 4. Orderbook Liquidity Depth Profile (±5 to ±50 bps)
![Liquidity Depth Profile](docs/charts/liquidity_depth_profile.png)

---

## Quickstart

### Prerequisites
- Python `>=3.11,<3.14` (tested on `3.12`)
- [`uv`](https://docs.astral.sh/uv/)

### Setup & Full Live Pipeline
```bash
# 1. Install dependencies into .venv
make setup

# 2. Collect 15 live snapshot rounds (add --binance-fallback-testnet if fapi.binance.com is geo-blocked)
make collect SNAPSHOTS=15 INTERVAL=2.0

# 3. Build dbt models and run all 67 dbt schema + singular tests
make dbt-build

# 4. Run Python/SQL parity check, bootstrap 95% CIs, and regenerate docs/charts/
make analyze

# 5. Launch the interactive local dashboard at http://127.0.0.1:8501
make ui
```

### Live Public Web Tool (Vercel)
Try it live without cloning anything: **[perp-microstructure-bench.vercel.app](https://perp-microstructure-bench.vercel.app)**

Deployed as a zero-dependency live public web tool on Vercel (`vercel.json`, `api/live.mjs`, `public/`):
- **Live Orderbooks Mode (`/api/live`):** Concurrently polls public L2 orderbooks and funding metadata from Hyperliquid, dYdX v4, Orderly (WebSocket + REST), and Binance Futures (mainnet with automatic `testnet_fallback`), caching responses at the edge (`s-maxage=15, stale-while-revalidate=30`).
- **Custom Order Size:** Enter any notional USD size (`$100`–`$5M`) in Live mode for instant client-side walk-the-book slippage, USD savings, 4-leg funding arbitrage break-even, and swept orderbook ladder highlighting.
- **15-Round dbt Benchmark Mode (`/data/benchmark.json`):** Switch anytime to the precomputed `dbt-duckdb` benchmark with 5,000-resample 95% bootstrap CIs and SQL parity badge.
- **Shareable Links:** Asset, order size, trade side, and mode sync directly to URL query parameters (`?asset=BTC&size=50000&side=avg&mode=live`).

### Interactive Local Dashboard (`make ui`)
Launch the built-in zero-dependency web dashboard (`http://127.0.0.1:8501`) to explore results interactively:
- **Smart Order Routing Breakdown:** Compare slippage vs. taker fee in both `bps` and `$ USD` across `$1k / $10k / $50k / $100k` and Buy/Sell/Avg modes.
- **Funding Arbitrage Break-Even Calculator:** Select any Short vs. Long venue pair to see net APR, daily carry, exact 4-leg round-trip execution cost, and break-even holding days.
- **Slippage Curves & Live Orderbook Ladder:** Inspect top-10 bid/ask levels per venue with highlighted levels swept by your selected order size.

To collect strictly against Binance Futures mainnet (`https://fapi.binance.com`) on an unrestricted host:
```bash
uv run perp-bench collect --snapshots 15 --interval 2.0
```

### Offline / Deterministic CI Mode
```bash
make seed SNAPSHOTS=10
make dbt-build
make analyze
make test
make lint
```

---

## Repository Structure

```
perp-microstructure-bench/
├── .github/workflows/ci.yml           # Lint, pytest, synthetic seed, dbt build, analytics CI
├── api/live.mjs                       # Zero-dependency Vercel serverless live orderbook & funding API
├── package.json                       # Node engine & `npm run test:web` script
├── vercel.json                        # Vercel static + serverless function configuration
├── public/                            # Static web output (index.html, og-preview.png, data/benchmark.json)
├── Makefile                           # Standardized pipeline & dev commands
├── pyproject.toml                     # Package metadata, dependencies, ruff & pytest config
├── data/.gitkeep                      # Local Parquet & DuckDB warehouse directory (gitignored outputs)
├── dbt_project/
│   ├── dbt_project.yml
│   ├── profiles.yml
│   ├── models/
│   │   ├── staging/                   # stg_orderbook_levels, stg_bbo_snapshots, stg_funding_rates
│   │   ├── intermediate/              # int_walk_the_book ($1k/$10k/$50k/$100k x buy/sell)
│   │   └── marts/                     # mart_execution_cost_by_tier, mart_funding_comparison
│   └── tests/                         # Singular invariant tests (no crossed books, non-neg cost, monotonic slippage)
├── docs/
│   ├── analysis_summary.json          # Full structured benchmark output + SQL parity metadata
│   ├── execution_cost_summary.csv     # Summary table with 95% bootstrap CIs
│   └── charts/                        # 4 publication-ready 300 DPI PNG charts
├── scripts/
│   └── run_analysis.py                # Parity verification, bootstrap inference & chart generator
├── src/perp_bench/
│   ├── config.py                      # Venue endpoints, symbol mappings, taker fees, tiers
│   ├── models.py                      # OrderbookSnapshot & FundingSnapshot dataclasses
│   ├── storage.py                     # Partitioned Parquet + idempotent DuckDB loader
│   ├── cli.py                         # perp-bench CLI (`collect` and `seed`)
│   ├── collectors/                    # Async Hyperliquid, dYdX v4, Orderly WS, and Binance collectors
│   └── analytics/                     # Walk-the-book engine, SciPy bootstrap CIs, Matplotlib charts
└── tests/                             # pytest suite (collectors, storage, slippage, bootstrap)
```
