"""Orderly Network collector (public WebSocket orderbook + public REST futures metadata)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Sequence

import httpx
import websockets

from perp_bench.collectors.base import BaseCollector, normalize_book_levels, safe_float, utc_now
from perp_bench.models import FundingSnapshot, OrderbookSnapshot, VenueBatch


class OrderlyCollector(BaseCollector):
    """Collects Orderly L2 orderbooks via public WebSocket and funding via public REST."""

    async def _fetch_ws_orderbooks(
        self,
        symbols: Sequence[str],
        snapshot_id: str,
    ) -> dict[str, OrderbookSnapshot]:
        if not self.spec.ws_url:
            raise ValueError("Orderly ws_url is not configured")

        native_to_sym = {self.spec.symbol_map[s]: s for s in symbols}
        collected: dict[str, OrderbookSnapshot] = {}

        t_connect = time.perf_counter()
        async with websockets.connect(
            self.spec.ws_url,
            open_timeout=self.timeout_s,
            close_timeout=2.0,
        ) as ws:
            for idx, native in enumerate(native_to_sym):
                await ws.send(
                    json.dumps(
                        {
                            "id": f"sub_{idx}",
                            "event": "subscribe",
                            "topic": f"{native}@orderbook",
                        }
                    )
                )

            deadline = time.monotonic() + max(self.timeout_s, 10.0)
            while len(collected) < len(symbols):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                raw_msg = await asyncio.wait_for(ws.recv(), timeout=remaining)
                msg = json.loads(raw_msg)

                if msg.get("event") == "ping":
                    await ws.send(json.dumps({"event": "pong", "ts": msg.get("ts")}))
                    continue

                topic = msg.get("topic", "")
                if not topic.endswith("@orderbook"):
                    continue

                data = msg.get("data") or {}
                native = data.get("symbol") or topic.split("@", 1)[0]
                sym = native_to_sym.get(native)
                if sym is None or sym in collected:
                    continue

                raw_bids = [(float(px), float(sz)) for px, sz in data.get("bids", [])]
                raw_asks = [(float(px), float(sz)) for px, sz in data.get("asks", [])]
                latency_ms = (time.perf_counter() - t_connect) * 1000.0
                collected[sym] = OrderbookSnapshot(
                    snapshot_id=snapshot_id,
                    collected_at_utc=utc_now(),
                    exchange_ts_ms=int(msg.get("ts") or 0),
                    venue=self.spec.name,
                    symbol=sym,
                    native_symbol=native,
                    bids=normalize_book_levels(raw_bids, descending=True),
                    asks=normalize_book_levels(raw_asks, descending=False),
                    latency_ms=latency_ms,
                    data_source="mainnet",
                )

        return collected

    async def _fetch_funding(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        snapshot_id: str,
    ) -> FundingSnapshot:
        native = self.spec.symbol_map[symbol]
        url = f"{self.spec.rest_base_url.rstrip('/')}/v1/public/futures/{native}"
        payload, _ = await self._request_json(client, "GET", url)
        data = payload.get("data") or {}

        mark_px = safe_float(data.get("mark_price"))
        oi_base = safe_float(data.get("open_interest"))
        oi_usd = (oi_base * mark_px) if (oi_base is not None and mark_px is not None) else None
        funding_rate = safe_float(data.get("est_funding_rate"))
        if funding_rate is None:
            funding_rate = safe_float(data.get("last_funding_rate"))
        if funding_rate is None:
            raise ValueError(f"Funding rate missing for Orderly {native}")

        return FundingSnapshot(
            snapshot_id=snapshot_id,
            collected_at_utc=utc_now(),
            venue=self.spec.name,
            symbol=symbol,
            native_symbol=native,
            funding_rate=funding_rate,
            funding_interval_hours=self.spec.funding_interval_hours,
            mark_price=mark_px,
            index_price=safe_float(data.get("index_price")),
            open_interest=oi_usd,
            volume_24h_usd=safe_float(data.get("24h_amount")),
            next_funding_time_ms=int(data["next_funding_time"])
            if data.get("next_funding_time") is not None
            else None,
            data_source="mainnet",
        )

    async def collect_batch(
        self,
        client: httpx.AsyncClient,
        symbols: Sequence[str],
        snapshot_id: str,
    ) -> VenueBatch:
        batch = VenueBatch(venue=self.spec.name)
        ws_task = self._fetch_ws_orderbooks(symbols, snapshot_id)
        funding_tasks = [self._fetch_funding(client, sym, snapshot_id) for sym in symbols]

        outcomes = await asyncio.gather(ws_task, *funding_tasks, return_exceptions=True)

        ws_outcome = outcomes[0]
        if isinstance(ws_outcome, Exception):
            batch.errors.append(f"orderly ws orderbook: {ws_outcome}")
        else:
            for sym in symbols:
                snap = ws_outcome.get(sym)
                if snap is None:
                    batch.errors.append(f"orderly ws orderbook {sym}: timed out waiting for snapshot")
                else:
                    batch.orderbooks.append(snap)

        for sym, f_out in zip(symbols, outcomes[1:], strict=True):
            if isinstance(f_out, Exception):
                batch.errors.append(f"orderly funding {sym}: {f_out}")
            else:
                batch.funding.append(f_out)

        return batch
