"""Thread-safe session circuit breaker for multi-source data fetching."""

from __future__ import annotations

from dataclasses import dataclass
import threading
from typing import Callable, Sequence, TypeVar

T = TypeVar("T")


class AllSourcesFailedError(RuntimeError):
    """Raised when every configured source either fails or is already tripped."""

    def __init__(self, errors: dict[str, Exception], skipped: list[str]) -> None:
        self.errors = errors
        self.skipped = skipped
        parts: list[str] = []
        for src, exc in errors.items():
            parts.append(f"{src}: {type(exc).__name__}({exc})")
        for src in skipped:
            parts.append(f"{src}: skipped(circuit_open)")
        super().__init__("All data sources failed: " + "; ".join(parts))


@dataclass
class SourceStats:
    name: str
    attempts: int = 0
    successes: int = 0
    failures: int = 0
    consecutive_failures: int = 0
    tripped: bool = False
    skipped: int = 0


class SourceCircuitBreaker:
    """Session-scoped circuit breaker that stops retrying dead upstream feeds.

    After `fail_threshold` consecutive failures on a given source, further calls
    in the same run skip that source immediately and fail over to backups.
    """

    def __init__(self, *, fail_threshold: int = 2) -> None:
        if fail_threshold < 1:
            raise ValueError("fail_threshold must be >= 1")
        self.fail_threshold = fail_threshold
        self._lock = threading.Lock()
        self._stats: dict[str, SourceStats] = {}

    def _entry(self, source: str) -> SourceStats:
        stats = self._stats.get(source)
        if stats is None:
            stats = SourceStats(name=source)
            self._stats[source] = stats
        return stats

    def is_open(self, source: str) -> bool:
        with self._lock:
            return self._entry(source).tripped

    def record_success(self, source: str) -> None:
        with self._lock:
            s = self._entry(source)
            s.attempts += 1
            s.successes += 1
            s.consecutive_failures = 0
            s.tripped = False

    def record_failure(self, source: str) -> bool:
        """Record a failure and return True if the source is now tripped."""
        with self._lock:
            s = self._entry(source)
            s.attempts += 1
            s.failures += 1
            s.consecutive_failures += 1
            if s.consecutive_failures >= self.fail_threshold:
                s.tripped = True
            return s.tripped

    def record_skip(self, source: str) -> None:
        with self._lock:
            self._entry(source).skipped += 1

    def reset(self, source: str | None = None) -> None:
        with self._lock:
            if source is None:
                self._stats.clear()
            else:
                self._stats.pop(source, None)

    def snapshot(self) -> dict[str, SourceStats]:
        with self._lock:
            return {
                name: SourceStats(
                    name=s.name,
                    attempts=s.attempts,
                    successes=s.successes,
                    failures=s.failures,
                    consecutive_failures=s.consecutive_failures,
                    tripped=s.tripped,
                    skipped=s.skipped,
                )
                for name, s in self._stats.items()
            }

    def fetch_with_failover(
        self,
        sources: Sequence[str],
        fetcher: Callable[[str], T],
    ) -> tuple[str, T]:
        """Try sources in order, skipping tripped ones until one succeeds."""
        if not sources:
            raise ValueError("At least one source name must be provided")

        errors: dict[str, Exception] = {}
        skipped: list[str] = []

        for source in sources:
            if self.is_open(source):
                self.record_skip(source)
                skipped.append(source)
                continue
            try:
                result = fetcher(source)
            except Exception as exc:  # noqa: BLE001
                self.record_failure(source)
                errors[source] = exc
                continue
            self.record_success(source)
            return source, result

        raise AllSourcesFailedError(errors=errors, skipped=skipped)
