"""Binance Futures public depth and premium index collector with optional testnet fallback."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Sequence

import httpx

from perp_bench.collectors.base import BaseCollector, normalize_book_levels, safe_float, utc_now
from perp_bench.config import VenueSpec
from perp_bench.models import FundingSnapshot, OrderbookSnapshot, VenueBatch

logger = logging.getLogger(__name__)


class BinanceCollector(BaseCollector):
    """Collects Binance USD-M Futures orderbooks and funding rates."""

    def __init__(
        self,
        spec: VenueSpec,
        timeout_s: float = 10.0,
        max_retries: int = 2,
        allow_testnet_fallback: bool | None = None,
    ) -> None:
        super().__init__(spec=spec, timeout_s=timeout_s, max_retries=max_retries)
        if allow_testnet_fallback is None:
            allow_testnet_fallback = os.environ.get("BINANCE_ALLOW_TESTNET_FALLBACK", "0") == "1"
        self.allow_testnet_fallback = allow_testnet_fallback

    async def _request_with_fallback(
        self,
        client: httpx.AsyncClient,
        path: str,
        params: dict[str, str | int],
    ) -> tuple[dict, float, str]:
        primary_url = f"{self.spec.rest_base_url.rstrip('/')}{path}"
        try:
            payload, latency_ms = await self._request_json(client, "GET", primary_url, params=params)
            data_source = "testnet_fallback" if "testnet" in self.spec.rest_base_url else "mainnet"
            return payload, latency_ms, data_source
        except (httpx.HTTPError, OSError) as exc:
            is_blocked_status = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (
                403,
                451,
            )
            is_transport_or_ssl = isinstance(exc, (httpx.TransportError, OSError))
            if not (self.allow_testnet_fallback and self.spec.fallback_rest_base_url and (is_blocked_status or is_transport_or_ssl)):
                raise
            fallback_url = f"{self.spec.fallback_rest_base_url.rstrip('/')}{path}"
            logger.warning(
                "Binance primary endpoint (%s) failed (%s); falling back to %s (tagged data_source='testnet_fallback')",
                self.spec.rest_base_url,
                exc,
                self.spec.fallback_rest_base_url,
            )
            payload, latency_ms = await self._request_json(client, "GET", fallback_url, params=params)
            return payload, latency_ms, "testnet_fallback"

    async def _fetch_orderbook(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        snapshot_id: str,
    ) -> OrderbookSnapshot:
        native = self.spec.symbol_map[symbol]
        payload, latency_ms, data_source = await self._request_with_fallback(
            client,
            "/fapi/v1/depth",
            {"symbol": native, "limit": 100},
        )
        raw_bids = [(float(px), float(sz)) for px, sz in payload.get("bids", [])]
        raw_asks = [(float(px), float(sz)) for px, sz in payload.get("asks", [])]
        now = utc_now()
        ts_ms = int(payload.get("T") or payload.get("E") or int(now.timestamp() * 1000))

        return OrderbookSnapshot(
            snapshot_id=snapshot_id,
            collected_at_utc=now,
            exchange_ts_ms=ts_ms,
            venue=self.spec.name,
            symbol=symbol,
            native_symbol=native,
            bids=normalize_book_levels(raw_bids, descending=True),
            asks=normalize_book_levels(raw_asks, descending=False),
            latency_ms=latency_ms,
            data_source=data_source,
        )

    async def _fetch_funding(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        snapshot_id: str,
    ) -> FundingSnapshot:
        native = self.spec.symbol_map[symbol]
        prem_payload, _, data_source = await self._request_with_fallback(
            client,
            "/fapi/v1/premiumIndex",
            {"symbol": native},
        )

        mark_px = safe_float(prem_payload.get("markPrice"))
        index_px = safe_float(prem_payload.get("indexPrice"))
        funding_rate = safe_float(prem_payload.get("lastFundingRate"))
        if funding_rate is None:
            raise ValueError(f"lastFundingRate missing for Binance {native}")

        # Fetch openInterest and 24h quoteVolume concurrently; non-fatal if omitted
        oi_usd: float | None = None
        vol_24h_usd: float | None = None
        base_url = (
            self.spec.fallback_rest_base_url
            if data_source == "testnet_fallback" and self.spec.fallback_rest_base_url
            else self.spec.rest_base_url
        ).rstrip("/")

        oi_res, ticker_res = await asyncio.gather(
            self._request_json(client, "GET", f"{base_url}/fapi/v1/openInterest", params={"symbol": native}),
            self._request_json(client, "GET", f"{base_url}/fapi/v1/ticker/24hr", params={"symbol": native}),
            return_exceptions=True,
        )
        if not isinstance(oi_res, Exception):
            oi_base = safe_float(oi_res[0].get("openInterest"))
            if oi_base is not None and mark_px is not None:
                oi_usd = oi_base * mark_px
        if not isinstance(ticker_res, Exception):
            vol_24h_usd = safe_float(ticker_res[0].get("quoteVolume"))

        return FundingSnapshot(
            snapshot_id=snapshot_id,
            collected_at_utc=utc_now(),
            venue=self.spec.name,
            symbol=symbol,
            native_symbol=native,
            funding_rate=funding_rate,
            funding_interval_hours=self.spec.funding_interval_hours,
            mark_price=mark_px,
            index_price=index_px,
            open_interest=oi_usd,
            volume_24h_usd=vol_24h_usd,
            next_funding_time_ms=int(prem_payload["nextFundingTime"])
            if prem_payload.get("nextFundingTime") is not None
            else None,
            data_source=data_source,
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
                batch.errors.append(f"binance depth {sym}: {ob_out}")
            else:
                batch.orderbooks.append(ob_out)

        for sym, f_out in zip(symbols, outcomes[n:], strict=True):
            if isinstance(f_out, Exception):
                batch.errors.append(f"binance funding {sym}: {f_out}")
            else:
                batch.funding.append(f_out)

        return batch
