from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import config
from app.ratelimit import LoginFailureLimiter
from app.services.file_validation import require_pdf_signature, verified_image_mime


def test_security_headers_are_added(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert "geolocation=()" in response.headers["permissions-policy"]


def test_cross_site_cookie_mutation_is_rejected(client):
    client.cookies.set("access_token", "not-a-real-session")
    response = client.post(
        "/api/auth/logout",
        headers={"Origin": "https://attacker.example", "Sec-Fetch-Site": "cross-site"},
    )
    assert response.status_code == 403
    assert response.json() == {"detail": "Cross-site request rejected"}


def test_same_origin_cookie_mutation_remains_compatible(client):
    client.cookies.set("access_token", "not-a-real-session")
    response = client.post(
        "/api/auth/logout",
        headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
    )
    assert response.status_code == 204


def test_image_validator_rejects_spoofed_content_type():
    with pytest.raises(HTTPException) as exc:
        verified_image_mime(b"not an image", "image/png", allowed={"image/png"})
    assert exc.value.status_code == 422


def test_image_validator_detects_png():
    data = b"\x89PNG\r\n\x1a\n" + b"payload"
    assert verified_image_mime(data, "image/png", allowed={"image/png"}) == "image/png"


def test_pdf_validator_rejects_filename_only_pdf():
    with pytest.raises(HTTPException) as exc:
        require_pdf_signature(b"not a pdf")
    assert exc.value.status_code == 422


def test_account_ip_failure_limit_is_temporary_and_resettable(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "true")
    config.get_settings.cache_clear()
    limiter = LoginFailureLimiter(failures=2, seconds=60)
    request = SimpleNamespace(client=SimpleNamespace(host="203.0.113.9"), headers={})
    key = limiter.key(request, "Admin@Example.com")
    try:
        limiter.failure(key)
        limiter.failure(key)
        with pytest.raises(HTTPException) as exc:
            limiter.assert_allowed(key)
        assert exc.value.status_code == 429
        assert "Retry-After" in exc.value.headers
        limiter.success(key)
        limiter.assert_allowed(key)
    finally:
        config.get_settings.cache_clear()
