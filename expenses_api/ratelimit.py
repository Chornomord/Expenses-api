"""Обмеження частоти запитів для кожного ключа (sliding window).

Для кожного ключа тримаємо в пам'яті час останніх запитів за 60 с.
Якщо їх уже rate_limit — відповідаємо 429 і заголовком Retry-After.
Кожна відповідь містить X-RateLimit-Limit / -Remaining.
"""
import threading
import time
from collections import defaultdict, deque

WINDOW = 60.0
_hits = defaultdict(deque)
_lock = threading.Lock()


def check(key_id: int, limit: int):
    """-> (allowed, remaining, retry_after_seconds)"""
    now = time.monotonic()
    with _lock:
        q = _hits[key_id]
        while q and now - q[0] >= WINDOW:
            q.popleft()
        if len(q) >= limit:
            return False, 0, max(1, int(WINDOW - (now - q[0])) + 1)
        q.append(now)
        return True, limit - len(q), 0
