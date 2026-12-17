-- Staging model: BBO, spread, depth bands (5/10/25/50 bps), and top-5 orderbook imbalance per snapshot.

WITH levels AS (
    SELECT * FROM {{ ref('stg_orderbook_levels') }}
),

bbo AS (
    SELECT
        snapshot_id,
        MIN(collected_at_utc) AS collected_at_utc,
        venue,
        symbol,
        ANY_VALUE(data_source) AS data_source,
        MAX(CASE WHEN side = 'bid' THEN price END) AS best_bid,
        MIN(CASE WHEN side = 'ask' THEN price END) AS best_ask,
        COUNT(CASE WHEN side = 'bid' THEN 1 END) AS bid_levels,
        COUNT(CASE WHEN side = 'ask' THEN 1 END) AS ask_levels,
        AVG(latency_ms) AS avg_latency_ms
    FROM levels
    GROUP BY snapshot_id, venue, symbol
    HAVING best_bid IS NOT NULL AND best_ask IS NOT NULL
),

with_mid AS (
    SELECT
        snapshot_id,
        collected_at_utc,
        venue,
        symbol,
        data_source,
        best_bid,
        best_ask,
        (best_bid + best_ask) / 2.0 AS mid_price,
        ((best_ask - best_bid) / NULLIF((best_bid + best_ask) / 2.0, 0.0)) * 10000.0 AS spread_bps,
        ((best_ask - best_bid) / NULLIF((best_bid + best_ask), 0.0)) * 10000.0 AS half_spread_bps,
        bid_levels,
        ask_levels,
        avg_latency_ms
    FROM bbo
),

depth_agg AS (
    SELECT
        l.snapshot_id,
        l.venue,
        l.symbol,
        SUM(
            CASE
                WHEN ABS(l.price - m.mid_price) / NULLIF(m.mid_price, 0.0) * 10000.0 <= 5.0
                THEN l.level_notional_usd ELSE 0.0
            END
        ) AS depth_5bps_usd,
        SUM(
            CASE
                WHEN ABS(l.price - m.mid_price) / NULLIF(m.mid_price, 0.0) * 10000.0 <= 10.0
                THEN l.level_notional_usd ELSE 0.0
            END
        ) AS depth_10bps_usd,
        SUM(
            CASE
                WHEN ABS(l.price - m.mid_price) / NULLIF(m.mid_price, 0.0) * 10000.0 <= 25.0
                THEN l.level_notional_usd ELSE 0.0
            END
        ) AS depth_25bps_usd,
        SUM(
            CASE
                WHEN ABS(l.price - m.mid_price) / NULLIF(m.mid_price, 0.0) * 10000.0 <= 50.0
                THEN l.level_notional_usd ELSE 0.0
            END
        ) AS depth_50bps_usd,
        SUM(CASE WHEN l.side = 'bid' AND l.book_level <= 5 THEN l.level_notional_usd ELSE 0.0 END) AS top5_bid_usd,
        SUM(CASE WHEN l.side = 'ask' AND l.book_level <= 5 THEN l.level_notional_usd ELSE 0.0 END) AS top5_ask_usd
    FROM levels l
    INNER JOIN with_mid m
        ON l.snapshot_id = m.snapshot_id
       AND l.venue = m.venue
       AND l.symbol = m.symbol
    GROUP BY l.snapshot_id, l.venue, l.symbol
)

SELECT
    m.snapshot_id,
    m.collected_at_utc,
    m.venue,
    m.symbol,
    m.data_source,
    m.best_bid,
    m.best_ask,
    m.mid_price,
    m.spread_bps,
    m.half_spread_bps,
    d.depth_5bps_usd,
    d.depth_10bps_usd,
    d.depth_25bps_usd,
    d.depth_50bps_usd,
    (d.top5_bid_usd - d.top5_ask_usd) / NULLIF(d.top5_bid_usd + d.top5_ask_usd, 0.0) AS top5_imbalance,
    m.bid_levels,
    m.ask_levels,
    m.avg_latency_ms
FROM with_mid m
INNER JOIN depth_agg d
    ON m.snapshot_id = d.snapshot_id
   AND m.venue = d.venue
   AND m.symbol = d.symbol
