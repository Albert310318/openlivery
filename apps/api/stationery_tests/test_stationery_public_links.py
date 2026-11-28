"""Focused guards for the deterministic public seller link."""

import uuid

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

import app.models  # noqa: F401 - register complete metadata
from app.database import Base
from app.models import Agency, Client, User
from app.models_stationery_access import StationeryAuthorizedSeller
from app.security import decode_stationery_quote_token, stationery_quote_path
from app.services.stationery_access import authorize_stationery_message
from app.services.stationery_quotation_conversation import requests_public_quote_link


def test_personal_link_is_stable_tenant_bound_and_revoked_with_seller():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        agency = Agency(name="Agencia", slug=f"public-link-{uuid.uuid4()}")
        db.add(agency); db.flush()
        admin = User(agency_id=agency.id, name="Admin", email=f"{uuid.uuid4()}@test.local", password_hash="x", role="admin")
        first = Client(agency_id=agency.id, name="Papelería MV", industry="papeleria", portal_slug=f"mv-{uuid.uuid4()}")
        other = Client(agency_id=agency.id, name="Otra", industry="papeleria", portal_slug=f"other-{uuid.uuid4()}")
        db.add_all([admin, first, other]); db.flush()
        seller = StationeryAuthorizedSeller(client_id=first.id, name="Ana", whatsapp_number_normalized="+51999111222", created_by_user_id=admin.id, updated_by_user_id=admin.id)
        db.add(seller); db.flush()

        path = stationery_quote_path(str(seller.id), str(first.id))
        assert path == stationery_quote_path(str(seller.id), str(first.id))
        payload = decode_stationery_quote_token(path.rsplit("/", 1)[-1])
        assert payload == {"seller_id": str(seller.id), "client_id": str(first.id), "type": "stationery_quote"}
        assert authorize_stationery_message(db, first.id, seller.whatsapp_number_normalized).id == seller.id
        assert authorize_stationery_message(db, other.id, seller.whatsapp_number_normalized) is None

        seller.is_active = False
        db.flush()
        assert authorize_stationery_message(db, first.id, seller.whatsapp_number_normalized) is None
    Base.metadata.drop_all(engine)
    engine.dispose()


def test_link_request_language_is_conservative():
    assert requests_public_quote_link("Dame el link para clientes de hacer pedidos")
    assert requests_public_quote_link("¿Me pasas mi enlace de cotización?")
    assert not requests_public_quote_link("necesito cotizar cuadernos")
    assert not requests_public_quote_link("dame un link")
