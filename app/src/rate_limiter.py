"""Sliding window in-memory rate limiter for API endpoints."""

import time
from collections import defaultdict
from threading import Lock


class RateLimiter:
    """Sliding window rate limiter."""

    def __init__(self, max_requests: int, window_seconds: int):
        """Initialize rate limiter with max requests per window.
        
        Args:
            max_requests: Maximum allowed requests per window
            window_seconds: Time window in seconds
        """
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._requests: dict[str, list[float]] = defaultdict(list)
        self._lock = Lock()

    def is_allowed(self, key: str) -> tuple[bool, int]:
        """Check if request is allowed for the given key.
        
        Args:
            key: Unique identifier (e.g., "ip:path" combination)
            
        Returns:
            Tuple of (allowed: bool, retry_after: int seconds)
        """
        now = time.time()
        window_start = now - self.window_seconds
        
        with self._lock:
            # Remove expired entries
            self._requests[key] = [
                t for t in self._requests[key] if t > window_start
            ]
            
            if len(self._requests[key]) >= self.max_requests:
                # Calculate retry_after from oldest request in window
                oldest = min(self._requests[key])
                retry_after = int(oldest + self.window_seconds - now) + 1
                return (False, retry_after)
            
            self._requests[key].append(now)
            return (True, 0)

    def cleanup(self):
        """Remove expired windows for all keys."""
        now = time.time()
        window_start = now - self.window_seconds
        
        with self._lock:
            for key in list(self._requests.keys()):
                self._requests[key] = [
                    t for t in self._requests[key] if t > window_start
                ]
                if not self._requests[key]:
                    del self._requests[key]