"""Regression coverage for the narrowly scoped Papeleria MV QR test gate."""

from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import get_settings
from app.models import Agent, Client, Conversation, Message, User, WhatsAppChannel, WhatsAppCloudChannel, WhatsAppQrTestReceipt
from app.models_stationery_access import StationeryClientAdmin
from app.models_stationery_quotations import StationeryQuotation, StationeryQuotationProcessingJob
from app.routers import whatsapp as whatsapp_router
from app.services.whatsapp_qr_test_mode import PAPELERIA_MV_AGENT_ID, PAPELERIA_MV_CLIENT_ID
from conftest import TestingSession


def _seed_test_channel(*, authorize_admin: bool) -> tuple[str, str]:
    with TestingSession() as db:
        admin = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        assert admin is not None
        client = Client(
            id=PAPELERIA_MV_CLIENT_ID,
            agency_id=admin.agency_id,
            name="Papeleria MV QR test",
            portal_slug="papeleria-mv-qr-test",
        )
        agent = Agent(
            id=PAPELERIA_MV_AGENT_ID,
            agency_id=admin.agency_id,
            client_id=client.id,
            name="Asesora Comercial",
            model="test-model",
            is_active=True,
        )
        channel = WhatsAppChannel(
            agency_id=admin.agency_id,
            client_id=client.id,
            agent_id=agent.id,
            status="disconnected",
            is_enabled=True,
        )
        db.add_all([client, agent, channel])
        db.flush()
        if authorize_admin:
            db.add(StationeryClientAdmin(client_id=client.id, user_id=admin.id))
        db.commit()
        return str(client.id), str(channel.id)


def _bridge_headers() -> dict[str, str]:
    return {"X-Bridge-Token": get_settings().whatsapp_bridge_token}


def test_qr_test_mode_records_only_text_and_image_receipts(global_admin_client: TestClient, monkeypatch):
    client_id, channel_id = _seed_test_channel(authorize_admin=True)
    processed = AsyncMock()
    monkeypatch.setattr(whatsapp_router, "process_inbound", processed)

    enabled = global_admin_client.put(f"/api/whatsapp/channels/{client_id}/test-mode", json={"enabled": True})
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["test_mode_enabled"] is True

    text = global_admin_client.post(
        f"/api/internal/whatsapp/channels/{channel_id}/inbound",
        headers=_bridge_headers(),
        json={
            "external_message_id": "test-text-1",
            "remote_jid": "51999900001@s.whatsapp.net",
            "sender_name": "No guardar",
            "text": "contenido que no debe persistirse",
        },
    )
    image = global_admin_client.post(
        f"/api/internal/whatsapp/channels/{channel_id}/inbound",
        headers=_bridge_headers(),
        json={
            "external_message_id": "test-image-1",
            "remote_jid": "51999900001@s.whatsapp.net",
            "text": "caption no persistir",
            "media_kind": "image",
            # Invalid base64 proves the test gate returns before any decoding.
            "media_base64": "not-base64-and-never-downloaded",
            "media_mime": "image/jpeg",
        },
    )
    assert text.status_code == image.status_code == 200
    assert text.json() == {"accepted": True, "reply": None, "conversation_id": None, "mode": "qr_test", "outbound_message_id": None, "delivery_id": None, "welcome_flyer_message_id": None, "welcome_flyer_data": None, "welcome_flyer_mime": None, "welcome_flyer_caption": None}
    assert image.json()["reply"] is None
    assert image.json()["mode"] == "qr_test"
    processed.assert_not_awaited()

    with TestingSession() as db:
        receipts = db.scalars(select(WhatsAppQrTestReceipt).order_by(WhatsAppQrTestReceipt.external_message_id)).all()
        assert [(item.external_message_id, item.message_kind, item.has_media) for item in receipts] == [
            ("test-image-1", "image", True),
            ("test-text-1", "text", False),
        ]
        assert db.scalar(select(func.count()).select_from(Conversation)) == 0
        assert db.scalar(select(func.count()).select_from(Message)) == 0
        assert db.scalar(select(func.count()).select_from(StationeryQuotation)) == 0
        assert db.scalar(select(func.count()).select_from(StationeryQuotationProcessingJob)) == 0


def test_qr_test_mode_requires_explicit_stationery_admin(authenticated_client: TestClient):
    client_id, _channel_id = _seed_test_channel(authorize_admin=False)
    denied = authenticated_client.put(f"/api/whatsapp/channels/{client_id}/test-mode", json={"enabled": True})
    assert denied.status_code == 404

    with TestingSession() as db:
        admin = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        assert admin is not None
        db.add(StationeryClientAdmin(client_id=PAPELERIA_MV_CLIENT_ID, user_id=admin.id))
        db.commit()
    allowed = authenticated_client.put(f"/api/whatsapp/channels/{client_id}/test-mode", json={"enabled": True})
    assert allowed.status_code == 200
    assert allowed.json()["test_mode_enabled"] is True


def test_qr_connect_is_blocked_before_state_change_or_bridge(global_admin_client: TestClient, monkeypatch):
    client_id, channel_id = _seed_test_channel(authorize_admin=True)
    bridge = AsyncMock()
    monkeypatch.setattr(whatsapp_router, "bridge_command", bridge)

    blocked = global_admin_client.post(f"/api/whatsapp/channels/{client_id}/connect")
    assert blocked.status_code == 409
    assert "test mode" in blocked.json()["detail"]
    bridge.assert_not_awaited()

    with TestingSession() as db:
        channel = db.get(WhatsAppChannel, channel_id)
        assert channel is not None
        assert channel.status == "disconnected"
        assert channel.is_enabled is True
        assert channel.test_mode_enabled is False


def test_qr_connect_reaches_bridge_only_after_active_gate(global_admin_client: TestClient, monkeypatch):
    client_id, channel_id = _seed_test_channel(authorize_admin=True)
    bridge = AsyncMock()
    monkeypatch.setattr(whatsapp_router, "bridge_command", bridge)

    enabled = global_admin_client.put(f"/api/whatsapp/channels/{client_id}/test-mode", json={"enabled": True})
    assert enabled.status_code == 200
    connected = global_admin_client.post(f"/api/whatsapp/channels/{client_id}/connect")
    assert connected.status_code == 200, connected.text
    assert connected.json()["status"] == "connecting"
    assert connected.json()["test_mode_enabled"] is True
    bridge.assert_awaited_once_with("POST", f"/channels/{channel_id}/connect")


def test_qr_connect_requires_stationery_permission_before_bridge(authenticated_client: TestClient, monkeypatch):
    client_id, _channel_id = _seed_test_channel(authorize_admin=False)
    with TestingSession() as db:
        current_user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        assert current_user is not None
        assigned_admin = User(
            agency_id=current_user.agency_id,
            name="Papeleria MV administrator",
            email="papeleria-mv-admin@prisma.com",
            password_hash="not-used-by-this-test",
            role="admin",
        )
        db.add(assigned_admin)
        db.flush()
        db.add(StationeryClientAdmin(client_id=PAPELERIA_MV_CLIENT_ID, user_id=assigned_admin.id))
        db.commit()
    bridge = AsyncMock()
    monkeypatch.setattr(whatsapp_router, "bridge_command", bridge)

    denied = authenticated_client.post(f"/api/whatsapp/channels/{client_id}/connect")
    assert denied.status_code == 404
    bridge.assert_not_awaited()


def test_qr_test_mode_cannot_spill_to_another_company_or_cloud(global_admin_client: TestClient, monkeypatch):
    client_id, _channel_id = _seed_test_channel(authorize_admin=True)
    bridge = AsyncMock()
    monkeypatch.setattr(whatsapp_router, "bridge_command", bridge)
    with TestingSession() as db:
        admin = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        assert admin is not None
        other = Client(agency_id=admin.agency_id, name="Polleria Campos", portal_slug="polleria-cloud-test")
        db.add(other)
        db.flush()
        other_agent = Agent(agency_id=admin.agency_id, client_id=other.id, name="Cloud agent", model="test", is_active=True)
        db.add(other_agent)
        db.flush()
        cloud = WhatsAppCloudChannel(
            agency_id=admin.agency_id, client_id=other.id, agent_id=other_agent.id, status="connected", is_enabled=True
        )
        other_qr = WhatsAppChannel(
            agency_id=admin.agency_id, client_id=other.id, agent_id=other_agent.id, status="disconnected", is_enabled=True
        )
        db.add_all([cloud, other_qr])
        db.commit()
        other_id, cloud_id, other_qr_id = str(other.id), str(cloud.id), str(other_qr.id)

    rejected = global_admin_client.put(f"/api/whatsapp/channels/{other_id}/test-mode", json={"enabled": True})
    assert rejected.status_code == 404
    # The fail-closed guard is limited to the exact Papeleria MV client.  A
    # separate Polleria Campos QR channel keeps its normal connect behavior.
    connected = global_admin_client.post(f"/api/whatsapp/channels/{other_id}/connect")
    assert connected.status_code == 200, connected.text
    bridge.assert_awaited_once_with("POST", f"/channels/{other_qr_id}/connect")
    with TestingSession() as db:
        cloud = db.get(WhatsAppCloudChannel, cloud_id)
        assert cloud is not None
        assert cloud.status == "connected"
        assert cloud.is_enabled is True
    assert global_admin_client.get(f"/api/whatsapp/channels/{client_id}").json()["test_mode_enabled"] is False


def test_disabling_qr_test_mode_does_not_replay_prior_receipts(global_admin_client: TestClient, monkeypatch):
    client_id, channel_id = _seed_test_channel(authorize_admin=True)
    processed = AsyncMock()
    monkeypatch.setattr(whatsapp_router, "process_inbound", processed)
    assert global_admin_client.put(f"/api/whatsapp/channels/{client_id}/test-mode", json={"enabled": True}).status_code == 200
    assert global_admin_client.post(
        f"/api/internal/whatsapp/channels/{channel_id}/inbound",
        headers=_bridge_headers(),
        json={"external_message_id": "before-disable", "remote_jid": "51999900002@s.whatsapp.net", "text": "no replay"},
    ).json()["mode"] == "qr_test"
    disabled = global_admin_client.put(f"/api/whatsapp/channels/{client_id}/test-mode", json={"enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["test_mode_enabled"] is False
    processed.assert_not_awaited()
    with TestingSession() as db:
        assert db.scalar(select(func.count()).select_from(WhatsAppQrTestReceipt)) == 1
        assert db.scalar(select(func.count()).select_from(StationeryQuotationProcessingJob)) == 0
