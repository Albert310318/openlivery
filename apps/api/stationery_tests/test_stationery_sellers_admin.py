import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Agency, Client, User
from app.models_stationery_access import StationeryAuthorizedSeller
from app.routers.stationery import assigned_clients
from app.routers.stationery_sellers import change_seller_status, create_seller, edit_seller, router, sellers
from app.schemas_stationery_access import StationerySellerCreate, StationerySellerStatusUpdate, StationerySellerUpdate
from app.services.stationery_access import create_stationery_client_admin


def seeded_db():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    event.listen(engine, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    db = Session(engine, expire_on_commit=False)
    own_agency = Agency(name="Propia", slug=f"own-{uuid.uuid4()}")
    other_agency = Agency(name="Ajena", slug=f"other-{uuid.uuid4()}")
    db.add_all([own_agency, other_agency]); db.flush()
    own = Client(agency_id=own_agency.id, name="Papelería propia", portal_slug=f"own-{uuid.uuid4()}")
    other = Client(agency_id=other_agency.id, name="Papelería ajena", portal_slug=f"other-{uuid.uuid4()}")
    admin = User(agency_id=own_agency.id, name="Admin", email=f"a-{uuid.uuid4()}@test.local", password_hash="x", role="admin")
    other_admin = User(agency_id=other_agency.id, name="Otro", email=f"o-{uuid.uuid4()}@test.local", password_hash="x", role="admin")
    seller_user = User(agency_id=own_agency.id, name="Vendedora", email=f"v-{uuid.uuid4()}@test.local", password_hash="x", role="staff")
    db.add_all([own, other, admin, other_admin, seller_user]); db.flush()
    create_stationery_client_admin(db, own.id, admin.id)
    db.commit()
    return db, own, other, admin, other_admin, seller_user


def test_router_exposes_only_non_destructive_seller_operations():
    contracts = {(route.path, method) for route in router.routes for method in route.methods}
    assert ("/stationery/sellers", "GET") in contracts
    assert ("/stationery/sellers", "POST") in contracts
    assert ("/stationery/sellers/{seller_id}", "PUT") in contracts
    assert ("/stationery/sellers/{seller_id}/status", "PATCH") in contracts
    assert all(method != "DELETE" for _path, method in contracts)


def test_authorized_admin_can_register_list_edit_and_toggle_without_delete():
    db, own, _other, admin, _other_admin, _seller_user = seeded_db()
    try:
        created = create_seller(
            StationerySellerCreate(name="Ana", whatsapp_number="+51 987 654 321", is_active=True),
            own.id, db, admin,
        )
        assert created.whatsapp_number_normalized == "+51987654321" and created.is_active is True
        assert [row.id for row in sellers(own.id, db, admin)] == [created.id]
        edited = edit_seller(
            created.id, StationerySellerUpdate(name="Ana María", whatsapp_number="+51 987 654 322"),
            own.id, db, admin,
        )
        assert edited.name == "Ana María" and edited.whatsapp_number_normalized == "+51987654322"
        disabled = change_seller_status(
            created.id, StationerySellerStatusUpdate(is_active=False), own.id, db, admin,
        )
        assert disabled.is_active is False
        enabled = change_seller_status(
            created.id, StationerySellerStatusUpdate(is_active=True), own.id, db, admin,
        )
        assert enabled.is_active is True
        assert db.get(StationeryAuthorizedSeller, created.id) is not None
    finally:
        db.close()


def test_assigned_clients_endpoint_is_explicit_and_fail_closed():
    db, own, _other, admin, other_admin, seller_user = seeded_db()
    try:
        assert [(row.id, row.name) for row in assigned_clients(db, admin)] == [
            (own.id, "Papelería propia")
        ]
        assert assigned_clients(db, other_admin) == []
        assert assigned_clients(db, seller_user) == []
    finally:
        db.close()


def test_other_company_admin_and_staff_are_rejected_by_backend():
    db, own, _other, _admin, other_admin, seller_user = seeded_db()
    try:
        with pytest.raises(HTTPException) as hidden:
            sellers(own.id, db, other_admin)
        assert hidden.value.status_code == 404
        with pytest.raises(HTTPException) as forbidden:
            create_seller(
                StationerySellerCreate(name="Sin permiso", whatsapp_number="+51987654321"),
                own.id, db, seller_user,
            )
        assert forbidden.value.status_code == 403
    finally:
        db.close()


def test_duplicates_and_cross_tenant_edits_are_rejected():
    db, own, other, admin, other_admin, _seller_user = seeded_db()
    try:
        first = create_seller(
            StationerySellerCreate(name="Ana", whatsapp_number="+51987654321"), own.id, db, admin,
        )
        with pytest.raises(HTTPException) as duplicate:
            create_seller(
                StationerySellerCreate(name="Otra", whatsapp_number="51987654321"), own.id, db, admin,
            )
        assert duplicate.value.status_code == 409
        with pytest.raises(HTTPException) as cross_tenant:
            edit_seller(
                first.id, StationerySellerUpdate(name="Ataque", whatsapp_number="+51911111111"),
                other.id, db, other_admin,
            )
        assert cross_tenant.value.status_code == 404
    finally:
        db.close()
