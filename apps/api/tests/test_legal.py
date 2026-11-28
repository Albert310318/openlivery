from sqlalchemy import func, select

from app.config import get_settings
from app.models import LegalDocumentVersion, User, UserLegalAcceptance
from conftest import TestingSession


def complete_legal_configuration(client):
    saved = client.put("/api/legal/admin/settings", json={
        "trade_name": "Atiende y Vende (AYY)",
        "public_legal_name": "Operador de prueba S.A.C.",
        "public_tax_id": "20000000001",
        "public_address": "Domicilio comercial de prueba",
        "public_privacy_email": "privacidad@example.com",
        "public_support_email": "soporte@example.com",
        "internal_notes": "Solo visible para el administrador general.",
        "review_status": "reviewed",
    })
    assert saved.status_code == 200
    for document_type in ("privacy", "terms"):
        published = client.put(f"/api/legal/admin/documents/{document_type}", json={
            "version": "2026-10-25-test",
            "status": "published",
        })
        assert published.status_code == 200


def test_public_legal_documents_are_anonymous_and_drafts(client):
    response = client.get("/api/legal/public")
    assert response.status_code == 200
    payload = response.json()
    assert payload["operator"]["trade_name"] == "Atiende y Vende (AYY)"
    assert payload["operator"]["legal_name"] is None
    assert {item["type"] for item in payload["documents"]} == {"privacy", "terms", "data_deletion", "cookies"}
    assert all(item["status"] == "draft" for item in payload["documents"])
    assert "internal_notes" not in payload


def test_legal_admin_is_restricted_and_publication_requires_operator_data(authenticated_client, global_admin_client):
    # The global-admin fixture upgrades the same authenticated session after it
    # has demonstrated the normal-user path in other permission tests.
    with TestingSession() as db:
        user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        user.is_vendiq_admin = False
        db.commit()
    assert authenticated_client.get("/api/legal/admin").status_code == 403

    with TestingSession() as db:
        user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        user.is_vendiq_admin = True
        db.commit()
    authenticated_client.get("/api/legal/public")
    blocked = authenticated_client.put("/api/legal/admin/documents/terms", json={"version": "2026-test", "status": "published"})
    assert blocked.status_code == 409


def test_registration_records_only_current_published_versions(global_admin_client, monkeypatch):
    global_admin_client.get("/api/legal/public")
    complete_legal_configuration(global_admin_client)
    monkeypatch.setattr(get_settings(), "allow_multi_agency", True)

    body = {
        "agency_name": "Nueva Empresa",
        "industry": "Turismo",
        "whatsapp": "+51987654320",
        "name": "Nueva Responsable",
        "email": "nueva@example.com",
        "password": "contrasena-segura",
        "terms_version": "2026-10-25-test",
        "privacy_version": "2026-10-25-test",
    }
    rejected = global_admin_client.post("/api/auth/register", json={**body, "legal_accepted": False})
    assert rejected.status_code == 422
    created = global_admin_client.post("/api/auth/register", json={**body, "legal_accepted": True})
    assert created.status_code == 201

    with TestingSession() as db:
        user = db.scalar(select(User).where(User.email == "nueva@example.com"))
        acceptance = db.scalar(select(UserLegalAcceptance).where(UserLegalAcceptance.user_id == user.id))
        assert acceptance is not None
        assert acceptance.agency_id == user.agency_id
        assert db.scalar(select(func.count()).select_from(LegalDocumentVersion)) >= 6
