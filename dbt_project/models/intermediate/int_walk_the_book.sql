-- Intermediate model: exact walk-the-book VWAP fill simulation for $1k, $10k, $50k, $100k notional tiers.

WITH bbo AS (
    SELECT * FROM {{ ref('stg_bbo_snapshots') }}
),

levels AS (
    SELECT * FROM {{ ref('stg_orderbook_levels') }}
),

tiers AS (
    SELECT tier_usd
    FROM (VALUES (1000.0), (10000.0), (50000.0), (100000.0)) AS t(tier_usd)
),

trade_sides AS (
    SELECT trade_side, book_side
    FROM (VALUES ('buy', 'ask'), ('sell', 'bid')) AS s(trade_side, book_side)
),

venue_fees AS (
    SELECT venue, taker_fee_bps
    FROM (
        VALUES
            ('hyperliquid', 4.5),
            ('dydx', 5.0),
            ('orderly', 6.0),
            ('binance', 5.0)
    ) AS f(venue, taker_fee_bps)
),

grid AS (
    SELECT
        b.snapshot_id,
        b.collected_at_utc,
        b.venue,
        b.symbol,
        b.data_source,
        b.best_bid,
        b.best_ask,
        b.mid_price,
        b.spread_bps,
        b.half_spread_bps,
        b.depth_5bps_usd,
        b.depth_10bps_usd,
        b.depth_25bps_usd,
        b.depth_50bps_usd,
        b.top5_imbalance,
        t.tier_usd AS size_tier_usd,
        ts.trade_side,
        ts.book_side,
        vf.taker_fee_bps
    FROM bbo b
    CROSS JOIN tiers t
    CROSS JOIN trade_sides ts
    INNER JOIN venue_fees vf
        ON b.venue = vf.venue
),

level_fills AS (
    SELECT
        g.snapshot_id,
        g.collected_at_utc,
        g.venue,
        g.symbol,
        g.data_source,
        g.best_bid,
        g.best_ask,
        g.mid_price,
        g.spread_bps,
        g.half_spread_bps,
        g.depth_5bps_usd,
        g.depth_10bps_usd,
        g.depth_25bps_usd,
        g.depth_50bps_usd,
        g.top5_imbalance,
        g.size_tier_usd,
        g.trade_side AS side,
        g.taker_fee_bps,
        GREATEST(
            0.0,
            LEAST(l.level_notional_usd, g.size_tier_usd - l.prev_cum_notional_usd)
        ) AS fill_notional_usd,
        GREATEST(
            0.0,
            LEAST(l.level_notional_usd, g.size_tier_usd - l.prev_cum_notional_usd)
        ) / NULLIF(l.price, 0.0) AS fill_base_qty,
        CASE
            WHEN GREATEST(0.0, LEAST(l.level_notional_usd, g.size_tier_usd - l.prev_cum_notional_usd)) > 0.0
            THEN 1 ELSE 0
        END AS level_touched
    FROM grid g
    INNER JOIN levels l
        ON g.snapshot_id = l.snapshot_id
       AND g.venue = l.venue
       AND g.symbol = l.symbol
       AND g.book_side = l.side
),

agg_fills AS (
    SELECT
        snapshot_id,
        MIN(collected_at_utc) AS collected_at_utc,
        venue,
        symbol,
        ANY_VALUE(data_source) AS data_source,
        ANY_VALUE(best_bid) AS best_bid,
        ANY_VALUE(best_ask) AS best_ask,
        ANY_VALUE(mid_price) AS mid_price,
        ANY_VALUE(spread_bps) AS spread_bps,
        ANY_VALUE(half_spread_bps) AS half_spread_bps,
        ANY_VALUE(depth_5bps_usd) AS depth_5bps_usd,
        ANY_VALUE(depth_10bps_usd) AS depth_10bps_usd,
        ANY_VALUE(depth_25bps_usd) AS depth_25bps_usd,
        ANY_VALUE(depth_50bps_usd) AS depth_50bps_usd,
        ANY_VALUE(top5_imbalance) AS top5_imbalance,
        size_tier_usd,
        side,
        ANY_VALUE(taker_fee_bps) AS taker_fee_bps,
        SUM(fill_notional_usd) AS filled_notional_usd,
        SUM(fill_base_qty) AS filled_base_qty,
        SUM(level_touched) AS levels_consumed
    FROM level_fills
    GROUP BY snapshot_id, venue, symbol, size_tier_usd, side
)

SELECT
    snapshot_id || '|' || venue || '|' || symbol || '|' || CAST(CAST(size_tier_usd AS BIGINT) AS VARCHAR) || '|' || side AS walk_key,
    snapshot_id,
    collected_at_utc,
    venue,
    symbol,
    data_source,
    size_tier_usd,
    side,
    best_bid,
    best_ask,
    mid_price,
    spread_bps,
    half_spread_bps,
    depth_5bps_usd,
    depth_10bps_usd,
    depth_25bps_usd,
    depth_50bps_usd,
    top5_imbalance,
    filled_notional_usd,
    filled_base_qty,
    levels_consumed,
    (filled_notional_usd >= size_tier_usd - 1e-6) AS is_full_fill,
    filled_notional_usd / NULLIF(filled_base_qty, 0.0) AS vwap,
    CASE
        WHEN side = 'buy'
        THEN (((filled_notional_usd / NULLIF(filled_base_qty, 0.0)) - mid_price) / NULLIF(mid_price, 0.0)) * 10000.0
        ELSE ((mid_price - (filled_notional_usd / NULLIF(filled_base_qty, 0.0))) / NULLIF(mid_price, 0.0)) * 10000.0
    END AS slippage_bps,
    CASE
        WHEN side = 'buy'
        THEN (((filled_notional_usd / NULLIF(filled_base_qty, 0.0)) - best_ask) / NULLIF(best_ask, 0.0)) * 10000.0
        ELSE ((best_bid - (filled_notional_usd / NULLIF(filled_base_qty, 0.0))) / NULLIF(best_bid, 0.0)) * 10000.0
    END AS price_impact_bps,
    taker_fee_bps,
    CASE
        WHEN side = 'buy'
        THEN ((((filled_notional_usd / NULLIF(filled_base_qty, 0.0)) - mid_price) / NULLIF(mid_price, 0.0)) * 10000.0) + taker_fee_bps
        ELSE (((mid_price - (filled_notional_usd / NULLIF(filled_base_qty, 0.0))) / NULLIF(mid_price, 0.0)) * 10000.0) + taker_fee_bps
    END AS total_execution_cost_bps
FROM agg_fills
