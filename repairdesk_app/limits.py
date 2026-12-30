"""Keep one device or one card from using up the whole server."""
import threading
import time
from collections import deque
from contextlib import contextmanager


class RateLimiter:
    """Allow a number of calls per key in a sliding window of seconds."""
    def __init__(self, calls, seconds, clock=time.monotonic):
        self.calls, self.seconds, self.clock = calls, seconds, clock
        self.seen = {}
        self.lock = threading.Lock()

    def allow(self, key):
        now = self.clock()
        with self.lock:
            if len(self.seen) > 1000:
                self.seen = {k: times for k, times in self.seen.items() if times[-1] > now - self.seconds}
            times = self.seen.setdefault(key, deque())
            while times and times[0] <= now - self.seconds:
                times.popleft()
            if len(times) >= self.calls:
                return False
            times.append(now)
            return True


class Slots:
    """Limit how many jobs run or wait at once, in total and per key."""
    def __init__(self, total, per_key=1):
        self.total, self.per_key = total, per_key
        self.active = {}
        self.lock = threading.Lock()

    @contextmanager
    def take(self, key):
        """Yield True if there was room, otherwise False."""
        with self.lock:
            free = sum(self.active.values()) < self.total and self.active.get(key, 0) < self.per_key
            if free:
                self.active[key] = self.active.get(key, 0) + 1
        try:
            yield free
        finally:
            if free:
                with self.lock:
                    self.active[key] -= 1
                    if not self.active[key]:
                        del self.active[key]
