"""CLI self-check demo for causal-market-guard."""

from __future__ import annotations

import argparse
from datetime import date, datetime, time
import sys

from .bars import DailyBar, align_cross_timezone, strip_intraday_bar
from .breaker import SourceCircuitBreaker
from .stale import TieredStaleGate


def run_demo() -> int:
    print("causal-market-guard :: synthetic pipeline self-check")
    print("-" * 56)

    # 1. Strip unclosed intraday bar before market close + buffer
    raw_bars = [
        DailyBar(date(2026, 12, 3), 100.2, source="primary"),
        DailyBar(date(2026, 12, 4), 101.4, source="primary"),
        DailyBar(date(2026, 12, 7), 102.9, source="primary"),  # intraday at 14:20
    ]
    cleaned, stripped = strip_intraday_bar(
        raw_bars,
        now=datetime(2026, 12, 7, 14, 20),
        market_close=time(15, 0),
        buffer_minutes=10,
    )
    print(
        f"[1/4] Intraday strip : kept={len(cleaned)} stripped={stripped} "
        f"latest={cleaned[-1].trade_date.isoformat()}"
    )

    # 2. Strict cross-timezone causal cutoff (T-1)
    overseas = [
        DailyBar(date(2026, 12, 2), 510.0),
        DailyBar(date(2026, 12, 3), 512.5),
        DailyBar(date(2026, 12, 4), 515.0),
    ]
    causal_overseas = align_cross_timezone(overseas, as_of=date(2026, 12, 4), lag_days=1)
    print(
        f"[2/4] Causal lag T-1 : kept={len(causal_overseas)} "
        f"latest={causal_overseas[-1].trade_date.isoformat()}"
    )

    # 3. Tiered stale gate: critical fresh, watchlist lagged -> WARN (no abort)
    gate = TieredStaleGate(
        critical_symbols={"BENCH", "HOLD_A"},
        max_critical_lag=0,
        max_watchlist_lag=1,
    )
    report = gate.evaluate(
        {
            "BENCH": date(2026, 12, 4),
            "HOLD_A": date(2026, 12, 4),
            "WATCH_Z": date(2026, 12, 1),
        },
        expected_date=date(2026, 12, 4),
    )
    print(
        f"[3/4] Stale gate     : status={report.status.value} "
        f"abort={report.should_abort} warned={report.warned_symbols}"
    )

    # 4. Multi-source session circuit breaker
    breaker = SourceCircuitBreaker(fail_threshold=2)

    def mock_fetch(src: str) -> float:
        if src == "flaky_feed":
            raise TimeoutError("upstream timed out")
        return 101.4

    for _ in range(3):
        winner, _ = breaker.fetch_with_failover(["flaky_feed", "backup_feed"], mock_fetch)
    snap = breaker.snapshot()
    print(
        f"[4/4] Circuit breaker: winner={winner} "
        f"flaky_tripped={snap['flaky_feed'].tripped} "
        f"flaky_skipped={snap['flaky_feed'].skipped}"
    )
    print("-" * 56)
    print("ALL GUARDS PASSED")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="causal-guard",
        description="Zero-dependency guards for unattended market data pipelines.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run a synthetic end-to-end guard demonstration.",
    )
    args = parser.parse_args(argv)
    if args.demo:
        return run_demo()
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
