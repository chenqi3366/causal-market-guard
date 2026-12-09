"""Zero-dependency stdlib guards for unattended market data pipelines."""

from .bars import (
    DailyBar,
    LookAheadLeakError,
    align_cross_timezone,
    assert_no_lookahead,
    causal_window,
    parse_date,
    strip_intraday_bar,
)
from .breaker import AllSourcesFailedError, SourceCircuitBreaker, SourceStats
from .stale import (
    SeriesCheckResult,
    StaleGateReport,
    StaleStatus,
    TieredStaleGate,
    business_day_lag,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "AllSourcesFailedError",
    "DailyBar",
    "LookAheadLeakError",
    "SeriesCheckResult",
    "SourceCircuitBreaker",
    "SourceStats",
    "StaleGateReport",
    "StaleStatus",
    "TieredStaleGate",
    "align_cross_timezone",
    "assert_no_lookahead",
    "business_day_lag",
    "causal_window",
    "parse_date",
    "strip_intraday_bar",
]
