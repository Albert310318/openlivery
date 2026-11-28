import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import Base
from app.models import Agency, Client, User
from app.models_stationery import StationeryCatalogAudit, StationeryCatalogItem
from app.routers.stationery import _admin_client, update_item
from app.schemas_stationery import StationeryItemWrite, StationeryPresentationWrite
from app.services.stationery_catalog import activate_catalog, persist_validated_catalog
from app.services.stationery_access import create_stationery_client_admin
from test_stationery_catalog import catalog


def seeded_db():
    engine = create_engine("sqlite+pysqlite:///:memory:")
    event.listen(engine, "connect", lambda connection, _record: connection.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    db = Session(engine)
    agency = Agency(name="Papelería", slug=f"papeleria-{uuid.uuid4()}")
    other_agency = Agency(name="Otra", slug=f"otra-{uuid.uuid4()}")
    db.add_all([agency, other_agency]); db.flush()
    client = Client(agency_id=agency.id, name="Papelería Uno", portal_slug=f"p-{uuid.uuid4()}")
    other = Client(agency_id=other_agency.id, name="Papelería Dos", portal_slug=f"p-{uuid.uuid4()}")
    admin = User(agency_id=agency.id, name="Admin", email=f"a-{uuid.uuid4()}@test.local", password_hash="x", role="admin")
    seller = User(agency_id=agency.id, name="Vendedora", email=f"v-{uuid.uuid4()}@test.local", password_hash="x", role="staff")
    db.add_all([client, other, admin, seller]); db.flush()
    create_stationery_client_admin(db, client.id, admin.id)
    db.commit()
    return db, client, other, admin, seller


def test_only_company_admin_can_manage_and_cannot_cross_tenants():
    db, client, other, admin, seller = seeded_db()
    try:
        assert _admin_client(db, admin, client.id).id == client.id
        with pytest.raises(HTTPException) as denied:
            _admin_client(db, seller, client.id)
        assert denied.value.status_code == 403
        with pytest.raises(HTTPException) as hidden:
            _admin_client(db, admin, other.id)
        assert hidden.value.status_code == 404
    finally:
        db.close()


def test_edit_is_audited_and_active_version_is_immutable():
    db, client, _other, admin, _seller = seeded_db()
    try:
        version = persist_validated_catalog(db, client.id, catalog(
            "catalog.xlsx", ("0001", "Cuaderno", "Marca", "UNI", "4.50", "S")
        ), user_id=admin.id)
        db.commit()
        item = db.scalar(select(StationeryCatalogItem).where(StationeryCatalogItem.catalog_version_id == version.id))
        payload = StationeryItemWrite(
            code="0001", description="Cuaderno editado", brand="Marca", is_available=False,
            presentations=[StationeryPresentationWrite(label="UNI", quantity=1, price="48.00")],
        )
        updated = update_item(item.id, client.id, payload, db, admin)
        assert updated.description == "Cuaderno editado"
        assert updated.availability_source == "N"
        assert [(row.label, row.quantity, str(row.price)) for row in updated.presentations] == [("UNI", 1, "48.0000")]
        audit = db.scalars(select(StationeryCatalogAudit).where(StationeryCatalogAudit.action == "item_updated")).all()
        assert len(audit) == 1 and audit[0].user_id == admin.id
        assert audit[0].details["before"]["description"] == "Cuaderno"

        activate_catalog(db, client.id, version.id, user_id=admin.id); db.commit()
        with pytest.raises(HTTPException) as immutable:
            update_item(item.id, client.id, payload, db, admin)
        assert immutable.value.status_code == 409
    finally:
        db.close()


def test_audit_rejects_cross_tenant_version_reference():
    db, client, other, admin, _seller = seeded_db()
    try:
        version = persist_validated_catalog(db, client.id, catalog(
            "catalog.xlsx", ("A", "Producto", "Marca", "UNI", "1.00", "S")
        ), user_id=admin.id)
        db.commit()
        db.add(StationeryCatalogAudit(
            client_id=other.id,
            catalog_version_id=version.id,
            user_id=admin.id,
            action="invalid_cross_tenant",
            details={},
        ))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    finally:
        db.close()
