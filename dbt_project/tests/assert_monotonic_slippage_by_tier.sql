-- Fails if fully-filled average slippage decreases as order notional increases.

WITH ordered AS (
    SELECT
        venue,
        symbol,
        side,
        size_tier_usd,
        full_fill_rate,
        avg_slippage_bps,
        LAG(avg_slippage_bps) OVER (
            PARTITION BY venue, symbol, side
            ORDER BY size_tier_usd ASC
        ) AS prev_avg_slippage_bps,
        LAG(full_fill_rate) OVER (
            PARTITION BY venue, symbol, side
            ORDER BY size_tier_usd ASC
        ) AS prev_full_fill_rate
    FROM {{ ref('mart_execution_cost_by_tier') }}
)

SELECT
    venue,
    symbol,
    side,
    size_tier_usd,
    prev_avg_slippage_bps,
    avg_slippage_bps
FROM ordered
WHERE prev_avg_slippage_bps IS NOT NULL
  AND full_fill_rate = 1.0
  AND prev_full_fill_rate = 1.0
  AND avg_slippage_bps < prev_avg_slippage_bps - 1e-6
