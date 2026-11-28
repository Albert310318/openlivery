"""Commercial names are editable only inside the authenticated client scope."""

from sqlalchemy import select

from app.models import Client, User
from conftest import TestingSession


def test_client_commercial_name_is_exposed_updated_and_tenant_scoped(authenticated_client):
    current = authenticated_client.get("/api/clients/current")
    assert current.status_code == 200
    client_id = current.json()["id"]

    # The persisted company keeps its canonical name; only its optional trade
    # name is changed through the scoped API endpoint.
    with TestingSession() as db:
        client = db.get(Client, client_id)
        assert client is not None
        client.name = "Papeleria Viteri"
        db.commit()

    updated = authenticated_client.patch(
        f"/api/clients/{client_id}", json={"commercial_name": "Papelería MV"}
    )
    assert updated.status_code == 200
    assert updated.json()["name"] == "Papeleria Viteri"
    assert updated.json()["commercial_name"] == "Papelería MV"
    assert authenticated_client.get("/api/clients/current").json()["commercial_name"] == "Papelería MV"

    with TestingSession() as db:
        user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        assert user is not None
        other = Client(
            agency_id=user.agency_id,
            name="Empresa vecina",
            commercial_name="Nombre ajeno",
            portal_slug="empresa-vecina",
        )
        db.add(other)
        db.commit()
        other_id = str(other.id)

    forbidden = authenticated_client.patch(
        f"/api/clients/{other_id}", json={"commercial_name": "No autorizado"}
    )
    assert forbidden.status_code == 404
