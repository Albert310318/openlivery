import uuid

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Agency, Client, User
from app.models_stationery_access import StationeryAuthorizedSeller
from app.schemas_stationery_access import StationerySellerCreate
from app.services.stationery_access import (
    DuplicateStationerySeller,
    InvalidPhoneNumber,
    StationeryAdminDenied,
    authorize_stationery_message,
    create_stationery_client_admin,
    list_stationery_sellers,
    normalize_e164,
    register_stationery_seller,
    require_stationery_client_admin,
    set_stationery_seller_active,
    update_stationery_seller,
)


def seeded_db():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    event.listen(engine, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    db = Session(engine)
    first_agency = Agency(name="Papelería Uno", slug=f"p1-{uuid.uuid4()}")
    second_agency = Agency(name="Papelería Dos", slug=f"p2-{uuid.uuid4()}")
    db.add_all([first_agency, second_agency])
    db.flush()
    first_client = Client(agency_id=first_agency.id, name="Papelería Uno", portal_slug=f"p1-{uuid.uuid4()}")
    second_client = Client(agency_id=second_agency.id, name="Papelería Dos", portal_slug=f"p2-{uuid.uuid4()}")
    first_admin = User(
        agency_id=first_agency.id, name="Admin Uno", email=f"a1-{uuid.uuid4()}@test.local",
        password_hash="x", role="admin",
    )
    second_admin = User(
        agency_id=second_agency.id, name="Admin Dos", email=f"a2-{uuid.uuid4()}@test.local",
        password_hash="x", role="admin",
    )
    first_staff = User(
        agency_id=first_agency.id, name="Staff", email=f"s-{uuid.uuid4()}@test.local",
        password_hash="x", role="staff",
    )
    db.add_all([first_client, second_client, first_admin, second_admin, first_staff])
    db.commit()
    return db, first_client, second_client, first_admin, second_admin, first_staff


def assign(db, client, admin):
    create_stationery_client_admin(db, client.id, admin.id)
    db.commit()


def test_explicitly_assigned_administrator_is_authorized():
    db, client, _other, admin, _other_admin, _staff = seeded_db()
    try:
        assign(db, client, admin)
        assert require_stationery_client_admin(db, admin, client.id).id == client.id
    finally:
        db.close()


def test_administrator_from_another_company_is_rejected():
    db, client, _other, admin, other_admin, _staff = seeded_db()
    try:
        assign(db, client, admin)
        with pytest.raises(StationeryAdminDenied):
            require_stationery_client_admin(db, other_admin, client.id)
        with pytest.raises(StationeryAdminDenied):
            list_stationery_sellers(db, other_admin, client.id)
    finally:
        db.close()


def test_assignment_requires_admin_and_client_in_same_agency():
    db, client, _other, _admin, other_admin, staff = seeded_db()
    try:
        with pytest.raises(StationeryAdminDenied):
            create_stationery_client_admin(db, client.id, other_admin.id)
        with pytest.raises(StationeryAdminDenied):
            create_stationery_client_admin(db, client.id, staff.id)
    finally:
        db.close()


def test_active_seller_is_authorized_and_can_be_edited_and_listed():
    db, client, _other, admin, _other_admin, _staff = seeded_db()
    try:
        assign(db, client, admin)
        seller = register_stationery_seller(
            db, admin, client.id, name="  Ana  ", whatsapp_number="+51 987 654 321"
        )
        assert authorize_stationery_message(db, client.id, "51987654321").id == seller.id
        updated = update_stationery_seller(
            db, admin, client.id, seller.id, name="Ana María", whatsapp_number="+51 (987) 654-322"
        )
        assert updated.name == "Ana María"
        assert updated.whatsapp_number_normalized == "+51987654322"
        assert [row.id for row in list_stationery_sellers(db, admin, client.id)] == [seller.id]
    finally:
        db.close()


def test_inactive_seller_is_rejected_without_deleting_record():
    db, client, _other, admin, _other_admin, _staff = seeded_db()
    try:
        assign(db, client, admin)
        seller = register_stationery_seller(
            db, admin, client.id, name="Ana", whatsapp_number="+51987654321"
        )
        set_stationery_seller_active(db, admin, client.id, seller.id, is_active=False)
        assert authorize_stationery_message(db, client.id, "+51987654321") is None
        assert db.get(StationeryAuthorizedSeller, seller.id) is seller
        assert seller.is_active is False
    finally:
        db.close()


def test_unknown_and_invalid_numbers_fail_closed():
    db, client, _other, admin, _other_admin, _staff = seeded_db()
    try:
        assign(db, client, admin)
        assert authorize_stationery_message(db, client.id, "+51911111111") is None
        assert authorize_stationery_message(db, client.id, "not-a-phone") is None
        with pytest.raises(InvalidPhoneNumber):
            normalize_e164("001-51987654321")
        with pytest.raises(ValueError):
            StationerySellerCreate(name="Ana", whatsapp_number="123")
    finally:
        db.close()


def test_duplicate_number_is_rejected_within_same_client():
    db, client, _other, admin, _other_admin, _staff = seeded_db()
    try:
        assign(db, client, admin)
        register_stationery_seller(db, admin, client.id, name="Ana", whatsapp_number="+51 987654321")
        with pytest.raises(DuplicateStationerySeller):
            register_stationery_seller(db, admin, client.id, name="Otra", whatsapp_number="51987654321")
    finally:
        db.close()


def test_same_number_is_isolated_between_clients():
    db, first, second, first_admin, second_admin, _staff = seeded_db()
    try:
        assign(db, first, first_admin)
        assign(db, second, second_admin)
        second_seller = register_stationery_seller(
            db, second_admin, second.id, name="Vendedora Dos", whatsapp_number="+51987654321"
        )
        assert authorize_stationery_message(db, first.id, "+51987654321") is None
        assert authorize_stationery_message(db, second.id, "+51987654321").id == second_seller.id
        first_seller = register_stationery_seller(
            db, first_admin, first.id, name="Vendedora Uno", whatsapp_number="+51987654321"
        )
        assert authorize_stationery_message(db, first.id, "+51987654321").id == first_seller.id
    finally:
        db.close()
