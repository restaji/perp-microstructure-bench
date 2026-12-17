-- Fails if any orderbook snapshot has a crossed or locked book (best_ask <= best_bid).

SELECT
    snapshot_id,
    venue,
    symbol,
    best_bid,
    best_ask
FROM {{ ref('stg_bbo_snapshots') }}
WHERE best_ask <= best_bid
