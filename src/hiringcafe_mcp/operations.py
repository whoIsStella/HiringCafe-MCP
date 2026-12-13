"""Process-local limits and aggregate diagnostics. No user-controlled labels."""

from __future__ import annotations

import logging
from collections import Counter, deque
from collections.abc import Callable
from math import ceil
from threading import Lock
from time import monotonic

logger = logging.getLogger(__name__)


class Bucket:
    """One principal per local process. No IP, token or search history is stored."""

    def __init__(self, burst: int, per_second: float, clock: Callable[[], float] = monotonic):
        self.burst = burst
        self.rate = per_second
        self.clock = clock
        self.lock = Lock()
        self.available = float(burst)
        self.last = clock()
        self.paused_until = 0.0

    def pause(self, seconds: int) -> None:
        with self.lock:
            self.paused_until = max(self.paused_until, self.clock() + seconds)

    def delay(self) -> int:
        """Consume one token or return the number of seconds before a retry."""
        with self.lock:
            now = self.clock()
            if self.paused_until > now:
                return ceil(self.paused_until - now)
            self.available = min(self.burst, self.available + (now - self.last) * self.rate)
            self.last = now
            if self.available < 1:
                return ceil((1 - self.available) / self.rate)
            self.available -= 1
            return 0


class Metrics:
    def __init__(self) -> None:
        self.lock = Lock()
        self.counts: Counter[str] = Counter()
        self.times: deque[float] = deque(maxlen=256)
        self.streak = 0

    def add(self, event: str) -> None:
        with self.lock:
            self.counts[event] += 1

    def upstream(self, failed: bool) -> None:
        with self.lock:
            self.counts["upstream_reads"] += 1
            self.counts["upstream_failures"] += int(failed)
            self.streak = self.streak + 1 if failed else 0
            alert = self.streak == 3
        if alert:
            logger.warning(
                "Three consecutive HiringCafe reads failed. Check upstream availability."
            )

    def elapsed(self, start: float, failed: bool) -> None:
        with self.lock:
            self.times.append((monotonic() - start) * 1000)
            self.counts["reads"] += 1
            self.counts["failed_reads"] += int(failed)

    def snapshot(self) -> dict:
        with self.lock:
            samples = sorted(self.times)
            hits = self.counts["cache_hits"]
            lookups = hits + self.counts["cache_misses"]
            return {
                "counts": dict(self.counts),
                "cache_hit_ratio": round(hits / lookups, 4) if lookups else None,
                "consecutive_upstream_failures": self.streak,
                "latency_samples": len(samples),
                "p95_ms": round(samples[ceil(len(samples) * 0.95) - 1], 2) if samples else None,
            }


metrics = Metrics()
