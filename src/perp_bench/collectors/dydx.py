"""dYdX v4 public indexer orderbook and funding rate collector."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

import httpx

from perp_bench.collectors.base import BaseCollector, normalize_book_levels, safe_float, utc_now
from perp_bench.models import FundingSnapshot, OrderbookSnapshot, VenueBatch


class DydxCollector(BaseCollector):
    """Collects dYdX v4 orderbooks and perpetual market metadata."""

    async def _fetch_orderbook(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        snapshot_id: str,
    ) -> OrderbookSnapshot:
        native = self.spec.symbol_map[symbol]
        url = f"{self.spec.rest_base_url.rstrip('/')}/v4/orderbooks/perpetualMarket/{native}"
        payload, latency_ms = await self._request_json(client, "GET", url)

        raw_bids = [(float(lvl["price"]), float(lvl["size"])) for lvl in payload.get("bids", [])]
        raw_asks = [(float(lvl["price"]), float(lvl["size"])) for lvl in payload.get("asks", [])]
        now = utc_now()

        return OrderbookSnapshot(
            snapshot_id=snapshot_id,
            collected_at_utc=now,
            exchange_ts_ms=int(now.timestamp() * 1000),
            venue=self.spec.name,
            symbol=symbol,
            native_symbol=native,
            bids=normalize_book_levels(raw_bids, descending=True),
            asks=normalize_book_levels(raw_asks, descending=False),
            latency_ms=latency_ms,
            data_source="mainnet",
        )

    async def _fetch_funding(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        snapshot_id: str,
    ) -> FundingSnapshot:
        native = self.spec.symbol_map[symbol]
        url = f"{self.spec.rest_base_url.rstrip('/')}/v4/perpetualMarkets"
        payload, _ = await self._request_json(client, "GET", url, params={"ticker": native})

        market = payload.get("markets", {}).get(native)
        if market is None:
            raise ValueError(f"Market {native} missing in dYdX perpetualMarkets response")

        oracle_px = safe_float(market.get("oraclePrice"))
        oi_base = safe_float(market.get("openInterest"))
        oi_usd = (oi_base * oracle_px) if (oi_base is not None and oracle_px is not None) else None
        funding_rate = safe_float(market.get("nextFundingRate"))
        if funding_rate is None:
            raise ValueError(f"nextFundingRate missing for {native}")

        return FundingSnapshot(
            snapshot_id=snapshot_id,
            collected_at_utc=utc_now(),
            venue=self.spec.name,
            symbol=symbol,
            native_symbol=native,
            funding_rate=funding_rate,
            funding_interval_hours=self.spec.funding_interval_hours,
            mark_price=oracle_px,
            index_price=oracle_px,
            open_interest=oi_usd,
            volume_24h_usd=safe_float(market.get("volume24H")),
            next_funding_time_ms=None,
            data_source="mainnet",
        )

    async def collect_batch(
        self,
        client: httpx.AsyncClient,
        symbols: Sequence[str],
        snapshot_id: str,
    ) -> VenueBatch:
        batch = VenueBatch(venue=self.spec.name)
        ob_tasks = [self._fetch_orderbook(client, sym, snapshot_id) for sym in symbols]
        funding_tasks = [self._fetch_funding(client, sym, snapshot_id) for sym in symbols]

        outcomes = await asyncio.gather(*ob_tasks, *funding_tasks, return_exceptions=True)
        n = len(symbols)

        for sym, ob_out in zip(symbols, outcomes[:n], strict=True):
            if isinstance(ob_out, Exception):
                batch.errors.append(f"dydx orderbook {sym}: {ob_out}")
            else:
                batch.orderbooks.append(ob_out)

        for sym, f_out in zip(symbols, outcomes[n:], strict=True):
            if isinstance(f_out, Exception):
                batch.errors.append(f"dydx funding {sym}: {f_out}")
            else:
                batch.funding.append(f_out)

        return batch
