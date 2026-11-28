"""Lightweight per-IP rate limiting for public, unauthenticated endpoints.

Uses an in-memory fixed window, which is enough for a single-instance
deployment. A horizontally scaled setup would need shared storage (e.g. Redis)
or rate limiting at the reverse proxy in front of the gateway.
"""

import time
import hashlib
import ipaddress
from threading import Lock

from fastapi import HTTPException, Request, status

from .config import get_settings


def client_ip(request: Request) -> str:
    """Best-effort client address.

    The gateway forwards the caller in ``X-Forwarded-For``; the left-most entry
    is the originating client. It is only as trustworthy as the proxy chain, so
    treat it as a throttling hint, not an identity.
    """
    peer = request.client.host if request.client else "unknown"
    try:
        peer_address = ipaddress.ip_address(peer)
        trusted = any(
            peer_address in ipaddress.ip_network(item.strip(), strict=False)
            for item in get_settings().trusted_proxy_cidrs.split(",")
            if item.strip()
        )
    except ValueError:
        trusted = False
    forwarded = request.headers.get("x-forwarded-for") if trusted else None
    if forwarded:
        candidate = forwarded.split(",")[0].strip()
        try:
            return str(ipaddress.ip_address(candidate))
        except ValueError:
            pass
    return peer


class RateLimiter:
    """FastAPI dependency that allows ``times`` requests per ``seconds`` per IP."""

    def __init__(self, times: int, seconds: int, *, name: str) -> None:
        self.times = times
        self.seconds = seconds
        self.name = name
        self._hits: dict[str, tuple[int, float]] = {}
        self._lock = Lock()

    def _register(self, identifier: str) -> tuple[int, float]:
        now = time.monotonic()
        with self._lock:
            count, window_start = self._hits.get(identifier, (0, now))
            if now - window_start >= self.seconds:
                count, window_start = 0, now
            count += 1
            self._hits[identifier] = (count, window_start)
            # Bound memory: drop windows that have already expired.
            if len(self._hits) > 10_000:
                self._hits = {k: v for k, v in self._hits.items() if now - v[1] < self.seconds}
        return count, window_start

    def __call__(self, request: Request) -> None:
        if not get_settings().rate_limit_enabled:
            return
        count, window_start = self._register(f"{self.name}:{client_ip(request)}")
        if count > self.times:
            retry_after = max(1, int(self.seconds - (time.monotonic() - window_start)))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please slow down and try again.",
                headers={"Retry-After": str(retry_after)},
            )


# Shared limiters. Credential endpoints are strict (brute-force defense); the
# widget message endpoint is throttled because each call spends LLM tokens.
login_rate_limit = RateLimiter(10, 60, name="login")
widget_rate_limit = RateLimiter(30, 60, name="widget")
stationery_public_rate_limit = RateLimiter(30, 60, name="stationery-public")
stationery_public_image_rate_limit = RateLimiter(6, 300, name="stationery-public-image")
# The Meta webhook is authenticated by its HMAC signature; this generous limit
# only guards against floods of unsigned traffic.
whatsapp_cloud_webhook_rate_limit = RateLimiter(300, 60, name="whatsapp-cloud-webhook")

portal_verification_rate_limit = RateLimiter(20, 60, name="portal-verification")


class LoginFailureLimiter:
    """Temporary account+IP throttle without storing the email address."""

    def __init__(self, failures: int = 5, seconds: int = 300) -> None:
        self.failures = failures
        self.seconds = seconds
        self._hits: dict[str, tuple[int, float]] = {}
        self._lock = Lock()

    def key(self, request: Request, email: str) -> str:
        account = hashlib.sha256(email.strip().casefold().encode()).hexdigest()
        return f"{client_ip(request)}:{account}"

    def assert_allowed(self, key: str) -> None:
        if not get_settings().rate_limit_enabled:
            return
        now = time.monotonic()
        with self._lock:
            count, started = self._hits.get(key, (0, now))
            if now - started >= self.seconds:
                self._hits.pop(key, None)
                return
        if count >= self.failures:
            retry_after = max(1, int(self.seconds - (now - started)))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many failed sign-in attempts. Try again later.",
                headers={"Retry-After": str(retry_after)},
            )

    def failure(self, key: str) -> None:
        if not get_settings().rate_limit_enabled:
            return
        now = time.monotonic()
        with self._lock:
            count, started = self._hits.get(key, (0, now))
            if now - started >= self.seconds:
                count, started = 0, now
            self._hits[key] = (count + 1, started)
            if len(self._hits) > 10_000:
                self._hits = {item: value for item, value in self._hits.items() if now - value[1] < self.seconds}

    def success(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


login_failure_limit = LoginFailureLimiter()
