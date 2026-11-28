from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse
from uuid import UUID

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models import Client, User
from app.models import now_utc
from app.models_marketing import MarketingSocialConnection, MarketingSocialDestination
from app.security import decrypt_secret, encrypt_secret
from app.services.marketing_publisher import _instagram_token_for_publish
from app.services.social_providers import (
    SocialProviderError,
    _graph_base,
    discover_instagram_destination,
    discover_meta_destinations,
    exchange_instagram_long_lived_token,
    exchange_oauth_code,
    oauth_authorization_url,
    publish_facebook_photo,
    publish_instagram_photo,
    publish_tiktok_photo,
    refresh_instagram_long_lived_token,
)
from conftest import TestingSession


def own_client_id(client):
    response = client.get("/api/clients/current")
    assert response.status_code == 200
    return response.json()["id"]


def test_networks_fail_closed_without_credentials_and_never_return_tokens(authenticated_client):
    client_id = own_client_id(authenticated_client)
    response = authenticated_client.get(f"/api/marketing/networks?client_id={client_id}")
    assert response.status_code == 200
    assert {item["status"] for item in response.json()} == {"not_configured"}
    assert all(item["configured"] is False for item in response.json())
    assert "access_token" not in response.text
    assert authenticated_client.post(f"/api/marketing/networks/facebook/connect?client_id={client_id}").status_code == 503


def test_tiktok_web_oauth_uses_minimum_scope_and_no_desktop_pkce(authenticated_client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "tiktok_client_key", "test-key")
    monkeypatch.setattr(settings, "tiktok_client_secret", "server-only-secret")
    monkeypatch.setattr(settings, "tiktok_redirect_uri", "https://test.example/api/marketing/oauth/callback")
    monkeypatch.setattr(settings, "tiktok_content_posting_mode", "disabled")
    client_id = own_client_id(authenticated_client)
    response = authenticated_client.post(f"/api/marketing/networks/tiktok/connect?client_id={client_id}")
    assert response.status_code == 200
    query = parse_qs(urlparse(response.json()["authorization_url"]).query)
    assert query["scope"] == ["user.info.basic"]
    assert "code_challenge" not in query
    assert query["redirect_uri"] == ["https://test.example/api/marketing/oauth/callback"]


def test_instagram_login_uses_independent_credentials_and_business_scopes(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "instagram_client_id", "instagram-app")
    monkeypatch.setattr(settings, "environment", "staging")
    monkeypatch.setattr(settings, "frontend_url", "https://test.example")
    monkeypatch.setattr(settings, "instagram_redirect_uri", "https://test.example/api/marketing/oauth/callback")
    url = oauth_authorization_url("instagram", "csrf-state", settings=settings)
    query = parse_qs(urlparse(url).query)
    assert urlparse(url).netloc == "www.instagram.com"
    assert query["client_id"] == ["instagram-app"]
    assert query["state"] == ["csrf-state"]
    assert query["redirect_uri"] == ["https://test.example/api/marketing/oauth/callback"]
    assert set(query["scope"][0].split(",")) == {
        "instagram_business_basic", "instagram_business_content_publish",
    }
    assert query["enable_fb_login"] == ["0"]
    assert "force_authentication" not in query
    assert "pages_show_list" not in query["scope"][0]


@pytest.mark.anyio
async def test_instagram_login_exchanges_code_server_side(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "instagram_client_id", "instagram-app")
    monkeypatch.setattr(settings, "instagram_client_secret", "server-secret")
    monkeypatch.setattr(settings, "instagram_redirect_uri", "https://test.example/api/marketing/oauth/callback")

    def handler(request: httpx.Request):
        if request.url.host == "api.instagram.com":
            assert request.method == "POST"
            form = dict(item.split("=", 1) for item in request.content.decode().split("&"))
            assert form["client_id"] == "instagram-app"
            assert form["client_secret"] == "server-secret"
            assert form["code"] == "authorization-code"
            return httpx.Response(200, json={"access_token": "ig-short", "user_id": "ig-1"})
        assert request.method == "GET"
        assert request.url.path == "/access_token"
        assert request.url.params["grant_type"] == "ig_exchange_token"
        assert request.url.params["client_secret"] == "server-secret"
        assert request.url.params["access_token"] == "ig-short"
        return httpx.Response(200, json={"access_token": "ig-long", "expires_in": 5184000})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        token = await exchange_oauth_code("instagram", "authorization-code", None, http, settings)
    assert token == {"access_token": "ig-long", "expires_in": 5184000, "user_id": "ig-1"}


@pytest.mark.anyio
async def test_instagram_long_lived_exchange_and_refresh_validate_expiry(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "instagram_client_secret", "server-secret")
    monkeypatch.setattr(settings, "instagram_api_base_url", "https://graph.instagram.com")
    calls = []

    def handler(request: httpx.Request):
        calls.append(request.url.path)
        assert request.method == "GET"
        assert request.url.params["access_token"] in {"short-token", "long-token"}
        if request.url.path == "/access_token":
            assert request.url.params["grant_type"] == "ig_exchange_token"
            assert request.url.params["client_secret"] == "server-secret"
            return httpx.Response(200, json={"access_token": "long-token", "expires_in": 5184000})
        assert request.url.path == "/refresh_access_token"
        assert request.url.params["grant_type"] == "ig_refresh_token"
        assert "client_secret" not in request.url.params
        return httpx.Response(200, json={"access_token": "renewed-token", "expires_in": 5184000})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        exchanged = await exchange_instagram_long_lived_token("short-token", http, settings)
        refreshed = await refresh_instagram_long_lived_token("long-token", http, settings)
    assert exchanged == {"access_token": "long-token", "expires_in": 5184000}
    assert refreshed == {"access_token": "renewed-token", "expires_in": 5184000}
    assert calls == ["/access_token", "/refresh_access_token"]


@pytest.mark.anyio
async def test_instagram_token_is_refreshed_atomically_before_expiry(monkeypatch):
    encrypted = encrypt_secret("still-valid-token")
    destination = SimpleNamespace(
        id="destination-1", client_id="client-1", agency_id="agency-1",
        connection_id="connection-1", status="connected",
        encrypted_access_token=encrypted,
        token_expires_at=now_utc() + timedelta(days=2),
    )
    connection = SimpleNamespace(
        encrypted_access_token=encrypted, token_expires_at=destination.token_expires_at,
        status="connected", reconnect_required=False, last_error=None, last_verified_at=None,
    )
    db = MagicMock()
    db.scalar.side_effect = [destination, connection]

    async def fake_refresh(*args, **kwargs):
        return {"access_token": "renewed-token", "expires_in": 5184000}

    monkeypatch.setattr("app.services.marketing_publisher.refresh_instagram_long_lived_token", fake_refresh)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(500))) as http:
        token = await _instagram_token_for_publish(db, destination, http)
    assert token == "renewed-token"
    assert decrypt_secret(destination.encrypted_access_token) == "renewed-token"
    assert decrypt_secret(connection.encrypted_access_token) == "renewed-token"
    assert connection.status == "connected"
    db.commit.assert_called_once()


@pytest.mark.anyio
async def test_instagram_refresh_failure_preserves_still_valid_token(monkeypatch):
    encrypted = encrypt_secret("still-valid-token")
    destination = SimpleNamespace(
        id="destination-1", client_id="client-1", agency_id="agency-1",
        connection_id="connection-1", status="connected",
        encrypted_access_token=encrypted,
        token_expires_at=now_utc() + timedelta(days=2),
    )
    db = MagicMock()
    db.scalar.return_value = destination

    async def failed_refresh(*args, **kwargs):
        raise SocialProviderError("provider_unavailable", "Temporal")

    monkeypatch.setattr("app.services.marketing_publisher.refresh_instagram_long_lived_token", failed_refresh)
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(500))) as http:
        token = await _instagram_token_for_publish(db, destination, http)
    assert token == "still-valid-token"
    assert destination.encrypted_access_token == encrypted
    db.rollback.assert_called_once()


def test_oauth_state_is_bound_to_session_single_use_and_discovers_real_destination(authenticated_client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "meta_app_id", "test-app")
    monkeypatch.setattr(settings, "meta_app_secret", "server-only-secret")
    monkeypatch.setattr(settings, "meta_redirect_uri", "https://test.example/api/marketing/oauth/callback")
    monkeypatch.setattr(settings, "meta_graph_api_version", "test-version")
    client_id = own_client_id(authenticated_client)

    async def fake_exchange(*args, **kwargs):
        return {"access_token": "user-token-not-for-browser", "expires_in": 3600}

    async def fake_discover(*args, **kwargs):
        return [{
            "network": "facebook", "platform_account_id": "page-1", "page_id": "page-1",
            "display_name": "Página autorizada", "access_token": "page-token-not-for-browser",
            "account_type": "page", "capabilities": {"photo_publish": True},
            "granted_scopes": ["pages_show_list", "pages_manage_posts"],
        }]

    monkeypatch.setattr("app.routers.marketing.exchange_oauth_code", fake_exchange)
    monkeypatch.setattr("app.routers.marketing.discover_meta_destinations", fake_discover)
    started = authenticated_client.post(f"/api/marketing/networks/facebook/connect?client_id={client_id}")
    assert started.status_code == 200
    state = parse_qs(urlparse(started.json()["authorization_url"]).query)["state"][0]
    callback = authenticated_client.get(f"/api/marketing/oauth/callback?code=valid-code&state={state}", follow_redirects=False)
    assert callback.status_code == 303
    assert "oauth=connected" in callback.headers["location"]
    assert "token" not in callback.headers["location"]
    assert authenticated_client.get(f"/api/marketing/oauth/callback?code=again&state={state}", follow_redirects=False).status_code == 400
    listed = authenticated_client.get(f"/api/marketing/networks?client_id={client_id}")
    assert "page-token-not-for-browser" not in listed.text
    assert listed.json()[0]["destinations"][0]["display_name"] == "Página autorizada"


def test_instagram_first_authorization_returns_to_networks_and_is_single_use(authenticated_client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "frontend_url", "https://atiendeyvende.com")
    monkeypatch.setattr(settings, "instagram_client_id", "instagram-app")
    monkeypatch.setattr(settings, "instagram_client_secret", "server-secret")
    monkeypatch.setattr(settings, "instagram_redirect_uri", "https://atiendeyvende.com/api/marketing/oauth/callback")
    monkeypatch.setattr(settings, "instagram_api_version", "24.0")
    client_id = own_client_id(authenticated_client)

    async def fake_exchange(*args, **kwargs):
        return {
            "access_token": "instagram-token-not-for-browser",
            "expires_in": 5184000,
            "user_id": "ig-user-1",
            "permissions": ["instagram_business_basic", "instagram_business_content_publish"],
        }

    async def fake_discover(*args, **kwargs):
        return [{
            "network": "instagram", "platform_account_id": "ig-user-1", "ig_business_id": "ig-user-1",
            "display_name": "Empresa Instagram", "username": "empresa_ig",
            "access_token": "instagram-token-not-for-browser", "account_type": "professional",
            "capabilities": {"photo_publish": True, "api_variant": "instagram_login"},
            "granted_scopes": ["instagram_business_basic", "instagram_business_content_publish"],
        }]

    monkeypatch.setattr("app.routers.marketing.exchange_oauth_code", fake_exchange)
    monkeypatch.setattr("app.routers.marketing.discover_instagram_destination", fake_discover)
    started = authenticated_client.post(f"/api/marketing/networks/instagram/connect?client_id={client_id}")
    state = parse_qs(urlparse(started.json()["authorization_url"]).query)["state"][0]
    callback = authenticated_client.get(
        f"/api/marketing/oauth/callback?code=first-authorization&state={state}", follow_redirects=False,
    )
    assert callback.status_code == 303
    assert callback.headers["location"] == "https://atiendeyvende.com/marketing/networks?oauth=connected"
    assert "instagram-token-not-for-browser" not in callback.headers["location"]
    assert authenticated_client.get(
        f"/api/marketing/oauth/callback?code=repeated&state={state}", follow_redirects=False,
    ).status_code == 400
    instagram = authenticated_client.get(f"/api/marketing/networks?client_id={client_id}").json()[1]
    assert instagram["status"] == "connected"
    assert instagram["username"] == "empresa_ig"
    assert instagram["destinations"][0]["username"] == "empresa_ig"
    with TestingSession() as db:
        stored = db.scalar(select(MarketingSocialConnection).where(
            MarketingSocialConnection.client_id == UUID(client_id),
            MarketingSocialConnection.network == "instagram",
        ))
        assert stored is not None
        assert decrypt_secret(stored.encrypted_access_token) == "instagram-token-not-for-browser"
        assert stored.token_expires_at is not None


def test_instagram_cancel_returns_to_networks_without_connection(authenticated_client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "frontend_url", "https://staging.atiendeyvende.com")
    monkeypatch.setattr(settings, "instagram_client_id", "instagram-app")
    monkeypatch.setattr(settings, "instagram_client_secret", "server-secret")
    monkeypatch.setattr(settings, "instagram_redirect_uri", "https://staging.atiendeyvende.com/api/marketing/oauth/callback")
    monkeypatch.setattr(settings, "instagram_api_version", "24.0")
    client_id = own_client_id(authenticated_client)
    started = authenticated_client.post(f"/api/marketing/networks/instagram/connect?client_id={client_id}")
    state = parse_qs(urlparse(started.json()["authorization_url"]).query)["state"][0]
    callback = authenticated_client.get(
        f"/api/marketing/oauth/callback?error=access_denied&state={state}", follow_redirects=False,
    )
    assert callback.status_code == 303
    assert callback.headers["location"] == "https://staging.atiendeyvende.com/marketing/networks?oauth=cancelled"


def test_post_destinations_are_tenant_scoped_and_tiktok_needs_explicit_review(authenticated_client):
    client_id = own_client_id(authenticated_client)
    with TestingSession() as db:
        own = db.get(Client, client_id)
        user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        sibling = Client(agency_id=own.agency_id, name="Otra empresa social", portal_slug="otra-empresa-social")
        db.add(sibling); db.flush()
        connection = MarketingSocialConnection(agency_id=own.agency_id, client_id=sibling.id, network="facebook", status="connected", connected_by_user_id=user.id)
        db.add(connection); db.flush()
        destination = MarketingSocialDestination(
            agency_id=own.agency_id, client_id=sibling.id, connection_id=connection.id, network="facebook",
            platform_account_id="other-page", page_id="other-page", display_name="Página ajena",
            encrypted_access_token=encrypt_secret("secret"), status="connected", is_selected=True,
            capabilities={"photo_publish": True},
        )
        own_tiktok_connection = MarketingSocialConnection(agency_id=own.agency_id, client_id=own.id, network="tiktok", status="connected", connected_by_user_id=user.id)
        db.add_all([destination, own_tiktok_connection]); db.flush()
        own_tiktok = MarketingSocialDestination(
            agency_id=own.agency_id, client_id=own.id, connection_id=own_tiktok_connection.id, network="tiktok",
            platform_account_id="creator", display_name="Creator", encrypted_access_token=encrypt_secret("secret"), status="connected",
            is_selected=True, capabilities={"photo_upload": True, "photo_direct": False},
        )
        db.add(own_tiktok); db.commit()
        sibling_destination_id = str(destination.id)
        tiktok_destination_id = str(own_tiktok.id)

    base = {"internal_title": "Publicación segura", "copy": "Texto", "intervention_level": "original", "format": "1080x1080"}
    cross = authenticated_client.post(f"/api/marketing/posts?client_id={client_id}", json={**base, "destinations": [{"destination_id": sibling_destination_id, "compliance_confirmed": True}]})
    assert cross.status_code == 400
    blocked = authenticated_client.post(f"/api/marketing/posts?client_id={client_id}", json={**base, "destinations": [{"destination_id": tiktok_destination_id, "publish_mode": "upload", "compliance_confirmed": False}]})
    assert blocked.status_code == 422
    accepted = authenticated_client.post(f"/api/marketing/posts?client_id={client_id}", json={**base, "destinations": [{"destination_id": tiktok_destination_id, "publish_mode": "upload", "compliance_confirmed": True}]})
    assert accepted.status_code == 201
    assert accepted.json()["destinations"][0]["network"] == "tiktok"


@pytest.mark.anyio
async def test_facebook_discovery_uses_page_fields_and_bearer_token(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "meta_graph_api_version", "v24.0/")
    monkeypatch.setattr(settings, "meta_app_id", "app-123")
    monkeypatch.setattr(settings, "meta_app_secret", "server-secret")
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        assert "access_token" not in request.url.params
        if request.url.path.endswith("/debug_token"):
            assert request.url.path == "/v24.0/debug_token"
            assert request.url.params["input_token"] == "user-token"
            assert request.headers["Authorization"] == "Bearer app-123|server-secret"
            return httpx.Response(200, json={"data": {
                "app_id": "app-123", "type": "USER", "is_valid": True,
                "scopes": ["pages_show_list", "pages_read_engagement", "pages_manage_posts"],
            }})
        assert request.headers["Authorization"] == "Bearer user-token"
        if request.url.path.endswith("/me/accounts"):
            assert request.url.path == "/v24.0/me/accounts"
            assert request.url.params["fields"] == "id,name,access_token,tasks"
            assert "instagram_business_account" not in request.url.params["fields"]
            return httpx.Response(200, json={"data": [{
                "id": "page-1", "name": "Página autorizada", "access_token": "page-token",
                "tasks": ["CREATE_CONTENT", "MANAGE"],
            }]})
        if request.url.path.endswith("/me/permissions"):
            return httpx.Response(200, json={"data": [
                {"permission": "pages_show_list", "status": "granted"},
                {"permission": "pages_read_engagement", "status": "granted"},
                {"permission": "pages_manage_posts", "status": "granted"},
            ]})
        return httpx.Response(404, json={"error": {"code": "not_found"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        destinations = await discover_meta_destinations("facebook", "user-token", http)

    assert len(seen) == 3
    assert destinations[0]["network"] == "facebook"
    assert destinations[0]["platform_account_id"] == "page-1"
    assert destinations[0]["access_token"] == "page-token"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("debug_data", "expected_code"),
    [
        ({"app_id": "app-123", "type": "APP", "is_valid": True}, "invalid_token_type"),
        ({"app_id": "other-app", "type": "USER", "is_valid": True}, "token_app_mismatch"),
        ({"app_id": "app-123", "type": "USER", "is_valid": False}, "invalid_token"),
    ],
)
async def test_facebook_discovery_rejects_wrong_token_type_app_or_validity(
    monkeypatch, debug_data, expected_code
):
    settings = get_settings()
    monkeypatch.setattr(settings, "meta_graph_api_version", "24.0")
    monkeypatch.setattr(settings, "meta_app_id", "app-123")
    monkeypatch.setattr(settings, "meta_app_secret", "server-secret")

    def handler(request: httpx.Request):
        assert request.url.path == "/v24.0/debug_token"
        return httpx.Response(200, json={"data": debug_data})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(SocialProviderError) as raised:
            await discover_meta_destinations("facebook", "user-token", http)
    assert raised.value.code == expected_code


@pytest.mark.anyio
async def test_instagram_discovery_keeps_business_account_and_bearer_token(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "meta_graph_api_version", "24.0")

    def handler(request: httpx.Request):
        assert "access_token" not in request.url.params
        assert request.headers["Authorization"] == "Bearer user-token"
        if request.url.path.endswith("/me/accounts"):
            fields = request.url.params["fields"]
            assert fields.startswith("id,name,access_token,tasks,")
            assert "instagram_business_account{id,username,name,profile_picture_url}" in fields
            return httpx.Response(200, json={"data": [{
                "id": "page-1", "name": "Página vinculada", "access_token": "page-token",
                "tasks": ["CREATE_CONTENT", "MANAGE"],
                "instagram_business_account": {
                    "id": "ig-1", "username": "empresa", "name": "Empresa",
                    "profile_picture_url": "https://example.test/avatar.jpg",
                },
            }]})
        if request.url.path.endswith("/me/permissions"):
            return httpx.Response(200, json={"data": [
                {"permission": "instagram_business_basic", "status": "granted"},
                {"permission": "instagram_business_content_publish", "status": "granted"},
            ]})
        return httpx.Response(404, json={"error": {"code": "not_found"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        destinations = await discover_meta_destinations("instagram", "user-token", http)

    assert destinations[0]["network"] == "instagram"
    assert destinations[0]["platform_account_id"] == "ig-1"
    assert destinations[0]["username"] == "empresa"
    assert destinations[0]["access_token"] == "page-token"


@pytest.mark.anyio
async def test_instagram_login_discovers_professional_account_without_facebook_page(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "instagram_api_version", "24.0")

    def handler(request: httpx.Request):
        assert request.url.path == "/v24.0/me"
        assert request.headers["Authorization"] == "Bearer ig-user-token"
        assert request.url.params["fields"] == "user_id,username,name,profile_picture_url"
        return httpx.Response(200, json={
            "user_id": "ig-1", "username": "empresa", "name": "Empresa",
            "profile_picture_url": "https://example.test/avatar.jpg",
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        destinations = await discover_instagram_destination(
            "ig-user-token",
            ["instagram_business_basic", "instagram_business_content_publish"],
            http,
            settings,
        )
    destination = destinations[0]
    assert destination["platform_account_id"] == "ig-1"
    assert destination.get("page_id") is None
    assert destination["capabilities"] == {"photo_publish": True, "api_variant": "instagram_login"}


@pytest.mark.anyio
async def test_instagram_login_retries_standard_id_profile_shape(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "instagram_api_version", "24.0")
    requested_fields = []

    def handler(request: httpx.Request):
        requested_fields.append(request.url.params["fields"])
        if request.url.params["fields"].startswith("user_id,"):
            return httpx.Response(400, json={"error": {"code": "unsupported_field"}})
        return httpx.Response(200, json={"id": "ig-2", "username": "empresa2"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        destinations = await discover_instagram_destination(
            "ig-user-token",
            ["instagram_business_basic", "instagram_business_content_publish"],
            http,
            settings,
        )

    assert requested_fields == [
        "user_id,username,name,profile_picture_url",
        "id,username,name,profile_picture_url",
    ]
    assert destinations[0]["platform_account_id"] == "ig-2"


@pytest.mark.anyio
async def test_meta_discovery_logs_sanitized_error_without_token(monkeypatch, caplog):
    settings = get_settings()
    monkeypatch.setattr(settings, "meta_graph_api_version", "24.0")
    secret = "EAABabcdefghijklmnopqrstuvwxyz0123456789"

    def handler(request: httpx.Request):
        return httpx.Response(400, json={"error": {
            "code": 2500,
            "error_subcode": 77,
            "type": "OAuthException",
            "message": f"Invalid token={secret}",
        }})

    with caplog.at_level("WARNING", logger="app.services.social_providers"):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            with pytest.raises(SocialProviderError) as raised:
                await discover_meta_destinations("facebook", secret, http)

    assert raised.value.code == "2500"
    logged = caplog.text
    assert "code=2500" in logged
    assert "message=Invalid token=[REDACTED]" in logged
    assert secret not in logged


def test_graph_base_normalizes_version_and_rejects_paths(monkeypatch):
    settings = get_settings()
    for configured in ("24.0", "v24.0", "v24.0/"):
        monkeypatch.setattr(settings, "meta_graph_api_version", configured)
        assert _graph_base(settings) == "https://graph.facebook.com/v24.0"

    for configured in (
        "https://graph.facebook.com/v24.0",
        "v24.0/me/accounts",
        "v24.0//",
        "latest",
    ):
        monkeypatch.setattr(settings, "meta_graph_api_version", configured)
        with pytest.raises(SocialProviderError) as raised:
            _graph_base(settings)
        assert raised.value.code == "invalid_graph_version"


@pytest.mark.anyio
async def test_official_provider_contracts_with_mocks_only(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "meta_graph_api_version", "24.0")
    monkeypatch.setattr(settings, "tiktok_api_base_url", "https://open.tiktokapis.com")
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, request.url.path))
        if request.url.path.endswith("/page-1/photos"):
            assert request.headers["Authorization"] == "Bearer secret"
            assert "access_token" not in request.url.params
            return httpx.Response(200, json={"post_id": "facebook-post"})
        if request.url.path.endswith("/facebook-post"):
            assert request.headers["Authorization"] == "Bearer secret"
            return httpx.Response(200, json={"permalink_url": "https://facebook.example/posts/1"})
        if request.url.path.endswith("/ig-1/media"):
            return httpx.Response(200, json={"id": "container-1"})
        if request.url.path.endswith("/container-1"):
            return httpx.Response(200, json={"id": "container-1", "status_code": "FINISHED"})
        if request.url.path.endswith("/ig-1/media_publish"):
            return httpx.Response(200, json={"id": "instagram-post"})
        if request.url.path.endswith("/instagram-post"):
            return httpx.Response(200, json={"id": "instagram-post", "permalink": "https://instagram.example/p/1"})
        if request.url.path.endswith("/v2/post/publish/content/init/"):
            return httpx.Response(200, json={"data": {"publish_id": "tiktok-upload"}, "error": {"code": "ok"}})
        if request.url.path.endswith("/v2/post/publish/creator_info/query/"):
            return httpx.Response(200, json={"data": {"privacy_level_options": ["SELF_ONLY"]}, "error": {"code": "ok"}})
        return httpx.Response(404, json={"error": {"code": "not_found"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        facebook = await publish_facebook_photo("page-1", "secret", b"image", "image/jpeg", "copy exacto", http)
        instagram = await publish_instagram_photo("ig-1", "secret", "https://media.example/image.jpg", "copy exacto", http)
        tiktok = await publish_tiktok_photo("secret", "https://media.example/image.jpg", "copy exacto", "upload", None, False, http)
    assert facebook == {"external_post_id": "facebook-post", "permalink": "https://facebook.example/posts/1"}
    assert instagram == {"external_post_id": "instagram-post", "external_container_id": "container-1", "permalink": "https://instagram.example/p/1"}
    assert tiktok == {"external_post_id": "tiktok-upload", "needs_user_action": True}
    assert ("POST", "/v2/post/publish/content/init/") in seen
