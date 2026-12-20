"""
backend/middleware/rate_limiter.py

Sliding-window in-memory rate limiter middleware.
Default: 60 requests / 60 seconds per IP.
"""

import os
import time
import logging
from collections import defaultdict, deque
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger("RateLimiter")


class RateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, max_requests: int = 60, window_seconds: int = 60):
        super().__init__(app)
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        # {ip: deque of timestamps}
        self._buckets: dict = defaultdict(deque)

    @staticmethod
    def _extract_client_ip(request: Request) -> str:
        xff = request.headers.get("x-forwarded-for")
        if xff:
            first_ip = xff.split(",")[0].strip()
            if first_ip:
                return first_ip
        x_real = request.headers.get("x-real-ip")
        if x_real and x_real.strip():
            return x_real.strip()
        return request.client.host if request.client else "unknown"

    async def dispatch(self, request: Request, call_next):
        # Skip rate limiting for health checks and static paths
        if request.url.path in ("/health", "/", "/docs", "/openapi.json"):
            return await call_next(request)

        # Under pytest monolithic runs, skip rate limiting unless explicitly opted in for limiter tests
        if os.getenv("TESTING") == "1" and request.headers.get("x-enforce-rate-limit") != "1":
            return await call_next(request)

        ip = self._extract_client_ip(request)
        now = time.monotonic()
        bucket = self._buckets[ip]

        # Evict old timestamps outside sliding window
        while bucket and now - bucket[0] > self.window_seconds:
            bucket.popleft()

        if len(bucket) >= self.max_requests:
            logger.warning(f"Rate limit exceeded for IP: {ip}")
            return JSONResponse(
                status_code=429,
                content={
                    "success": False,
                    "error": "Rate limit exceeded. Try again shortly.",
                },
            )

        bucket.append(now)

        # Periodically prune stale empty IP buckets to keep memory bounded
        if len(self._buckets) > 1024:
            stale = [k for k, dq in self._buckets.items() if not dq or now - dq[-1] > self.window_seconds]
            for k in stale:
                self._buckets.pop(k, None)

        return await call_next(request)

