-- Mart model: cross-venue execution cost summary by symbol, notional tier, and side.

WITH walk AS (
    SELECT * FROM {{ ref('int_walk_the_book') }}
),

funding_agg AS (
    SELECT
        venue,
        symbol,
        AVG(annualized_funding_apr_pct) AS avg_annualized_funding_apr_pct
    FROM {{ ref('stg_funding_rates') }}
    GROUP BY venue, symbol
)

SELECT
    w.venue || '|' || w.symbol || '|' || CAST(CAST(w.size_tier_usd AS BIGINT) AS VARCHAR) || '|' || w.side AS tier_key,
    w.venue,
    w.symbol,
    w.size_tier_usd,
    w.side,
    ANY_VALUE(w.data_source) AS data_source,
    COUNT(*) AS n_snapshots,
    AVG(CASE WHEN w.is_full_fill THEN 1.0 ELSE 0.0 END) AS full_fill_rate,
    AVG(w.mid_price) AS avg_mid_price,
    AVG(w.spread_bps) AS avg_spread_bps,
    AVG(w.half_spread_bps) AS avg_half_spread_bps,
    AVG(w.price_impact_bps) AS avg_price_impact_bps,
    AVG(w.slippage_bps) AS avg_slippage_bps,
    MEDIAN(w.slippage_bps) AS median_slippage_bps,
    QUANTILE_CONT(w.slippage_bps, 0.95) AS p95_slippage_bps,
    ANY_VALUE(w.taker_fee_bps) AS taker_fee_bps,
    AVG(w.total_execution_cost_bps) AS avg_total_execution_cost_bps,
    MEDIAN(w.total_execution_cost_bps) AS median_total_execution_cost_bps,
    QUANTILE_CONT(w.total_execution_cost_bps, 0.95) AS p95_total_execution_cost_bps,
    AVG(w.levels_consumed) AS avg_levels_consumed,
    AVG(w.depth_10bps_usd) AS avg_depth_10bps_usd,
    AVG(w.depth_50bps_usd) AS avg_depth_50bps_usd,
    f.avg_annualized_funding_apr_pct
FROM walk w
LEFT JOIN funding_agg f
    ON w.venue = f.venue
   AND w.symbol = f.symbol
GROUP BY w.venue, w.symbol, w.size_tier_usd, w.side, f.avg_annualized_funding_apr_pct
ORDER BY w.symbol, w.size_tier_usd, w.side, avg_total_execution_cost_bps
