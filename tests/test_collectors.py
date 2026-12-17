"""Async unit tests for venue collectors with mocked HTTP and WebSocket transports."""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx

from perp_bench.collectors import (
    BinanceCollector,
    DydxCollector,
    HyperliquidCollector,
    OrderlyCollector,
)
from perp_bench.config import get_venue_configs


async def test_hyperliquid_collector_parses_book_and_funding() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        if body["type"] == "l2Book":
            return httpx.Response(
                200,
                json={
                    "coin": "BTC",
                    "time": 1700000000000,
                    "levels": [
                        [{"px": "45000.0", "sz": "1.5", "n": 2}],
                        [{"px": "45001.0", "sz": "2.0", "n": 3}],
                    ],
                },
            )
        if body["type"] == "metaAndAssetCtxs":
            return httpx.Response(
                200,
                json=[
                    {"universe": [{"name": "BTC"}]},
                    [
                        {
                            "funding": "0.0000125",
                            "openInterest": "100.0",
                            "markPx": "45000.5",
                            "oraclePx": "45000.0",
                            "dayNtlVlm": "500000000.0",
                        }
                    ],
                ],
            )
        return httpx.Response(404)

    spec = get_venue_configs()["hyperliquid"]
    collector = HyperliquidCollector(spec)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        batch = await collector.collect_batch(client, ["BTC"], "snap_test")

    assert not batch.errors
    assert len(batch.orderbooks) == 1
    assert batch.orderbooks[0].bids[0].price == 45000.0
    assert batch.orderbooks[0].asks[0].price == 45001.0
    assert len(batch.funding) == 1
    assert batch.funding[0].funding_rate == 0.0000125
    assert batch.funding[0].open_interest == 4_500_050.0


async def test_dydx_collector_parses_book_and_funding() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/v4/orderbooks/perpetualMarket/ETH-USD" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "bids": [{"price": "1430.0", "size": "10.0"}],
                    "asks": [{"price": "1430.5", "size": "8.0"}],
                },
            )
        if "/v4/perpetualMarkets" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "markets": {
                        "ETH-USD": {
                            "oraclePrice": "1430.2",
                            "nextFundingRate": "0.00002",
                            "openInterest": "1000.0",
                            "volume24H": "25000000.0",
                        }
                    }
                },
            )
        return httpx.Response(404)

    spec = get_venue_configs()["dydx"]
    collector = DydxCollector(spec)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        batch = await collector.collect_batch(client, ["ETH"], "snap_test")

    assert not batch.errors
    assert len(batch.orderbooks) == 1
    assert batch.orderbooks[0].symbol == "ETH"
    assert len(batch.funding) == 1
    assert batch.funding[0].funding_interval_hours == 1


async def test_binance_collector_testnet_fallback_tagging() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host == "fapi.binance.com":
            return httpx.Response(403, json={"error": 403})
        if "/fapi/v1/depth" in str(request.url):
            return httpx.Response(
                200,
                json={"T": 1700000000123, "bids": [["56.8", "100"]], "asks": [["56.9", "120"]]},
            )
        if "/fapi/v1/premiumIndex" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "markPrice": "56.85",
                    "indexPrice": "56.84",
                    "lastFundingRate": "0.0001",
                    "nextFundingTime": 1700006400000,
                },
            )
        if "/fapi/v1/openInterest" in str(request.url):
            return httpx.Response(200, json={"openInterest": "50000"})
        if "/fapi/v1/ticker/24hr" in str(request.url):
            return httpx.Response(200, json={"quoteVolume": "90000000"})
        return httpx.Response(404)

    spec = get_venue_configs()["binance"]
    collector = BinanceCollector(spec, allow_testnet_fallback=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        batch = await collector.collect_batch(client, ["SOL"], "snap_test")

    assert not batch.errors
    assert len(batch.orderbooks) == 1
    assert batch.orderbooks[0].data_source == "testnet_fallback"
    assert len(batch.funding) == 1
    assert batch.funding[0].data_source == "testnet_fallback"
    assert batch.funding[0].volume_24h_usd == 90_000_000.0


async def test_orderly_collector_ws_and_rest() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "/v1/public/futures/PERP_BTC_USDC" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "data": {
                        "mark_price": 45700.0,
                        "index_price": 45705.0,
                        "est_funding_rate": 0.0001,
                        "next_funding_time": 1700006400000,
                        "open_interest": 200.0,
                        "24h_amount": 1500000.0,
                    },
                },
            )
        return httpx.Response(404)

    class FakeWS:
        def __init__(self) -> None:
            self.sent: list[str] = []
            self._messages = iter(
                [
                    json.dumps({"event": "ping", "ts": 1}),
                    json.dumps(
                        {
                            "topic": "PERP_BTC_USDC@orderbook",
                            "ts": 1700000000555,
                            "data": {
                                "symbol": "PERP_BTC_USDC",
                                "bids": [[45699.0, 0.5]],
                                "asks": [[45701.0, 0.7]],
                            },
                        }
                    ),
                ]
            )

        async def __aenter__(self) -> FakeWS:
            return self

        async def __aexit__(self, *args: object) -> None:
            return None

        async def send(self, payload: str) -> None:
            self.sent.append(payload)

        async def recv(self) -> str:
            return next(self._messages)

    fake_ws = FakeWS()
    spec = get_venue_configs()["orderly"]
    collector = OrderlyCollector(spec)

    with patch("perp_bench.collectors.orderly.websockets.connect", return_value=fake_ws):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            batch = await collector.collect_batch(client, ["BTC"], "snap_test")

    assert not batch.errors
    assert len(batch.orderbooks) == 1
    assert batch.orderbooks[0].bids[0].price == 45699.0
    assert any('"event": "pong"' in msg for msg in fake_ws.sent)
    assert len(batch.funding) == 1
    assert batch.funding[0].funding_interval_hours == 8
