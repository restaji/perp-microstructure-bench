-- Fails if any mart tier has negative total execution cost or negative slippage.

SELECT
    tier_key,
    venue,
    symbol,
    size_tier_usd,
    side,
    avg_slippage_bps,
    avg_total_execution_cost_bps
FROM {{ ref('mart_execution_cost_by_tier') }}
WHERE avg_total_execution_cost_bps < 0.0
   OR avg_slippage_bps < -1e-6
