from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.config import get_settings
from app.models import Client, ProviderCredential, User, now_utc
from app.services.marketing_ai import GeneratedCreative
from app.models_marketing import MarketingAsset, MarketingBrandKit, MarketingSocialConnection, MarketingSocialDestination
from app.models_restaurant import MenuCategory, MenuProduct, RestaurantStaff
from app.security import encrypt_secret, hash_password
from conftest import TestingSession


def login(client, email):
    response = client.post("/api/auth/login", json={"email": email, "password": "contrasena-segura"})
    assert response.status_code == 200


def own_client_id(client):
    response = client.get("/api/clients/current")
    assert response.status_code == 200
    return response.json()["id"]


def test_marketing_uses_only_current_tenant_and_does_not_generate_expired_promotions(authenticated_client):
    client = authenticated_client
    client_id = own_client_id(client)
    with TestingSession() as db:
        company = db.get(Client, client_id)
        category = MenuCategory(client_id=company.id, name="Carta")
        db.add(category)
        db.flush()
        product = MenuProduct(client_id=company.id, category_id=category.id, name="Producto real", price=25)
        db.add(product)
        sibling = Client(agency_id=company.agency_id, name="Otra empresa", portal_slug="otra-empresa-marketing", portal_email=None)
        db.add(sibling)
        db.commit()
        db.refresh(product)
        db.refresh(sibling)
        product_id = str(product.id)
        sibling_id = str(sibling.id)

    expired = client.post(
        f"/api/marketing/promotions?client_id={client_id}",
        json={
            "title": "Oferta vencida", "price_promotional": 5,
            "ends_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        },
    )
    assert expired.status_code == 201
    assert expired.json()["lifecycle"] == "expired"

    generated = client.post(f"/api/marketing/generate-week?client_id={client_id}")
    assert generated.status_code == 200
    assert generated.json()["created"]
    assert all(post["promotion_id"] is None for post in generated.json()["created"])

    assert client.get(f"/api/marketing/promotions?client_id={sibling_id}").status_code == 404
    cross_reference = client.post(
        f"/api/marketing/promotions?client_id={client_id}",
        json={"title": "Referencia inválida", "product_id": sibling_id},
    )
    assert cross_reference.status_code in {400, 422}


def test_marketing_post_states_require_approval_before_schedule(authenticated_client, monkeypatch):
    client = authenticated_client
    client_id = own_client_id(client)
    monkeypatch.setattr(get_settings(), "public_media_base_url", "https://media.example.test")
    with TestingSession() as db:
        company = db.get(Client, client_id)
        user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        asset = MarketingAsset(agency_id=company.agency_id, client_id=company.id, name="Arte aprobado", mime_type="image/png", image_data=b"image")
        connection = MarketingSocialConnection(agency_id=company.agency_id, client_id=company.id, network="facebook", status="connected", connected_by_user_id=user.id)
        db.add_all([asset, connection]); db.flush()
        destination = MarketingSocialDestination(
            agency_id=company.agency_id, client_id=company.id, connection_id=connection.id,
            network="facebook", platform_account_id="page-1", page_id="page-1", display_name="Página autorizada",
            encrypted_access_token=encrypt_secret("page-token"), status="connected", is_selected=True,
            capabilities={"photo_publish": True},
        )
        db.add(destination); db.commit(); db.refresh(asset); db.refresh(destination)
        asset_id, destination_id = str(asset.id), str(destination.id)
    created = client.post(
        f"/api/marketing/posts?client_id={client_id}",
        json={"internal_title": "Post de prueba", "copy": "Texto real", "asset_id": asset_id, "intervention_level": "original", "format": "1080x1080", "destinations": [{"destination_id": destination_id, "compliance_confirmed": True}]},
    )
    assert created.status_code == 201
    post_id = created.json()["id"]
    assert created.json()["status"] == "draft"
    assert client.post(f"/api/marketing/posts/{post_id}/schedule?client_id={client_id}", json={"scheduled_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}).status_code == 409
    assert client.post(f"/api/marketing/posts/{post_id}/submit?client_id={client_id}").json()["status"] == "pending_approval"
    assert client.post(f"/api/marketing/posts/{post_id}/approve?client_id={client_id}").json()["status"] == "approved"
    scheduled = client.post(f"/api/marketing/posts/{post_id}/schedule?client_id={client_id}", json={"local_date": (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat(), "local_time": "10:30", "timezone": "America/Lima"})
    assert scheduled.status_code == 200
    assert scheduled.json()["status"] == "scheduled"
    cancelled = client.post(f"/api/marketing/posts/{post_id}/cancel-schedule?client_id={client_id}")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "approved"


def test_operational_staff_cannot_access_marketing(authenticated_client):
    client = authenticated_client
    client_id = own_client_id(client)
    with TestingSession() as db:
        company = db.get(Client, client_id)
        company.industry = "restaurante"
        company.portal_email_verified_at = now_utc()
        user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        user.role = "staff"
        user.email_verification_pending = False
        db.add(RestaurantStaff(client_id=company.id, user_id=user.id, role="waiter"))
        db.commit()
    client.post("/api/auth/logout")
    login(client, "ana@prisma.com")
    assert client.get(f"/api/marketing/dashboard?client_id={client_id}").status_code == 403


def test_ai_generation_requires_registered_fact_and_saves_tenant_draft(authenticated_client, monkeypatch):
    client = authenticated_client
    client_id = own_client_id(client)
    without_fact = client.post(
        f"/api/marketing/posts/generate-ai?client_id={client_id}",
        json={"idea": "Promocionar algo no registrado", "format": "1080x1080"},
    )
    assert without_fact.status_code == 422

    with TestingSession() as db:
        company = db.get(Client, client_id)
        category = MenuCategory(client_id=company.id, name="Carta IA")
        db.add(category); db.flush()
        product = MenuProduct(client_id=company.id, category_id=category.id, name="Producto confirmado", description="Descripción real", price=18)
        db.add(product)
        db.add(ProviderCredential(agency_id=company.agency_id, provider="openai", encrypted_api_key=encrypt_secret("server-only-key")))
        db.add(MarketingBrandKit(agency_id=company.agency_id, client_id=company.id, ai_generation_enabled=True, ai_monthly_limit=1))
        db.commit(); db.refresh(product)
        product_id = str(product.id)

    async def fake_generate(**kwargs):
        assert kwargs["client"].id == client_id
        assert kwargs["product"].id == product.id
        assert kwargs["api_key"] == "server-only-key"
        return GeneratedCreative("Título", "Descripción", "Pide ahora", "#ProductoConfirmado", b"png-bytes")

    monkeypatch.setattr("app.routers.marketing.generate_marketing_creative", fake_generate)
    generated = client.post(
        f"/api/marketing/posts/generate-ai?client_id={client_id}",
        json={"idea": "Destacar el producto confirmado", "product_id": product_id, "format": "1080x1080"},
    )
    assert generated.status_code == 201
    payload = generated.json()
    assert payload["status"] == "draft"
    assert payload["image_generation_status"] == "ready"
    assert payload["product_id"] == product_id
    assert "server-only-key" not in generated.text
    limited = client.post(
        f"/api/marketing/posts/generate-ai?client_id={client_id}",
        json={"idea": "Otra creatividad", "product_id": product_id, "format": "1080x1080"},
    )
    assert limited.status_code == 429
    assert "límite mensual" in limited.json()["detail"]


def test_ai_generation_is_disabled_per_company_by_default(authenticated_client):
    client = authenticated_client
    client_id = own_client_id(client)
    with TestingSession() as db:
        company = db.get(Client, client_id)
        category = MenuCategory(client_id=company.id, name="Carta IA desactivada")
        db.add(category); db.flush()
        product = MenuProduct(client_id=company.id, category_id=category.id, name="Producto real", price=10)
        db.add(product)
        db.add(ProviderCredential(agency_id=company.agency_id, provider="openai", encrypted_api_key=encrypt_secret("server-only-key")))
        db.commit(); db.refresh(product)
        product_id = str(product.id)
    response = client.post(
        f"/api/marketing/posts/generate-ai?client_id={client_id}",
        json={"idea": "Promoción segura", "product_id": product_id, "format": "1080x1080"},
    )
    assert response.status_code == 403
    assert "desactivada" in response.json()["detail"]
