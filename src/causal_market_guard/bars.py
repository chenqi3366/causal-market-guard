"""Causal time-series filtering and intraday bar stripping."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import math
from typing import Iterable


class LookAheadLeakError(ValueError):
    """Raised when a time series contains bars newer than the causal cutoff."""


def parse_date(value: date | datetime | str) -> date:
    """Normalize a date, datetime, or YYYY-MM-DD string into a date."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value.strip()[:10])
    raise TypeError(f"Unsupported date value: {value!r}")


@dataclass(frozen=True)
class DailyBar:
    """Minimal immutable daily OHLCV observation."""

    trade_date: date
    close: float
    open: float | None = None
    high: float | None = None
    low: float | None = None
    volume: float | None = None
    source: str = ""

    def __post_init__(self) -> None:
        normalized = parse_date(self.trade_date)
        object.__setattr__(self, "trade_date", normalized)
        if not math.isfinite(self.close):
            raise ValueError(f"Non-finite close price on {normalized}: {self.close!r}")


def _dedupe_sorted(bars: Iterable[DailyBar]) -> list[DailyBar]:
    """Deduplicate by trade_date (keeping the last entry) and sort ascending."""
    by_date: dict[date, DailyBar] = {}
    for bar in bars:
        by_date[bar.trade_date] = bar
    return [by_date[d] for d in sorted(by_date)]


def strip_intraday_bar(
    bars: Iterable[DailyBar],
    *,
    now: datetime,
    market_close: time = time(15, 0),
    buffer_minutes: int = 10,
) -> tuple[list[DailyBar], int]:
    """Strip unclosed same-day bars before market close + buffer, and any future bars.

    Args:
        bars: Raw daily bars from an upstream provider.
        now: Current wall-clock datetime in the market's local timezone.
        market_close: Official market close time of day.
        buffer_minutes: Extra minutes after close before today's bar is trusted.

    Returns:
        (cleaned_bars, stripped_count)
    """
    if buffer_minutes < 0:
        raise ValueError("buffer_minutes must be non-negative")

    ordered = _dedupe_sorted(bars)
    close_dt = datetime.combine(now.date(), market_close, tzinfo=now.tzinfo)
    safe_close_dt = close_dt + timedelta(minutes=buffer_minutes)
    today = now.date()

    cleaned: list[DailyBar] = []
    stripped = 0
    for bar in ordered:
        if bar.trade_date > today:
            stripped += 1
            continue
        if bar.trade_date == today and now < safe_close_dt:
            stripped += 1
            continue
        cleaned.append(bar)
    return cleaned, stripped


def assert_no_lookahead(
    bars: Iterable[DailyBar],
    *,
    as_of: date | datetime | str,
) -> list[DailyBar]:
    """Verify every bar satisfies trade_date <= as_of and return sorted bars."""
    cutoff = parse_date(as_of)
    ordered = _dedupe_sorted(bars)
    future = [b.trade_date.isoformat() for b in ordered if b.trade_date > cutoff]
    if future:
        raise LookAheadLeakError(
            f"Found {len(future)} future bar(s) after causal cutoff {cutoff.isoformat()}: "
            f"{', '.join(future[:5])}"
        )
    return ordered


def causal_window(
    bars: Iterable[DailyBar],
    *,
    as_of: date | datetime | str,
    reject_future: bool = False,
) -> list[DailyBar]:
    """Filter bars strictly to trade_date <= as_of.

    When reject_future=True, raises LookAheadLeakError if any bar exceeds as_of.
    """
    if reject_future:
        return assert_no_lookahead(bars, as_of=as_of)
    cutoff = parse_date(as_of)
    return [b for b in _dedupe_sorted(bars) if b.trade_date <= cutoff]


def align_cross_timezone(
    bars: Iterable[DailyBar],
    *,
    as_of: date | datetime | str,
    lag_days: int = 1,
) -> list[DailyBar]:
    """Apply a strict causal publication lag for overseas or delayed-NAV series.

    A bar dated `trade_date` is only visible on `as_of` if
    `trade_date <= as_of - timedelta(days=lag_days)`.
    """
    if lag_days < 0:
        raise ValueError("lag_days must be non-negative")
    effective_cutoff = parse_date(as_of) - timedelta(days=lag_days)
    return causal_window(bars, as_of=effective_cutoff, reject_future=False)
