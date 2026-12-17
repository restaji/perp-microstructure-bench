-- Staging model: funding rates normalized across 1h (Hyperliquid, dYdX) and 8h (Orderly, Binance) intervals.

SELECT
    snapshot_id,
    collected_at_utc,
    LOWER(TRIM(venue)) AS venue,
    UPPER(TRIM(symbol)) AS symbol,
    native_symbol,
    CAST(funding_rate AS DOUBLE) AS raw_funding_rate,
    CAST(funding_interval_hours AS INTEGER) AS funding_interval_hours,
    CAST(funding_rate AS DOUBLE) / NULLIF(CAST(funding_interval_hours AS DOUBLE), 0.0) AS funding_rate_1h,
    CAST(funding_rate AS DOUBLE) * (8.0 / NULLIF(CAST(funding_interval_hours AS DOUBLE), 0.0)) AS funding_rate_8h,
    CAST(funding_rate AS DOUBLE) * (8760.0 / NULLIF(CAST(funding_interval_hours AS DOUBLE), 0.0)) * 100.0 AS annualized_funding_apr_pct,
    CAST(mark_price AS DOUBLE) AS mark_price,
    CAST(index_price AS DOUBLE) AS index_price,
    CASE
        WHEN mark_price IS NOT NULL AND index_price IS NOT NULL AND index_price > 0
        THEN ((CAST(mark_price AS DOUBLE) - CAST(index_price AS DOUBLE)) / CAST(index_price AS DOUBLE)) * 10000.0
        ELSE NULL
    END AS basis_bps,
    CAST(open_interest AS DOUBLE) AS open_interest_usd,
    CAST(volume_24h_usd AS DOUBLE) AS volume_24h_usd,
    next_funding_time_ms,
    COALESCE(data_source, 'mainnet') AS data_source
FROM {{ source('raw', 'raw_funding_rates') }}
WHERE funding_interval_hours > 0
