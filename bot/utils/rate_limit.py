"""Simple in-memory rate limiter.

Per-user, per-action throttle. Not persistent — bot restart wipes state.
That's fine for our use case (anti-spam, not security).
"""
import time
from collections import defaultdict


class RateLimiter:
    def __init__(self):
        # key: (user_id, action) -> last_call_timestamp
        self._last_call: dict[tuple[int, str], float] = defaultdict(float)

    def check(self, user_id: int, action: str, cooldown_seconds: float) -> tuple[bool, float]:
        """Return (allowed, seconds_until_next_allowed_call).

        If allowed, the caller should record the action via record().
        We split check/record so we can avoid recording on failure.
        """
        key = (user_id, action)
        now = time.time()
        elapsed = now - self._last_call[key]
        if elapsed >= cooldown_seconds:
            return True, 0.0
        return False, cooldown_seconds - elapsed

    def record(self, user_id: int, action: str) -> None:
        self._last_call[(user_id, action)] = time.time()


limiter = RateLimiter()
