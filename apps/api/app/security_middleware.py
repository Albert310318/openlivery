"""HTTP security controls compatible with the existing same-origin UI."""

from urllib.parse import urlparse

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from .config import get_settings


SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}
SESSION_COOKIES = {"access_token", "portal_access_token", "portal_verification_token"}


def _origin_allowed(request: Request, origin: str) -> bool:
    parsed = urlparse(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return False
    if origin.rstrip("/") == get_settings().frontend_url.rstrip("/"):
        return True
    # Preserves same-origin custom portals. Browser JavaScript cannot forge the
    # Host header, unlike X-Forwarded-* headers received by a directly exposed API.
    return parsed.netloc.casefold() == request.headers.get("host", "").casefold()


class SecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        has_session = any(name in request.cookies for name in SESSION_COOKIES)
        if has_session and request.method.upper() not in SAFE_METHODS:
            fetch_site = request.headers.get("sec-fetch-site", "").casefold()
            origin = request.headers.get("origin")
            if fetch_site == "cross-site" or (origin and not _origin_allowed(request, origin)):
                return JSONResponse(status_code=403, content={"detail": "Cross-site request rejected"})

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

