import math
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class RateLimit:
    key: str
    max_events: int
    window_seconds: float

    def __post_init__(self) -> None:
        if self.max_events < 1:
            raise ValueError("max_events must be at least 1")
        if self.window_seconds <= 0:
            raise ValueError("window_seconds must be positive")


@dataclass
class _Bucket:
    window_seconds: float
    events: deque[float] = field(default_factory=deque)


class SlidingWindowRateLimiter:
    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
        sweep_interval_seconds: float = 60.0,
    ) -> None:
        if max_keys < 1:
            raise ValueError("max_keys must be at least 1")
        if sweep_interval_seconds <= 0:
            raise ValueError("sweep_interval_seconds must be positive")
        self._clock = clock
        self._max_keys = max_keys
        self._sweep_interval_seconds = sweep_interval_seconds
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()
        self._last_sweep = clock()

    def try_acquire(self, limits: Sequence[RateLimit]) -> int | None:
        with self._lock:
            now = self._clock()
            self._sweep_expired(now)
            retry_after = None
            for limit in limits:
                bucket = self._existing_bucket(limit, now)
                if bucket is not None and len(bucket.events) >= limit.max_events:
                    freeing = bucket.events[len(bucket.events) - limit.max_events]
                    wait = freeing + limit.window_seconds - now
                    retry_after = max(retry_after or 0, math.ceil(wait))
            if retry_after is not None:
                return max(retry_after, 1)
            for limit in limits:
                self._bucket(limit, now).events.append(now)
            return None

    def clear(self, key: str) -> None:
        with self._lock:
            self._buckets.pop(key, None)

    def _sweep_expired(self, now: float) -> None:
        if now - self._last_sweep < self._sweep_interval_seconds:
            return
        self._last_sweep = now
        expired = []
        for key, bucket in self._buckets.items():
            cutoff = now - bucket.window_seconds
            while bucket.events and bucket.events[0] <= cutoff:
                bucket.events.popleft()
            if not bucket.events:
                expired.append(key)
        for key in expired:
            del self._buckets[key]

    def _existing_bucket(self, limit: RateLimit, now: float) -> _Bucket | None:
        bucket = self._buckets.get(limit.key)
        if bucket is None:
            return None
        bucket.window_seconds = limit.window_seconds
        cutoff = now - limit.window_seconds
        while bucket.events and bucket.events[0] <= cutoff:
            bucket.events.popleft()
        return bucket

    def _bucket(self, limit: RateLimit, now: float) -> _Bucket:
        bucket = self._existing_bucket(limit, now)
        if bucket is None:
            self._make_room(now)
            bucket = _Bucket(window_seconds=limit.window_seconds)
            self._buckets[limit.key] = bucket
        return bucket

    def _make_room(self, now: float) -> None:
        if len(self._buckets) < self._max_keys:
            return
        expired = [
            key
            for key, bucket in self._buckets.items()
            if not bucket.events or bucket.events[-1] <= now - bucket.window_seconds
        ]
        for key in expired:
            del self._buckets[key]
        while len(self._buckets) >= self._max_keys:
            oldest = min(
                self._buckets,
                key=lambda key: self._buckets[key].events[-1]
                if self._buckets[key].events
                else float("-inf"),
            )
            del self._buckets[oldest]
