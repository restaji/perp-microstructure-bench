-- Staging model: cleaned, ordered L2 orderbook levels with cumulative USD notional depth.

WITH base AS (
    SELECT
        snapshot_id,
        collected_at_utc,
        exchange_ts_ms,
        LOWER(TRIM(venue)) AS venue,
        UPPER(TRIM(symbol)) AS symbol,
        native_symbol,
        LOWER(TRIM(side)) AS side,
        CAST(price AS DOUBLE) AS price,
        CAST(size AS DOUBLE) AS size,
        CAST(price AS DOUBLE) * CAST(size AS DOUBLE) AS level_notional_usd,
        CAST(latency_ms AS DOUBLE) AS latency_ms,
        COALESCE(data_source, 'mainnet') AS data_source
    FROM {{ source('raw', 'raw_orderbook_levels') }}
    WHERE price > 0
      AND size > 0
      AND LOWER(TRIM(side)) IN ('bid', 'ask')
),

ordered AS (
    SELECT
        *,
        ROW_NUMBER() OVER (
            PARTITION BY snapshot_id, venue, symbol, side
            ORDER BY
                CASE WHEN side = 'bid' THEN -price ELSE price END ASC
        ) AS book_level
    FROM base
)

SELECT
    snapshot_id,
    collected_at_utc,
    exchange_ts_ms,
    venue,
    symbol,
    native_symbol,
    side,
    book_level,
    price,
    size,
    level_notional_usd,
    SUM(level_notional_usd) OVER (
        PARTITION BY snapshot_id, venue, symbol, side
        ORDER BY book_level ASC
        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
    ) AS cum_notional_usd,
    COALESCE(
        SUM(level_notional_usd) OVER (
            PARTITION BY snapshot_id, venue, symbol, side
            ORDER BY book_level ASC
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ),
        0.0
    ) AS prev_cum_notional_usd,
    latency_ms,
    data_source
FROM ordered
