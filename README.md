# causal-market-guard

[![CI](https://github.com/chenqi3366/causal-market-guard/actions/workflows/ci.yml/badge.svg)](https://github.com/chenqi3366/causal-market-guard/actions/workflows/ci.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

Small, zero-dependency Python stdlib guards for unattended market data pipelines. Built to prevent the three silent failure modes that break scheduled quant jobs: partial intraday bars sneaking into daily signals, cross-timezone look-ahead leaks, and dead free data feeds stalling an entire run.

## What it does

- **Pure stdlib**: No `pandas`, `numpy`, or `requests` required; enforced by AST import check in CI.
- **Intraday Bar Stripping (`strip_intraday_bar`)**: Drop unclosed same-day bars when a job runs before `market_close + buffer_minutes`, plus any future-dated bars caused by clock skew.
- **Strict Causal Cutoffs (`causal_window`, `align_cross_timezone`)**: Enforce `trade_date <= as_of` (or `<= as_of - lag_days` for overseas / delayed-NAV series) with optional hard `LookAheadLeakError` assertions.
- **Tiered Stale Gate (`TieredStaleGate`)**: Separate critical series (benchmarks, active holdings -> hard `ABORT` on lag/missing) from watchlist series (unheld candidates -> `WARN` without killing the job).
- **Session Circuit Breaker (`SourceCircuitBreaker`)**: Thread-safe per-source failure counter that trips after `N` consecutive errors and skips dead upstream feeds immediately for the rest of the run.

## Quick Start

```python
from datetime import date, datetime, time
from causal_market_guard import (
    DailyBar,
    SourceCircuitBreaker,
    TieredStaleGate,
    align_cross_timezone,
    strip_intraday_bar,
)

# 1. Strip unclosed intraday bar before 15:10
bars = [DailyBar(date(2026, 12, 4), 101.4), DailyBar(date(2026, 12, 7), 102.9)]
clean, stripped = strip_intraday_bar(
    bars,
    now=datetime(2026, 12, 7, 14, 20),
    market_close=time(15, 0),
    buffer_minutes=10,
)

# 2. Enforce T-1 causal availability for cross-timezone series
overseas = align_cross_timezone(clean, as_of=date(2026, 12, 4), lag_days=1)

# 3. Tiered freshness check: critical lag aborts, watchlist lag only warns
gate = TieredStaleGate(critical_symbols={"BENCH", "HOLD_A"}, max_critical_lag=0)
report = gate.evaluate(
    {"BENCH": date(2026, 12, 4), "HOLD_A": date(2026, 12, 4), "WATCH_Z": date(2026, 12, 1)},
    expected_date=date(2026, 12, 4),
)
assert not report.should_abort

# 4. Skip dead feeds after 2 consecutive failures
breaker = SourceCircuitBreaker(fail_threshold=2)
source, payload = breaker.fetch_with_failover(
    ["primary_feed", "backup_feed"],
    lambda src: fetch_price(src),
)
```

## CLI Self-Check Demo

```bash
pip install -e ".[dev]"
causal-guard --demo
```

## Running Tests

```bash
pytest -v
```

## License

MIT
