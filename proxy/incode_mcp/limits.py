"""Ограничение числа вызовов: скользящее окно (по умолчанию минута) на каждого вызывающего."""
from __future__ import annotations

import math
import time
from collections import defaultdict, deque
from collections.abc import Callable

WINDOW_SECONDS = 60.0
MAX_KEYS = 10_000  # больше: забываем тех, кто давно не обращался


class RateLimiter:
    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic, window: float = WINDOW_SECONDS) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._calls: dict[str, deque[float]] = defaultdict(deque)

    def acquire(self, key: str) -> int:
        """0, если вызов разрешён; иначе через сколько секунд повторить. Отклонённый вызов в счёт не идёт."""
        if self._limit <= 0:
            return 0
        now = self._clock()
        if len(self._calls) > MAX_KEYS:
            for old in [name for name, seen in self._calls.items() if not seen or now - seen[-1] >= self._window]:
                del self._calls[old]
        calls = self._calls[key]
        while calls and now - calls[0] >= self._window:
            calls.popleft()
        if len(calls) >= self._limit:
            return max(1, math.ceil(self._window - (now - calls[0])))
        calls.append(now)
        return 0

    def forget(self, key: str) -> None:
        self._calls.pop(key, None)
