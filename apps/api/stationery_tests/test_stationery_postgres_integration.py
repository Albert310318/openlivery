"""End-to-end stationery admin checks against an explicitly disposable PostgreSQL.

This module is skipped unless STATIONERY_TEST_DATABASE_URL is provided.  The
test application registers only the stationery router and never imports the
operational FastAPI application from app.main.
"""

import io
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.database import get_db
from app.deps import get_current_user
from app.models import Agency, Client, User
from app.models_stationery import (
    StationeryCatalogAudit,
    StationeryCatalogItem,
    StationeryCatalogPresentation,
    StationeryCatalogVersion,
)
from app.models_stationery_access import StationeryAuthorizedSeller, StationeryClientAdmin
from app.routers import stationery, stationery_sellers
from app.services.stationery_access import authorize_stationery_message, create_stationery_client_admin


DATABASE_URL = os.getenv("STATIONERY_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="requires an explicitly disposable PostgreSQL URL")


def _synthetic_xlsx(code: str) -> bytes:
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    sheet.append(["LISTA DE PRECIOS"])
    sheet.append(["CODIGO", "DESCRIPCION", "MARCA", "Hay S", "Precio Venta 1", "Precio Venta 2", "Precio Venta 3"])
    sheet.append([code, "Producto concurrente", "Marca", "S", "UNI 1 = 1.00", None, None])
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def test_full_admin_flow_on_disposable_postgres():
    assert DATABASE_URL and "stationery_test" in DATABASE_URL, "refusing a URL not explicitly named as a stationery test database"
    excel_path = Path(os.environ["STATIONERY_TEST_XLSX"])
    assert excel_path.name == "PRECIOS02_CORREGIDO.xlsx"
    excel_bytes = excel_path.read_bytes()

    engine = create_engine(DATABASE_URL, pool_pre_ping=True)
    TestSession = sessionmaker(bind=engine, expire_on_commit=False)
    with TestSession() as db:
        first_agency = Agency(name="Papelería Integral", slug=f"stationery-{uuid.uuid4()}")
        second_agency = Agency(name="Papelería Ajena", slug=f"stationery-{uuid.uuid4()}")
        db.add_all([first_agency, second_agency])
        db.flush()
        first_client = Client(agency_id=first_agency.id, name="Papelería Uno", portal_slug=f"stationery-{uuid.uuid4()}")
        second_client = Client(agency_id=second_agency.id, name="Papelería Dos", portal_slug=f"stationery-{uuid.uuid4()}")
        admin = User(agency_id=first_agency.id, name="Administradora", email=f"admin-{uuid.uuid4()}@test.local", password_hash="x", role="admin")
        seller = User(agency_id=first_agency.id, name="Vendedora", email=f"seller-{uuid.uuid4()}@test.local", password_hash="x", role="staff")
        other_admin = User(agency_id=second_agency.id, name="Otra administradora", email=f"other-{uuid.uuid4()}@test.local", password_hash="x", role="admin")
        db.add_all([first_client, second_client, admin, seller, other_admin])
        db.flush()
        create_stationery_client_admin(db, first_client.id, admin.id)
        create_stationery_client_admin(db, second_client.id, other_admin.id)
        db.commit()

    identity = {"user": admin}
    test_app = FastAPI()
    test_app.include_router(stationery.router, prefix="/api")
    test_app.include_router(stationery_sellers.router, prefix="/api")

    def override_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    def override_user():
        return identity["user"]

    test_app.dependency_overrides[get_db] = override_db
    test_app.dependency_overrides[get_current_user] = override_user
    client = TestClient(test_app)
    first_id = str(first_client.id)
    second_id = str(second_client.id)
    upload = lambda: {"file": ("PRECIOS02_CORREGIDO.xlsx", excel_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}

    # These are the same contracts used by the web panel, but on an isolated app.
    assert "/api/stationery/catalog/preview" in test_app.openapi()["paths"]
    assert "/api/stationery/clients" in test_app.openapi()["paths"]
    assert "/api/stationery/sellers" in test_app.openapi()["paths"]
    assigned = client.get("/api/stationery/clients")
    assert assigned.status_code == 200
    assert assigned.json() == [{"id": first_id, "name": "Papelería Uno"}]
    preview = client.post("/api/stationery/catalog/preview", params={"client_id": first_id}, files=upload())
    assert preview.status_code == 200
    preview_data = preview.json()
    assert preview_data["valid"] is True
    assert preview_data["total_products"] == 3779
    assert preview_data["available_products"] == 2290
    assert preview_data["unavailable_products"] == 1489
    assert preview_data["total_presentations"] == 6510
    assert preview_data["errors"] == []

    imported = client.post("/api/stationery/catalog/import", params={"client_id": first_id}, files=upload())
    assert imported.status_code == 201
    first_version = imported.json()["version"]
    assert first_version["status"] == "validated"
    assert first_version["version_number"] == 1

    # Import never changes the active catalog implicitly.
    inactive = client.get("/api/stationery/catalog", params={"client_id": first_id})
    assert inactive.status_code == 200 and inactive.json()["version"] is None
    with TestSession() as db:
        assert db.scalar(select(func.count()).select_from(StationeryCatalogItem).where(StationeryCatalogItem.client_id == first_client.id)) == 3779
        assert db.scalar(select(func.count()).select_from(StationeryCatalogPresentation).where(StationeryCatalogPresentation.client_id == first_client.id)) == 6510
        assert db.scalar(select(func.count()).select_from(StationeryCatalogItem).where(StationeryCatalogItem.client_id == first_client.id, StationeryCatalogItem.is_available.is_(True))) == 2290
        assert db.scalar(select(func.count()).select_from(StationeryCatalogItem).where(StationeryCatalogItem.client_id == first_client.id, StationeryCatalogItem.is_available.is_(False))) == 1489

    identity["user"] = seller
    assert client.get("/api/stationery/clients").json() == []
    assert client.get("/api/stationery/catalog/versions", params={"client_id": first_id}).status_code == 403
    identity["user"] = other_admin
    assert client.get("/api/stationery/clients").json() == [{"id": second_id, "name": "Papelería Dos"}]
    assert client.get("/api/stationery/catalog/versions", params={"client_id": first_id}).status_code == 404

    # A second company gets its own version sequence and rows.
    other_import = client.post("/api/stationery/catalog/import", params={"client_id": second_id}, files=upload())
    assert other_import.status_code == 201
    assert other_import.json()["version"]["version_number"] == 1
    identity["user"] = admin
    with TestSession() as db:
        assert db.scalar(select(func.count()).select_from(StationeryCatalogItem).where(StationeryCatalogItem.client_id == second_client.id)) == 3779
        assert db.scalar(select(func.count()).select_from(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == first_client.id)) == 1
        assert db.scalar(select(func.count()).select_from(StationeryCatalogVersion).where(StationeryCatalogVersion.client_id == second_client.id)) == 1

    activated = client.post(f"/api/stationery/catalog/versions/{first_version['id']}/activate", params={"client_id": first_id})
    assert activated.status_code == 200 and activated.json()["status"] == "active"
    original = client.get("/api/stationery/catalog", params={"client_id": first_id, "q": "CEL-482"}).json()["items"][0]
    assert original["presentations"] == [{
        **original["presentations"][0], "label": "UNI", "quantity": 1, "price": "9.0000",
    }]

    # Active snapshots are immutable; copy, edit and activate a new one instead.
    active_edit = client.patch(
        f"/api/stationery/catalog/items/{original['id']}", params={"client_id": first_id},
        json={"code": original["code"], "description": "No debe cambiar", "brand": original["brand"], "is_available": True, "presentations": [{"label": "UNI", "quantity": 1, "price": "9.00"}]},
    )
    assert active_edit.status_code == 409
    copied = client.post(f"/api/stationery/catalog/versions/{first_version['id']}/copy", params={"client_id": first_id})
    assert copied.status_code == 201
    second_version = copied.json()
    editable = client.get("/api/stationery/catalog", params={"client_id": first_id, "version_id": second_version["id"], "q": "CEL-482"}).json()["items"][0]
    edited = client.patch(
        f"/api/stationery/catalog/items/{editable['id']}", params={"client_id": first_id},
        json={"code": editable["code"], "description": "TIRA DE ESTRELLA EDITADA", "brand": editable["brand"], "is_available": False, "presentations": [{"label": "UNI", "quantity": 1, "price": "9.00"}]},
    )
    assert edited.status_code == 200 and edited.json()["availability_source"] == "N"
    assert client.post(f"/api/stationery/catalog/versions/{second_version['id']}/activate", params={"client_id": first_id}).status_code == 200
    assert client.get("/api/stationery/catalog", params={"client_id": first_id, "q": "CEL-482"}).json()["items"][0]["description"] == "TIRA DE ESTRELLA EDITADA"

    # Recovering v1 restores its untouched snapshot and archives v2.
    recovered = client.post(f"/api/stationery/catalog/versions/{first_version['id']}/activate", params={"client_id": first_id})
    assert recovered.status_code == 200
    restored = client.get("/api/stationery/catalog", params={"client_id": first_id, "q": "CEL-482"}).json()["items"][0]
    assert restored["description"] == original["description"] and restored["is_available"] is True
    versions = client.get("/api/stationery/catalog/versions", params={"client_id": first_id}).json()
    assert sum(row["status"] == "active" for row in versions) == 1
    assert next(row for row in versions if row["id"] == second_version["id"])["status"] == "archived"

    # Two simultaneous imports allocate different versions under the client lock.
    concurrent_file = _synthetic_xlsx("CONCURRENT-1")
    def import_small():
        local = TestClient(test_app)
        return local.post(
            "/api/stationery/catalog/import", params={"client_id": first_id},
            files={"file": ("small.xlsx", concurrent_file, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(executor.map(lambda _index: import_small(), range(2)))
    assert [response.status_code for response in responses] == [201, 201]
    concurrent_versions = [response.json()["version"] for response in responses]
    assert len({row["version_number"] for row in concurrent_versions}) == 2

    # Concurrent activations are serialized and leave exactly one active snapshot.
    def activate(version_id: str):
        local = TestClient(test_app)
        return local.post(f"/api/stationery/catalog/versions/{version_id}/activate", params={"client_id": first_id})
    with ThreadPoolExecutor(max_workers=2) as executor:
        activation_responses = list(executor.map(activate, [row["id"] for row in concurrent_versions]))
    assert [response.status_code for response in activation_responses] == [200, 200]
    final_versions = client.get("/api/stationery/catalog/versions", params={"client_id": first_id}).json()
    assert sum(row["status"] == "active" for row in final_versions) == 1

    audit = client.get("/api/stationery/catalog/audit", params={"client_id": first_id}).json()
    assert any(row["action"] == "item_updated" and row["user_id"] == str(admin.id) for row in audit)
    with TestSession() as db:
        assert db.scalar(select(func.count()).select_from(StationeryCatalogAudit).where(StationeryCatalogAudit.client_id == second_client.id)) == 1

    # Seller administration uses the same explicit assignment and fails closed.
    created_seller = client.post(
        "/api/stationery/sellers", params={"client_id": first_id},
        json={"name": "Ana", "whatsapp_number": "+51 987 654 321", "is_active": True},
    )
    assert created_seller.status_code == 201
    seller_data = created_seller.json()
    assert set(seller_data) == {
        "id", "client_id", "name", "whatsapp_number_normalized", "is_active",
        "created_at", "updated_at", "created_by_user_id", "updated_by_user_id",
    }
    assert seller_data["whatsapp_number_normalized"] == "+51987654321"
    duplicate = client.post(
        "/api/stationery/sellers", params={"client_id": first_id},
        json={"name": "Duplicada", "whatsapp_number": "51987654321", "is_active": True},
    )
    assert duplicate.status_code == 409
    edited_seller = client.put(
        f"/api/stationery/sellers/{seller_data['id']}", params={"client_id": first_id},
        json={"name": "Ana María", "whatsapp_number": "+51 987 654 322"},
    )
    assert edited_seller.status_code == 200
    assert edited_seller.json()["name"] == "Ana María"
    disabled = client.patch(
        f"/api/stationery/sellers/{seller_data['id']}/status", params={"client_id": first_id},
        json={"is_active": False},
    )
    assert disabled.status_code == 200 and disabled.json()["is_active"] is False
    with TestSession() as db:
        assert authorize_stationery_message(db, first_client.id, "+51987654322") is None
        assert db.get(StationeryAuthorizedSeller, uuid.UUID(seller_data["id"])) is not None

    identity["user"] = seller
    assert client.get("/api/stationery/sellers", params={"client_id": first_id}).status_code == 403
    identity["user"] = other_admin
    assert client.get("/api/stationery/sellers", params={"client_id": first_id}).status_code == 404
    second_seller = client.post(
        "/api/stationery/sellers", params={"client_id": second_id},
        json={"name": "Vendedora ajena", "whatsapp_number": "+51987654322", "is_active": True},
    )
    assert second_seller.status_code == 201
    identity["user"] = admin
    assert client.put(
        f"/api/stationery/sellers/{second_seller.json()['id']}", params={"client_id": first_id},
        json={"name": "No permitido", "whatsapp_number": "+51911111111"},
    ).status_code == 404
    with TestSession() as db:
        assert authorize_stationery_message(db, first_client.id, "+51987654322") is None
        assert authorize_stationery_message(db, second_client.id, "+51987654322") is not None
        db.add(StationeryClientAdmin(client_id=first_client.id, user_id=other_admin.id))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    client.close()
    engine.dispose()
