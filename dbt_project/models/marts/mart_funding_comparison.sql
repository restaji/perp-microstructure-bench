-- Mart model: cross-venue funding rate, mark/index basis, open interest, and 24h volume comparison.

SELECT
    venue || '|' || symbol AS venue_symbol_key,
    venue,
    symbol,
    ANY_VALUE(data_source) AS data_source,
    COUNT(*) AS n_snapshots,
    AVG(funding_interval_hours) AS funding_interval_hours,
    AVG(funding_rate_8h) * 10000.0 AS avg_funding_rate_8h_bps,
    AVG(annualized_funding_apr_pct) AS avg_annualized_funding_apr_pct,
    COALESCE(STDDEV_SAMP(annualized_funding_apr_pct), 0.0) AS std_annualized_funding_apr_pct,
    AVG(basis_bps) AS avg_basis_bps,
    AVG(open_interest_usd) AS avg_open_interest_usd,
    AVG(volume_24h_usd) AS avg_volume_24h_usd
FROM {{ ref('stg_funding_rates') }}
GROUP BY venue, symbol
ORDER BY symbol, avg_annualized_funding_apr_pct DESC
