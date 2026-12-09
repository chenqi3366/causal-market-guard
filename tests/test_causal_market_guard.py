"""Unit tests for causal-market-guard."""

from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time
from pathlib import Path
import sys

import pytest

from causal_market_guard import (
    AllSourcesFailedError,
    DailyBar,
    LookAheadLeakError,
    SourceCircuitBreaker,
    StaleStatus,
    TieredStaleGate,
    align_cross_timezone,
    assert_no_lookahead,
    business_day_lag,
    causal_window,
    strip_intraday_bar,
)
from causal_market_guard.cli import main as cli_main


def test_pure_stdlib_imports_only() -> None:
    """AST check: every module under src/ must import only Python stdlib or local modules."""
    src_root = Path(__file__).resolve().parents[1] / "src" / "causal_market_guard"
    stdlib = sys.stdlib_module_names
    allowed = stdlib | {"causal_market_guard"}

    py_files = sorted(src_root.rglob("*.py"))
    assert py_files, "Expected source files under src/causal_market_guard"

    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in allowed, f"Disallowed import {top!r} in {path.name}"
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    continue
                assert node.module is not None
                top = node.module.split(".")[0]
                assert top in allowed, f"Disallowed from-import {top!r} in {path.name}"


def test_strip_intraday_bar_before_and_after_close_buffer() -> None:
    bars = [
        DailyBar(date(2026, 12, 4), 100.0),
        DailyBar(date(2026, 12, 7), 101.5),
        DailyBar(date(2026, 12, 8), 103.0),  # future clock-skew bar
    ]

    # 15:05 is inside the 10-minute buffer after 15:00 close -> strip Dec 7 & Dec 8
    cleaned_mid, stripped_mid = strip_intraday_bar(
        bars,
        now=datetime(2026, 12, 7, 15, 5),
        market_close=time(15, 0),
        buffer_minutes=10,
    )
    assert stripped_mid == 2
    assert [b.trade_date for b in cleaned_mid] == [date(2026, 12, 4)]

    # 15:10 is at the safe cutoff -> keep Dec 7, still strip future Dec 8
    cleaned_post, stripped_post = strip_intraday_bar(
        bars,
        now=datetime(2026, 12, 7, 15, 10),
        market_close=time(15, 0),
        buffer_minutes=10,
    )
    assert stripped_post == 1
    assert [b.trade_date for b in cleaned_post] == [date(2026, 12, 4), date(2026, 12, 7)]


def test_causal_window_dedupe_and_reject_future() -> None:
    raw = [
        DailyBar("2026-12-05", 105.0),
        DailyBar("2026-12-03", 100.0),
        DailyBar("2026-12-03", 100.5),  # duplicate date, later value wins
        DailyBar("2026-12-04", 102.0),
    ]

    sliced = causal_window(raw, as_of="2026-12-04")
    assert [(b.trade_date, b.close) for b in sliced] == [
        (date(2026, 12, 3), 100.5),
        (date(2026, 12, 4), 102.0),
    ]

    with pytest.raises(LookAheadLeakError):
        causal_window(raw, as_of=date(2026, 12, 4), reject_future=True)

    verified = assert_no_lookahead(sliced, as_of=date(2026, 12, 4))
    assert len(verified) == 2


def test_align_cross_timezone_lag() -> None:
    overseas = [
        DailyBar(date(2026, 12, 2), 10.0),
        DailyBar(date(2026, 12, 3), 11.0),
        DailyBar(date(2026, 12, 4), 12.0),
    ]
    aligned = align_cross_timezone(overseas, as_of=date(2026, 12, 4), lag_days=1)
    assert [b.trade_date for b in aligned] == [date(2026, 12, 2), date(2026, 12, 3)]


def test_tiered_stale_gate_critical_vs_watchlist_and_holidays() -> None:
    # Friday Dec 4 -> Monday Dec 7 is 1 business day; if Dec 7 is a holiday, lag is 0
    assert business_day_lag(date(2026, 12, 4), date(2026, 12, 7)) == 1
    assert (
        business_day_lag(
            date(2026, 12, 4),
            date(2026, 12, 7),
            holidays=[date(2026, 12, 7)],
        )
        == 0
    )

    gate = TieredStaleGate(
        critical_symbols={"BENCH", "HOLD_A"},
        max_critical_lag=0,
        max_watchlist_lag=1,
    )

    # Watchlist stale only -> WARN, does NOT abort
    warn_report = gate.evaluate(
        {
            "BENCH": date(2026, 12, 4),
            "HOLD_A": date(2026, 12, 4),
            "WATCH_Z": date(2026, 12, 1),
        },
        expected_date=date(2026, 12, 4),
    )
    assert warn_report.status == StaleStatus.WARN
    assert not warn_report.should_abort
    assert warn_report.warned_symbols == ["WATCH_Z"]
    assert warn_report.aborted_symbols == []

    # Dynamic extra_critical holding stale or missing -> ABORT
    abort_report = gate.evaluate(
        {
            "BENCH": date(2026, 12, 4),
            "HOLD_A": date(2026, 12, 3),
        },
        expected_date=date(2026, 12, 4),
        extra_critical={"NEW_HOLD_B"},
    )
    assert abort_report.status == StaleStatus.ABORT
    assert abort_report.should_abort
    assert set(abort_report.aborted_symbols) == {"HOLD_A", "NEW_HOLD_B"}


def test_circuit_breaker_trips_and_skips_dead_source() -> None:
    breaker = SourceCircuitBreaker(fail_threshold=2)
    calls: list[str] = []

    def fetcher(src: str) -> str:
        calls.append(src)
        if src == "dead":
            raise ConnectionError("reset by peer")
        return "ok"

    # First 2 calls try "dead", trip it, and fail over to "backup"
    for _ in range(4):
        winner, val = breaker.fetch_with_failover(["dead", "backup"], fetcher)
        assert winner == "backup"
        assert val == "ok"

    snap = breaker.snapshot()
    assert snap["dead"].attempts == 2
    assert snap["dead"].tripped is True
    assert snap["dead"].skipped == 2
    assert snap["backup"].successes == 4
    assert calls.count("dead") == 2


def test_circuit_breaker_all_failed_and_thread_safety() -> None:
    breaker = SourceCircuitBreaker(fail_threshold=3)

    with pytest.raises(AllSourcesFailedError) as exc_info:
        breaker.fetch_with_failover(
            ["s1", "s2"],
            lambda s: (_ for _ in ()).throw(RuntimeError(f"{s} down")),
        )
    assert set(exc_info.value.errors.keys()) == {"s1", "s2"}

    # Concurrent calls against shared breaker must stay consistent
    concurrent_breaker = SourceCircuitBreaker(fail_threshold=2)

    def worker(idx: int) -> str:
        src, _ = concurrent_breaker.fetch_with_failover(
            ["bad", "good"],
            lambda s: (_ for _ in ()).throw(TimeoutError()) if s == "bad" else idx,
        )
        return src

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(worker, range(12)))

    assert all(r == "good" for r in results)
    snap = concurrent_breaker.snapshot()
    assert snap["good"].successes == 12
    assert snap["bad"].tripped is True


def test_cli_demo_runs_cleanly(capsys: pytest.CaptureFixture[str]) -> None:
    rc = cli_main(["--demo"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "ALL GUARDS PASSED" in out
    assert "Circuit breaker" in out
