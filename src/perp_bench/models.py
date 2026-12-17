"""Normalized data models for orderbook and funding snapshots."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class OrderbookLevel:
    """Single price/size level in an L2 orderbook."""

    price: float
    size: float


@dataclass(frozen=True, slots=True)
class OrderbookSnapshot:
    """Normalized L2 orderbook snapshot for one venue and symbol."""

    snapshot_id: str
    collected_at_utc: datetime
    exchange_ts_ms: int
    venue: str
    symbol: str
    native_symbol: str
    bids: list[OrderbookLevel]
    asks: list[OrderbookLevel]
    latency_ms: float
    data_source: str = "mainnet"


@dataclass(frozen=True, slots=True)
class FundingSnapshot:
    """Normalized funding rate and market context snapshot."""

    snapshot_id: str
    collected_at_utc: datetime
    venue: str
    symbol: str
    native_symbol: str
    funding_rate: float
    funding_interval_hours: int
    mark_price: float | None
    index_price: float | None
    open_interest: float | None
    volume_24h_usd: float | None
    next_funding_time_ms: int | None
    data_source: str = "mainnet"


@dataclass(slots=True)
class VenueBatch:
    """Combined collection output for one venue in a single polling round."""

    venue: str
    orderbooks: list[OrderbookSnapshot] = field(default_factory=list)
    funding: list[FundingSnapshot] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
