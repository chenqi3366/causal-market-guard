"""Tiered data-freshness gate separating critical holdings from watchlist series."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum
from typing import Iterable, Mapping

from .bars import parse_date


class StaleStatus(str, Enum):
    OK = "OK"
    WARN = "WARN"
    ABORT = "ABORT"


@dataclass(frozen=True)
class SeriesCheckResult:
    symbol: str
    tier: str  # "critical" or "watchlist"
    latest_date: date | None
    expected_date: date
    lag_days: int | None
    status: StaleStatus
    reason: str


@dataclass(frozen=True)
class StaleGateReport:
    expected_date: date
    status: StaleStatus
    results: tuple[SeriesCheckResult, ...]

    @property
    def should_abort(self) -> bool:
        return self.status == StaleStatus.ABORT

    @property
    def aborted_symbols(self) -> list[str]:
        return [r.symbol for r in self.results if r.status == StaleStatus.ABORT]

    @property
    def warned_symbols(self) -> list[str]:
        return [r.symbol for r in self.results if r.status == StaleStatus.WARN]

    @property
    def ok_symbols(self) -> list[str]:
        return [r.symbol for r in self.results if r.status == StaleStatus.OK]

    def to_dict(self) -> dict[str, object]:
        return {
            "expected_date": self.expected_date.isoformat(),
            "status": self.status.value,
            "should_abort": self.should_abort,
            "aborted_symbols": self.aborted_symbols,
            "warned_symbols": self.warned_symbols,
            "ok_symbols": self.ok_symbols,
            "results": [
                {
                    "symbol": r.symbol,
                    "tier": r.tier,
                    "latest_date": r.latest_date.isoformat() if r.latest_date else None,
                    "lag_days": r.lag_days,
                    "status": r.status.value,
                    "reason": r.reason,
                }
                for r in self.results
            ],
        }


def business_day_lag(
    latest: date | datetime | str,
    expected: date | datetime | str,
    *,
    holidays: Iterable[date | datetime | str] = (),
) -> int:
    """Count missing business days strictly after `latest` up to `expected`."""
    latest_d = parse_date(latest)
    expected_d = parse_date(expected)
    if latest_d >= expected_d:
        return 0
    holiday_set = {parse_date(h) for h in holidays}
    lag = 0
    cursor = latest_d + timedelta(days=1)
    while cursor <= expected_d:
        if cursor.weekday() < 5 and cursor not in holiday_set:
            lag += 1
        cursor += timedelta(days=1)
    return lag


class TieredStaleGate:
    """Evaluate series freshness without letting non-critical lag abort a pipeline.

    - Critical series (benchmarks, active/target holdings): missing or stale >
      `max_critical_lag` escalates the report to `ABORT`.
    - Watchlist series (unheld candidates, reference feeds): missing or stale >
      `max_watchlist_lag` records `WARN` so the main job can finish cleanly.
    """

    def __init__(
        self,
        *,
        critical_symbols: Iterable[str] = (),
        max_critical_lag: int = 0,
        max_watchlist_lag: int = 2,
        holidays: Iterable[date | datetime | str] = (),
    ) -> None:
        if max_critical_lag < 0 or max_watchlist_lag < 0:
            raise ValueError("Lag thresholds must be non-negative")
        self.critical_symbols = frozenset(critical_symbols)
        self.max_critical_lag = max_critical_lag
        self.max_watchlist_lag = max_watchlist_lag
        self.holidays = frozenset(parse_date(h) for h in holidays)

    def evaluate(
        self,
        latest_dates: Mapping[str, date | datetime | str | None],
        *,
        expected_date: date | datetime | str,
        extra_critical: Iterable[str] = (),
    ) -> StaleGateReport:
        expected = parse_date(expected_date)
        critical = self.critical_symbols | frozenset(extra_critical)
        all_symbols = sorted(set(latest_dates.keys()) | critical)

        results: list[SeriesCheckResult] = []
        overall = StaleStatus.OK

        for symbol in all_symbols:
            is_critical = symbol in critical
            tier = "critical" if is_critical else "watchlist"
            raw_latest = latest_dates.get(symbol)

            if raw_latest is None:
                status = StaleStatus.ABORT if is_critical else StaleStatus.WARN
                reason = f"missing {tier} series"
                results.append(
                    SeriesCheckResult(
                        symbol=symbol,
                        tier=tier,
                        latest_date=None,
                        expected_date=expected,
                        lag_days=None,
                        status=status,
                        reason=reason,
                    )
                )
            else:
                latest_d = parse_date(raw_latest)
                lag = business_day_lag(latest_d, expected, holidays=self.holidays)
                threshold = self.max_critical_lag if is_critical else self.max_watchlist_lag
                if lag > threshold:
                    status = StaleStatus.ABORT if is_critical else StaleStatus.WARN
                    reason = f"lag {lag}d exceeds {tier} threshold {threshold}d"
                else:
                    status = StaleStatus.OK
                    reason = "fresh"
                results.append(
                    SeriesCheckResult(
                        symbol=symbol,
                        tier=tier,
                        latest_date=latest_d,
                        expected_date=expected,
                        lag_days=lag,
                        status=status,
                        reason=reason,
                    )
                )

            if status == StaleStatus.ABORT:
                overall = StaleStatus.ABORT
            elif status == StaleStatus.WARN and overall == StaleStatus.OK:
                overall = StaleStatus.WARN

        return StaleGateReport(
            expected_date=expected,
            status=overall,
            results=tuple(results),
        )
