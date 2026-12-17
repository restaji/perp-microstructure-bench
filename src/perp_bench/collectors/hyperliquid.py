"""Hyperliquid public L2 orderbook and funding rate collector."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

import httpx

from perp_bench.collectors.base import BaseCollector, normalize_book_levels, safe_float, utc_now
from perp_bench.models import FundingSnapshot, OrderbookSnapshot, VenueBatch


class HyperliquidCollector(BaseCollector):
    """Collects Hyperliquid L2 books and metaAndAssetCtxs via POST /info."""

    async def _fetch_l2(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        snapshot_id: str,
    ) -> OrderbookSnapshot:
        native = self.spec.symbol_map[symbol]
        url = f"{self.spec.rest_base_url.rstrip('/')}/info"
        payload, latency_ms = await self._request_json(
            client,
            "POST",
            url,
            json_body={"type": "l2Book", "coin": native},
        )
        levels = payload.get("levels", [[], []])
        raw_bids = [(float(lvl["px"]), float(lvl["sz"])) for lvl in levels[0]]
        raw_asks = [(float(lvl["px"]), float(lvl["sz"])) for lvl in levels[1]]

        return OrderbookSnapshot(
            snapshot_id=snapshot_id,
            collected_at_utc=utc_now(),
            exchange_ts_ms=int(payload.get("time") or 0),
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
        symbols: Sequence[str],
        snapshot_id: str,
    ) -> list[FundingSnapshot]:
        url = f"{self.spec.rest_base_url.rstrip('/')}/info"
        payload, _ = await self._request_json(
            client,
            "POST",
            url,
            json_body={"type": "metaAndAssetCtxs"},
        )
        meta, asset_ctxs = payload[0], payload[1]
        ctx_by_coin = {
            item["name"]: asset_ctxs[idx]
            for idx, item in enumerate(meta.get("universe", []))
            if idx < len(asset_ctxs)
        }

        now = utc_now()
        results: list[FundingSnapshot] = []
        for symbol in symbols:
            native = self.spec.symbol_map[symbol]
            ctx = ctx_by_coin.get(native)
            if ctx is None:
                continue
            mark_px = safe_float(ctx.get("markPx"))
            oi_base = safe_float(ctx.get("openInterest"))
            oi_usd = (oi_base * mark_px) if (oi_base is not None and mark_px is not None) else None
            funding_rate = safe_float(ctx.get("funding"))
            if funding_rate is None:
                continue
            results.append(
                FundingSnapshot(
                    snapshot_id=snapshot_id,
                    collected_at_utc=now,
                    venue=self.spec.name,
                    symbol=symbol,
                    native_symbol=native,
                    funding_rate=funding_rate,
                    funding_interval_hours=self.spec.funding_interval_hours,
                    mark_price=mark_px,
                    index_price=safe_float(ctx.get("oraclePx")),
                    open_interest=oi_usd,
                    volume_24h_usd=safe_float(ctx.get("dayNtlVlm")),
                    next_funding_time_ms=None,
                    data_source="mainnet",
                )
            )
        return results

    async def collect_batch(
        self,
        client: httpx.AsyncClient,
        symbols: Sequence[str],
        snapshot_id: str,
    ) -> VenueBatch:
        batch = VenueBatch(venue=self.spec.name)
        tasks = [self._fetch_l2(client, sym, snapshot_id) for sym in symbols]
        funding_task = self._fetch_funding(client, symbols, snapshot_id)
        outcomes = await asyncio.gather(*tasks, funding_task, return_exceptions=True)

        for sym, outcome in zip(symbols, outcomes[:-1], strict=True):
            if isinstance(outcome, Exception):
                batch.errors.append(f"hyperliquid l2Book {sym}: {outcome}")
            else:
                batch.orderbooks.append(outcome)

        funding_outcome = outcomes[-1]
        if isinstance(funding_outcome, Exception):
            batch.errors.append(f"hyperliquid metaAndAssetCtxs: {funding_outcome}")
        else:
            batch.funding.extend(funding_outcome)

        return batch
