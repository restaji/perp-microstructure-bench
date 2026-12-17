"""Base collector abstraction with shared HTTP retry and latency timing."""

from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import httpx

from perp_bench.config import VenueSpec
from perp_bench.models import OrderbookLevel, VenueBatch


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(UTC)


def safe_float(value: Any) -> float | None:
    """Convert a scalar to float, returning None if missing or unparseable."""
    if value is None or value == "":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed


def normalize_book_levels(
    raw_levels: Sequence[tuple[float, float]],
    descending: bool,
    max_levels: int = 100,
) -> list[OrderbookLevel]:
    """Filter non-positive levels, sort by price, and cap depth."""
    cleaned = [
        OrderbookLevel(price=px, size=sz)
        for px, sz in raw_levels
        if px > 0.0 and sz > 0.0
    ]
    cleaned.sort(key=lambda lvl: lvl.price, reverse=descending)
    return cleaned[:max_levels]


class BaseCollector(ABC):
    """Abstract async collector for a single perpetual futures venue."""

    def __init__(
        self,
        spec: VenueSpec,
        timeout_s: float = 10.0,
        max_retries: int = 2,
    ) -> None:
        self.spec = spec
        self.timeout_s = timeout_s
        self.max_retries = max_retries

    async def _request_json(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        json_body: dict[str, Any] | None = None,
        params: dict[str, Any] | None = None,
    ) -> tuple[Any, float]:
        """Execute an HTTP request with exponential backoff and return (payload, latency_ms)."""
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            t0 = time.perf_counter()
            try:
                resp = await client.request(
                    method,
                    url,
                    json=json_body,
                    params=params,
                    timeout=self.timeout_s,
                )
                resp.raise_for_status()
                latency_ms = (time.perf_counter() - t0) * 1000.0
                return resp.json(), latency_ms
            except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
                last_exc = exc
                # Do not retry client errors like 400/401/403/404/451
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (
                    400,
                    401,
                    403,
                    404,
                    451,
                ):
                    raise
                if attempt < self.max_retries:
                    await asyncio.sleep(0.25 * (2**attempt))
        assert last_exc is not None
        raise last_exc

    @abstractmethod
    async def collect_batch(
        self,
        client: httpx.AsyncClient,
        symbols: Sequence[str],
        snapshot_id: str,
    ) -> VenueBatch:
        """Collect orderbook and funding snapshots for all requested symbols."""
