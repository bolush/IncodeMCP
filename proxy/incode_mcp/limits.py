"""Ограничение числа вызовов: скользящее окно в одну минуту на каждого вызывающего."""
from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from collections.abc import Callable

WINDOW_SECONDS = 60.0


class RateLimiter:
    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = per_minute
        self._clock = clock
        self._calls: dict[str, deque[float]] = defaultdict(deque)

    def acquire(self, key: str) -> int:
        """0, если вызов разрешён; иначе через сколько секунд повторить. Отклонённый вызов в счёт не идёт."""
        if self._limit <= 0:
            return 0
        now = self._clock()
        calls = self._calls[key]
        while calls and now - calls[0] >= WINDOW_SECONDS:
            calls.popleft()
        if len(calls) >= self._limit:
            return max(1, math.ceil(WINDOW_SECONDS - (now - calls[0])))
        calls.append(now)
        return 0
