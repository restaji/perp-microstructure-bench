/**
 * Zero-dependency Vercel Serverless Function for live cross-venue perpetual
 * futures microstructure snapshots (Hyperliquid, dYdX v4, Orderly, Binance).
 */

export const SYMBOLS = ["BTC", "ETH", "SOL"];
export const NOTIONAL_TIERS_USD = [1000, 10000, 50000, 100000];
export const DEPTH_BANDS_BPS = [5, 10, 25, 50];
const MAX_BOOK_LEVELS = 60;
const LADDER_LEVELS = 10;

export const VENUE_SPECS = {
  hyperliquid: {
    name: "hyperliquid",
    label: "Hyperliquid",
    color: "#009E73",
    venue_type: "AppChain CLOB",
    funding_interval_hours: 1,
    taker_fee_bps: 4.5,
    symbols: { BTC: "BTC", ETH: "ETH", SOL: "SOL" },
    rest_base_url: "https://api.hyperliquid.xyz",
  },
  dydx: {
    name: "dydx",
    label: "dYdX v4",
    color: "#56B4E9",
    venue_type: "Cosmos AppChain CLOB",
    funding_interval_hours: 1,
    taker_fee_bps: 5.0,
    symbols: { BTC: "BTC-USD", ETH: "ETH-USD", SOL: "SOL-USD" },
    rest_base_url: "https://indexer.dydx.trade",
  },
  orderly: {
    name: "orderly",
    label: "Orderly",
    color: "#E69F00",
    venue_type: "Shared EVM CLOB",
    funding_interval_hours: 8,
    taker_fee_bps: 6.0,
    symbols: {
      BTC: "PERP_BTC_USDC",
      ETH: "PERP_ETH_USDC",
      SOL: "PERP_SOL_USDC",
    },
    rest_base_url: "https://api-evm.orderly.org",
    ws_url: "wss://ws-evm.orderly.org/ws/stream/OqdphuyCtYWxwzhxyLLjOWNdFP7sQt8RPWzmb5xY",
  },
  binance: {
    name: "binance",
    label: "Binance Futures",
    color: "#0072B2",
    venue_type: "CEX CLOB",
    funding_interval_hours: 8,
    taker_fee_bps: 5.0,
    symbols: { BTC: "BTCUSDT", ETH: "ETHUSDT", SOL: "SOLUSDT" },
    rest_base_url: "https://fapi.binance.com",
    fallback_rest_base_url: "https://testnet.binancefuture.com",
  },
};

function safeFloat(val) {
  if (val === null || val === undefined || val === "") return null;
  const num = Number(val);
  return Number.isFinite(num) ? num : null;
}

export function normalizeBookLevels(rawLevels, descending) {
  const cleaned = [];
  for (const lvl of rawLevels || []) {
    const px = Number(lvl[0]);
    const sz = Number(lvl[1]);
    if (Number.isFinite(px) && Number.isFinite(sz) && px > 0 && sz > 0) {
      cleaned.push([px, sz]);
    }
  }
  cleaned.sort((a, b) => (descending ? b[0] - a[0] : a[0] - b[0]));
  return cleaned;
}

export function computeWalkTheBook(levels, notionalUsd, side, midPrice, bestTouch) {
  if (notionalUsd <= 0) {
    throw new Error("notionalUsd must be positive");
  }
  if (midPrice <= 0 || bestTouch <= 0) {
    throw new Error("midPrice and bestTouch must be positive");
  }

  let remaining = Number(notionalUsd);
  let filledNotional = 0;
  let filledBase = 0;
  let levelsConsumed = 0;

  for (const [price, size] of levels) {
    if (price <= 0 || size <= 0 || remaining <= 1e-12) continue;
    const lvlNotional = price * size;
    const takeNotional = Math.min(lvlNotional, remaining);
    filledNotional += takeNotional;
    filledBase += takeNotional / price;
    remaining -= takeNotional;
    levelsConsumed += 1;
    if (remaining <= 1e-12) break;
  }

  if (filledBase <= 0) {
    return {
      filled_notional_usd: 0,
      filled_base_qty: 0,
      vwap: null,
      is_full_fill: false,
      levels_consumed: 0,
      slippage_bps: null,
      price_impact_bps: null,
    };
  }

  const vwap = filledNotional / filledBase;
  let slippageBps;
  let priceImpactBps;
  if (side === "buy") {
    slippageBps = ((vwap - midPrice) / midPrice) * 10000;
    priceImpactBps = ((vwap - bestTouch) / bestTouch) * 10000;
  } else if (side === "sell") {
    slippageBps = ((midPrice - vwap) / midPrice) * 10000;
    priceImpactBps = ((bestTouch - vwap) / bestTouch) * 10000;
  } else {
    throw new Error(`Unsupported side: ${side}`);
  }

  return {
    filled_notional_usd: filledNotional,
    filled_base_qty: filledBase,
    vwap,
    is_full_fill: filledNotional >= notionalUsd - 1e-6,
    levels_consumed: levelsConsumed,
    slippage_bps: slippageBps,
    price_impact_bps: priceImpactBps,
  };
}

export function normalizeFundingMetrics(fundingRate, intervalHours, markPrice, indexPrice) {
  const rate = Number(fundingRate);
  const h = Number(intervalHours);
  const rate8hBps = rate * (8 / h) * 10000;
  const aprPct = rate * (8760 / h) * 100;
  let basisBps = null;
  if (markPrice !== null && indexPrice !== null && indexPrice > 0) {
    basisBps = ((markPrice - indexPrice) / indexPrice) * 10000;
  }
  return {
    avg_funding_rate_8h_bps: rate8hBps,
    avg_annualized_funding_apr_pct: aprPct,
    avg_basis_bps: basisBps,
  };
}

export function computeDepthBands(bids, asks, midPrice) {
  const out = {};
  for (const band of DEPTH_BANDS_BPS) {
    const low = midPrice * (1 - band / 10000);
    const high = midPrice * (1 + band / 10000);
    let bidUsd = 0;
    let askUsd = 0;
    for (const [px, sz] of bids) {
      if (px >= low) bidUsd += px * sz;
    }
    for (const [px, sz] of asks) {
      if (px <= high) askUsd += px * sz;
    }
    out[band] = bidUsd + askUsd;
  }
  return out;
}

async function fetchJson(url, options = {}, timeoutMs = 4500) {
  const res = await fetch(url, {
    ...options,
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!res.ok) {
    const err = new Error(`HTTP ${res.status} from ${url}`);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

async function fetchHyperliquid() {
  const spec = VENUE_SPECS.hyperliquid;
  const t0 = performance.now();
  const url = `${spec.rest_base_url}/info`;
  const headers = { "Content-Type": "application/json" };

  const bookPromises = SYMBOLS.map((sym) =>
    fetchJson(
      url,
      { method: "POST", headers, body: JSON.stringify({ type: "l2Book", coin: spec.symbols[sym] }) },
      4500,
    ).then((payload) => {
      const lvls = payload?.levels || [[], []];
      const bids = normalizeBookLevels(lvls[0].map((l) => [l.px, l.sz]), true);
      const asks = normalizeBookLevels(lvls[1].map((l) => [l.px, l.sz]), false);
      return { symbol: sym, bids, asks, data_source: "mainnet" };
    }),
  );

  const fundingPromise = fetchJson(
    url,
    { method: "POST", headers, body: JSON.stringify({ type: "metaAndAssetCtxs" }) },
    4500,
  ).then((payload) => {
    const meta = payload?.[0];
    const ctxs = payload?.[1] || [];
    const byCoin = {};
    (meta?.universe || []).forEach((u, idx) => {
      if (idx < ctxs.length) byCoin[u.name] = ctxs[idx];
    });
    const out = {};
    for (const sym of SYMBOLS) {
      const ctx = byCoin[spec.symbols[sym]];
      if (!ctx) continue;
      const rate = safeFloat(ctx.funding);
      if (rate === null) continue;
      const markPx = safeFloat(ctx.markPx);
      const indexPx = safeFloat(ctx.oraclePx);
      const oiBase = safeFloat(ctx.openInterest);
      out[sym] = {
        funding_rate: rate,
        mark_price: markPx,
        index_price: indexPx,
        open_interest_usd: oiBase !== null && markPx !== null ? oiBase * markPx : null,
        volume_24h_usd: safeFloat(ctx.dayNtlVlm),
        data_source: "mainnet",
      };
    }
    return out;
  });

  const [books, funding] = await Promise.all([Promise.all(bookPromises), fundingPromise]);
  const latencyMs = Math.round(performance.now() - t0);
  return {
    venue: spec.name,
    data_source: "mainnet",
    latency_ms: latencyMs,
    books,
    funding,
  };
}

async function fetchDydx() {
  const spec = VENUE_SPECS.dydx;
  const t0 = performance.now();

  const bookPromises = SYMBOLS.map((sym) => {
    const native = spec.symbols[sym];
    return fetchJson(`${spec.rest_base_url}/v4/orderbooks/perpetualMarket/${native}`, {}, 4500).then(
      (payload) => ({
        symbol: sym,
        bids: normalizeBookLevels((payload?.bids || []).map((l) => [l.price, l.size]), true),
        asks: normalizeBookLevels((payload?.asks || []).map((l) => [l.price, l.size]), false),
        data_source: "mainnet",
      }),
    );
  });

  const fundingPromises = SYMBOLS.map((sym) => {
    const native = spec.symbols[sym];
    return fetchJson(
      `${spec.rest_base_url}/v4/perpetualMarkets?ticker=${encodeURIComponent(native)}`,
      {},
      4500,
    ).then((payload) => {
      const m = payload?.markets?.[native];
      if (!m) return null;
      const rate = safeFloat(m.nextFundingRate);
      if (rate === null) return null;
      const oraclePx = safeFloat(m.oraclePrice);
      const oiBase = safeFloat(m.openInterest);
      return [
        sym,
        {
          funding_rate: rate,
          mark_price: oraclePx,
          index_price: oraclePx,
          open_interest_usd: oiBase !== null && oraclePx !== null ? oiBase * oraclePx : null,
          volume_24h_usd: safeFloat(m.volume24H),
          data_source: "mainnet",
        },
      ];
    });
  });

  const [books, fundingEntries] = await Promise.all([
    Promise.all(bookPromises),
    Promise.all(fundingPromises),
  ]);
  const funding = Object.fromEntries(fundingEntries.filter(Boolean));
  return {
    venue: spec.name,
    data_source: "mainnet",
    latency_ms: Math.round(performance.now() - t0),
    books,
    funding,
  };
}

function fetchOrderlyWsBooks(timeoutMs = 5500) {
  const spec = VENUE_SPECS.orderly;
  const nativeToSym = Object.fromEntries(
    Object.entries(spec.symbols).map(([sym, native]) => [native, sym]),
  );

  return new Promise((resolve, reject) => {
    const collected = {};
    let settled = false;
    let ws;

    const finish = (err) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (ws) {
        try {
          ws.close();
        } catch {
          // ignore close errors
        }
      }
      const list = Object.values(collected);
      if (list.length > 0) {
        resolve(list);
      } else {
        reject(err || new Error("Orderly WebSocket returned no orderbooks"));
      }
    };

    const timer = setTimeout(() => {
      finish(new Error(`Orderly WebSocket timed out after ${timeoutMs}ms`));
    }, timeoutMs);

    try {
      ws = new WebSocket(spec.ws_url);
    } catch (err) {
      finish(err);
      return;
    }

    ws.onopen = () => {
      const natives = Object.keys(nativeToSym);
      natives.forEach((native, idx) => {
        ws.send(
          JSON.stringify({
            id: `sub_${idx}`,
            event: "subscribe",
            topic: `${native}@orderbook`,
          }),
        );
      });
    };

    ws.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(typeof ev.data === "string" ? ev.data : String(ev.data));
      } catch {
        return;
      }
      if (msg?.event === "ping") {
        try {
          ws.send(JSON.stringify({ event: "pong", ts: msg.ts }));
        } catch {
          // ignore
        }
        return;
      }
      const topic = msg?.topic || "";
      if (!topic.endsWith("@orderbook")) return;
      const data = msg?.data || {};
      const native = data.symbol || topic.split("@")[0];
      const sym = nativeToSym[native];
      if (!sym || collected[sym]) return;

      collected[sym] = {
        symbol: sym,
        bids: normalizeBookLevels(data.bids || [], true),
        asks: normalizeBookLevels(data.asks || [], false),
        data_source: "mainnet",
      };
      if (Object.keys(collected).length >= SYMBOLS.length) {
        finish(null);
      }
    };

    ws.onerror = () => {
      finish(new Error("Orderly WebSocket connection error"));
    };

    ws.onclose = () => {
      finish(new Error("Orderly WebSocket closed before orderbooks arrived"));
    };
  });
}

async function fetchOrderly() {
  const spec = VENUE_SPECS.orderly;
  const t0 = performance.now();

  const fundingPromise = Promise.all(
    SYMBOLS.map((sym) => {
      const native = spec.symbols[sym];
      return fetchJson(`${spec.rest_base_url}/v1/public/futures/${native}`, {}, 4500)
        .then((payload) => {
          const data = payload?.data || {};
          const rate = safeFloat(data.est_funding_rate) ?? safeFloat(data.last_funding_rate);
          if (rate === null) return null;
          const markPx = safeFloat(data.mark_price);
          const oiBase = safeFloat(data.open_interest);
          return [
            sym,
            {
              funding_rate: rate,
              mark_price: markPx,
              index_price: safeFloat(data.index_price),
              open_interest_usd: oiBase !== null && markPx !== null ? oiBase * markPx : null,
              volume_24h_usd: safeFloat(data["24h_amount"]),
              data_source: "mainnet",
            },
          ];
        })
        .catch(() => null);
    }),
  );

  const [books, fundingEntries] = await Promise.all([fetchOrderlyWsBooks(5500), fundingPromise]);
  const funding = Object.fromEntries(fundingEntries.filter(Boolean));
  return {
    venue: spec.name,
    data_source: "mainnet",
    latency_ms: Math.round(performance.now() - t0),
    books,
    funding,
  };
}

async function fetchBinanceWithFallback(path) {
  const spec = VENUE_SPECS.binance;
  try {
    const data = await fetchJson(`${spec.rest_base_url}${path}`, {}, 3000);
    return { data, data_source: "mainnet", base_url: spec.rest_base_url };
  } catch (err) {
    const isBlocked = err?.status === 403 || err?.status === 451;
    const isNetworkOrTimeout = !err?.status;
    if (isBlocked || isNetworkOrTimeout) {
      const data = await fetchJson(`${spec.fallback_rest_base_url}${path}`, {}, 4000);
      return { data, data_source: "testnet_fallback", base_url: spec.fallback_rest_base_url };
    }
    throw err;
  }
}

async function fetchBinance() {
  const spec = VENUE_SPECS.binance;
  const t0 = performance.now();

  const bookPromises = SYMBOLS.map((sym) => {
    const native = spec.symbols[sym];
    return fetchBinanceWithFallback(`/fapi/v1/depth?symbol=${native}&limit=100`).then(
      ({ data, data_source }) => ({
        symbol: sym,
        bids: normalizeBookLevels(data?.bids || [], true),
        asks: normalizeBookLevels(data?.asks || [], false),
        data_source,
      }),
    );
  });

  const fundingPromises = SYMBOLS.map((sym) => {
    const native = spec.symbols[sym];
    return fetchBinanceWithFallback(`/fapi/v1/premiumIndex?symbol=${native}`).then(
      async ({ data, data_source, base_url }) => {
        const rate = safeFloat(data?.lastFundingRate);
        if (rate === null) return null;
        const markPx = safeFloat(data?.markPrice);
        const indexPx = safeFloat(data?.indexPrice);
        let oiUsd = null;
        let vol24hUsd = null;
        try {
          const [oiPayload, t24Payload] = await Promise.all([
            fetchJson(`${base_url}/fapi/v1/openInterest?symbol=${native}`, {}, 2500).catch(() => null),
            fetchJson(`${base_url}/fapi/v1/ticker/24hr?symbol=${native}`, {}, 2500).catch(() => null),
          ]);
          const oiBase = safeFloat(oiPayload?.openInterest);
          if (oiBase !== null && markPx !== null) oiUsd = oiBase * markPx;
          vol24hUsd = safeFloat(t24Payload?.quoteVolume);
        } catch {
          // non-fatal supplemental fields
        }
        return [
          sym,
          {
            funding_rate: rate,
            mark_price: markPx,
            index_price: indexPx,
            open_interest_usd: oiUsd,
            volume_24h_usd: vol24hUsd,
            data_source,
          },
        ];
      },
    );
  });

  const [books, fundingEntries] = await Promise.all([
    Promise.all(bookPromises),
    Promise.all(fundingPromises),
  ]);
  const funding = Object.fromEntries(fundingEntries.filter(Boolean));
  const dataSource = books[0]?.data_source || "mainnet";
  return {
    venue: spec.name,
    data_source: dataSource,
    latency_ms: Math.round(performance.now() - t0),
    books,
    funding,
  };
}

export function buildLivePayload(venueResults, venueErrors = {}, generatedAtUtc = new Date().toISOString()) {
  const executionBySide = [];
  const executionWithCi = [];
  const fundingComparison = [];
  const depthProfile = [];
  const orderbookLadder = [];
  const orderbookBooks = {};
  const dataSources = {};
  const latenciesMs = {};

  for (const res of venueResults) {
    const spec = VENUE_SPECS[res.venue];
    if (!spec) continue;
    dataSources[res.venue] = res.data_source;
    latenciesMs[res.venue] = res.latency_ms;

    for (const book of res.books || []) {
      const { symbol, bids, asks, data_source: bookSrc } = book;
      if (!bids.length || !asks.length) continue;
      const bestBid = bids[0][0];
      const bestAsk = asks[0][0];
      if (bestAsk <= bestBid) continue;

      const midPrice = (bestBid + bestAsk) / 2;
      const spreadBps = ((bestAsk - bestBid) / midPrice) * 10000;
      const depths = computeDepthBands(bids, asks, midPrice);

      for (const band of DEPTH_BANDS_BPS) {
        depthProfile.push({
          venue: res.venue,
          symbol,
          band_bps: band,
          depth_mean_usd: depths[band],
        });
      }

      if (!orderbookBooks[symbol]) orderbookBooks[symbol] = {};
      orderbookBooks[symbol][res.venue] = {
        bids: bids.slice(0, MAX_BOOK_LEVELS),
        asks: asks.slice(0, MAX_BOOK_LEVELS),
        taker_fee_bps: spec.taker_fee_bps,
        data_source: bookSrc || res.data_source,
      };

      let cumBid = 0;
      bids.slice(0, LADDER_LEVELS).forEach(([px, sz], idx) => {
        const notional = px * sz;
        cumBid += notional;
        orderbookLadder.push({
          venue: res.venue,
          symbol,
          side: "bid",
          book_level: idx + 1,
          price: px,
          size: sz,
          level_notional_usd: notional,
          cum_notional_usd: cumBid,
          collected_at_utc: generatedAtUtc,
          data_source: bookSrc || res.data_source,
        });
      });

      let cumAsk = 0;
      asks.slice(0, LADDER_LEVELS).forEach(([px, sz], idx) => {
        const notional = px * sz;
        cumAsk += notional;
        orderbookLadder.push({
          venue: res.venue,
          symbol,
          side: "ask",
          book_level: idx + 1,
          price: px,
          size: sz,
          level_notional_usd: notional,
          cum_notional_usd: cumAsk,
          collected_at_utc: generatedAtUtc,
          data_source: bookSrc || res.data_source,
        });
      });

      for (const tier of NOTIONAL_TIERS_USD) {
        const buy = computeWalkTheBook(asks, tier, "buy", midPrice, bestAsk);
        const sell = computeWalkTheBook(bids, tier, "sell", midPrice, bestBid);
        const buyTotal = buy.slippage_bps !== null ? buy.slippage_bps + spec.taker_fee_bps : null;
        const sellTotal = sell.slippage_bps !== null ? sell.slippage_bps + spec.taker_fee_bps : null;

        for (const [side, walk, totalCost] of [
          ["buy", buy, buyTotal],
          ["sell", sell, sellTotal],
        ]) {
          executionBySide.push({
            venue: res.venue,
            symbol,
            size_tier_usd: tier,
            side,
            data_source: bookSrc || res.data_source,
            n_snapshots: 1,
            full_fill_rate: walk.is_full_fill ? 1 : 0,
            avg_mid_price: midPrice,
            avg_spread_bps: spreadBps,
            avg_slippage_bps: walk.slippage_bps,
            taker_fee_bps: spec.taker_fee_bps,
            avg_total_execution_cost_bps: totalCost,
            avg_levels_consumed: walk.levels_consumed,
            avg_depth_10bps_usd: depths[10],
            avg_depth_50bps_usd: depths[50],
          });
        }

        const validSlips = [buy.slippage_bps, sell.slippage_bps].filter((v) => v !== null);
        const validTotals = [buyTotal, sellTotal].filter((v) => v !== null);
        const meanSlip = validSlips.length
          ? validSlips.reduce((a, b) => a + b, 0) / validSlips.length
          : null;
        const meanTotal = validTotals.length
          ? validTotals.reduce((a, b) => a + b, 0) / validTotals.length
          : null;
        const fillRate = ((buy.is_full_fill ? 1 : 0) + (sell.is_full_fill ? 1 : 0)) / 2;

        executionWithCi.push({
          venue: res.venue,
          symbol,
          size_tier_usd: tier,
          n_walks: 2,
          n_snapshots: 1,
          full_fill_rate: fillRate,
          avg_spread_bps: spreadBps,
          taker_fee_bps: spec.taker_fee_bps,
          slippage_mean_bps: meanSlip,
          slippage_ci_low_bps: null,
          slippage_ci_high_bps: null,
          cost_mean_bps: meanTotal,
          cost_ci_low_bps: null,
          cost_ci_high_bps: null,
          data_source: bookSrc || res.data_source,
        });
      }
    }

    for (const [symbol, f] of Object.entries(res.funding || {})) {
      const norm = normalizeFundingMetrics(
        f.funding_rate,
        spec.funding_interval_hours,
        f.mark_price,
        f.index_price,
      );
      fundingComparison.push({
        venue: res.venue,
        symbol,
        data_source: f.data_source || res.data_source,
        n_snapshots: 1,
        funding_interval_hours: spec.funding_interval_hours,
        avg_funding_rate_8h_bps: norm.avg_funding_rate_8h_bps,
        avg_annualized_funding_apr_pct: norm.avg_annualized_funding_apr_pct,
        std_annualized_funding_apr_pct: 0,
        avg_basis_bps: norm.avg_basis_bps,
        avg_open_interest_usd: f.open_interest_usd,
        avg_volume_24h_usd: f.volume_24h_usd,
      });
    }
  }

  executionBySide.sort(
    (a, b) =>
      a.symbol.localeCompare(b.symbol) ||
      a.size_tier_usd - b.size_tier_usd ||
      a.side.localeCompare(b.side) ||
      (a.avg_total_execution_cost_bps ?? Infinity) - (b.avg_total_execution_cost_bps ?? Infinity),
  );
  fundingComparison.sort(
    (a, b) =>
      a.symbol.localeCompare(b.symbol) ||
      b.avg_annualized_funding_apr_pct - a.avg_annualized_funding_apr_pct,
  );

  const venuesMeta = {};
  for (const [name, spec] of Object.entries(VENUE_SPECS)) {
    venuesMeta[name] = {
      name,
      label: spec.label,
      color: spec.color,
      venue_type: spec.venue_type,
      taker_fee_bps: spec.taker_fee_bps,
      funding_interval_hours: spec.funding_interval_hours,
      data_source: dataSources[name] || "unavailable",
    };
  }

  return {
    meta: {
      mode: "live",
      generated_at_utc: generatedAtUtc,
      n_snapshots: 1,
      data_sources: dataSources,
      latencies_ms: latenciesMs,
      venue_errors: venueErrors,
      parity_check: null,
      venues: venuesMeta,
    },
    execution_by_side: executionBySide,
    execution_with_ci: executionWithCi,
    funding_comparison: fundingComparison,
    depth_profile: depthProfile,
    orderbook_ladder: orderbookLadder,
    orderbook_books: orderbookBooks,
  };
}

export default async function handler(req, res) {
  const fetchers = [
    ["hyperliquid", fetchHyperliquid],
    ["dydx", fetchDydx],
    ["orderly", fetchOrderly],
    ["binance", fetchBinance],
  ];

  const settled = await Promise.allSettled(fetchers.map(([, fn]) => fn()));
  const venueResults = [];
  const venueErrors = {};

  settled.forEach((outcome, idx) => {
    const [venue] = fetchers[idx];
    if (outcome.status === "fulfilled" && outcome.value.books?.length > 0) {
      venueResults.push(outcome.value);
    } else {
      venueErrors[venue] =
        outcome.status === "rejected"
          ? String(outcome.reason?.message || outcome.reason)
          : "No orderbooks returned";
    }
  });

  res.setHeader("Content-Type", "application/json; charset=utf-8");

  if (venueResults.length === 0) {
    res.setHeader("Cache-Control", "no-store");
    res.statusCode = 502;
    res.end(
      JSON.stringify({
        error: "All exchange venues failed to respond",
        venue_errors: venueErrors,
      }),
    );
    return;
  }

  const payload = buildLivePayload(venueResults, venueErrors);
  res.setHeader("Cache-Control", "public, s-maxage=15, stale-while-revalidate=30");
  res.statusCode = 200;
  res.end(JSON.stringify(payload));
}
