import assert from "node:assert/strict";
import test from "node:test";

import {
  buildLivePayload,
  computeDepthBands,
  computeWalkTheBook,
  normalizeBookLevels,
  normalizeFundingMetrics,
} from "../api/live.mjs";

test("normalizeBookLevels filters invalid rows and sorts correctly", () => {
  const raw = [
    ["100.5", "2"],
    ["0", "5"],
    ["99.0", "-1"],
    ["101.0", "1.5"],
    ["99.5", "3"],
  ];
  assert.deepEqual(normalizeBookLevels(raw, true), [
    [101.0, 1.5],
    [100.5, 2],
    [99.5, 3],
  ]);
  assert.deepEqual(normalizeBookLevels(raw, false), [
    [99.5, 3],
    [100.5, 2],
    [101.0, 1.5],
  ]);
});

test("computeWalkTheBook buy single-level and multi-level sweep", () => {
  const asks = [
    [100.0, 10.0], // $1,000
    [100.5, 10.0], // $1,005
    [102.0, 5.0], // $510
  ];
  const mid = 99.75;
  const bestAsk = 100.0;

  const r1 = computeWalkTheBook(asks, 500, "buy", mid, bestAsk);
  assert.equal(r1.is_full_fill, true);
  assert.equal(r1.levels_consumed, 1);
  assert.equal(r1.vwap, 100.0);
  assert.ok(Math.abs(r1.slippage_bps - ((100.0 - 99.75) / 99.75) * 10000) < 1e-9);
  assert.ok(Math.abs(r1.price_impact_bps) < 1e-9);

  // Sweep full level 1 ($1,000 = 10 units) + $502.50 of level 2 (5 units @ 100.5)
  const r2 = computeWalkTheBook(asks, 1502.5, "buy", mid, bestAsk);
  const expectedVwap = 1502.5 / 15.0;
  assert.equal(r2.is_full_fill, true);
  assert.equal(r2.levels_consumed, 2);
  assert.ok(Math.abs(r2.vwap - expectedVwap) < 1e-9);
  assert.ok(Math.abs(r2.slippage_bps - ((expectedVwap - mid) / mid) * 10000) < 1e-9);
});

test("computeWalkTheBook sell and partial fill detection", () => {
  const bids = [
    [99.5, 5.0], // $497.5
    [99.0, 5.0], // $495.0
  ];
  const mid = 99.75;
  const bestBid = 99.5;

  const r = computeWalkTheBook(bids, 2000, "sell", mid, bestBid);
  assert.equal(r.is_full_fill, false);
  assert.equal(r.levels_consumed, 2);
  assert.ok(Math.abs(r.filled_notional_usd - 992.5) < 1e-9);
  const expectedVwap = 992.5 / 10.0;
  assert.ok(Math.abs(r.slippage_bps - ((mid - expectedVwap) / mid) * 10000) < 1e-9);
});

test("normalizeFundingMetrics converts 1h and 8h intervals consistently", () => {
  // 0.0001 per 8h == 1 bps per 8h == 0.0001 * 1095 * 100 = 10.95% APR
  const f8 = normalizeFundingMetrics(0.0001, 8, 50010, 50000);
  assert.ok(Math.abs(f8.avg_funding_rate_8h_bps - 1.0) < 1e-9);
  assert.ok(Math.abs(f8.avg_annualized_funding_apr_pct - 10.95) < 1e-9);
  assert.ok(Math.abs(f8.avg_basis_bps - 2.0) < 1e-9);

  // Equivalent 1h rate = 0.0001 / 8
  const f1 = normalizeFundingMetrics(0.0001 / 8, 1, 50000, 50000);
  assert.ok(Math.abs(f1.avg_funding_rate_8h_bps - 1.0) < 1e-9);
  assert.ok(Math.abs(f1.avg_annualized_funding_apr_pct - 10.95) < 1e-9);
  assert.equal(f1.avg_basis_bps, 0);
});

test("computeDepthBands sums bid and ask depth inside bands", () => {
  const mid = 100.0;
  const bids = [
    [99.98, 10], // -2 bps, $999.8
    [99.92, 10], // -8 bps, $999.2
    [99.4, 10], // -60 bps (outside 50 bps)
  ];
  const asks = [
    [100.02, 10], // +2 bps, $1000.2
    [100.12, 10], // +12 bps, $1001.2
  ];
  const d = computeDepthBands(bids, asks, mid);
  assert.ok(Math.abs(d[5] - (999.8 + 1000.2)) < 1e-6);
  assert.ok(Math.abs(d[10] - (999.8 + 999.2 + 1000.2)) < 1e-6);
  assert.ok(Math.abs(d[25] - (999.8 + 999.2 + 1000.2 + 1001.2)) < 1e-6);
  assert.equal(d[25], d[50]);
});

test("buildLivePayload produces schema compatible with index.html", () => {
  const sampleVenue = {
    venue: "hyperliquid",
    data_source: "mainnet",
    latency_ms: 142,
    books: [
      {
        symbol: "BTC",
        bids: [
          [99999, 2],
          [99990, 2],
        ],
        asks: [
          [100001, 2],
          [100010, 2],
        ],
        data_source: "mainnet",
      },
    ],
    funding: {
      BTC: {
        funding_rate: 0.0000125,
        mark_price: 100005,
        index_price: 100000,
        open_interest_usd: 1_000_000_000,
        volume_24h_usd: 3_000_000_000,
        data_source: "mainnet",
      },
    },
  };

  const payload = buildLivePayload([sampleVenue], { dydx: "timeout" }, "2026-12-26T14:50:00.000Z");
  assert.equal(payload.meta.mode, "live");
  assert.equal(payload.meta.n_snapshots, 1);
  assert.equal(payload.meta.data_sources.hyperliquid, "mainnet");
  assert.equal(payload.meta.latencies_ms.hyperliquid, 142);
  assert.equal(payload.meta.venue_errors.dydx, "timeout");
  assert.equal(payload.execution_by_side.length, 8); // 4 tiers x 2 sides
  assert.equal(payload.execution_with_ci.length, 4);
  assert.equal(payload.funding_comparison.length, 1);
  assert.equal(payload.depth_profile.length, 4);
  assert.equal(payload.orderbook_ladder.length, 4); // 2 bids + 2 asks
  assert.equal(payload.orderbook_books.BTC.hyperliquid.taker_fee_bps, 4.5);

  const row1kBuy = payload.execution_by_side.find(
    (r) => r.size_tier_usd === 1000 && r.side === "buy",
  );
  assert.ok(
    Math.abs(row1kBuy.avg_total_execution_cost_bps - (row1kBuy.avg_slippage_bps + 4.5)) < 1e-12,
  );
});
