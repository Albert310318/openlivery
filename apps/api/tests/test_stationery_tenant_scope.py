from sqlalchemy import select

from app.models import Agent, Client, User
from app.models_stationery_access import StationeryClientAdmin
from app.security import hash_password

from conftest import TestingSession


def test_stationery_admin_never_falls_back_to_a_restaurant(client, authenticated_client):
    """An explicit stationery assignment wins over the legacy restaurant fallback."""
    with TestingSession() as db:
        user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        stationery = db.scalar(select(Client).where(Client.agency_id == user.agency_id))
        assert user is not None and stationery is not None
        restaurant = Client(
            agency_id=user.agency_id,
            name="Pollería de prueba",
            industry="restaurante",
            portal_slug="polleria-de-prueba",
        )
        db.add(restaurant)
        db.flush()
        db.add(StationeryClientAdmin(client_id=stationery.id, user_id=user.id))
        db.add_all([
            Agent(agency_id=user.agency_id, client_id=stationery.id, name="Agente Papelería"),
            Agent(agency_id=user.agency_id, client_id=restaurant.id, name="Agente Restaurante"),
        ])
        db.commit()
        stationery_id, restaurant_id = str(stationery.id), str(restaurant.id)

    me = authenticated_client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["access_profile"] == "stationery"
    assert me.json()["restaurant_client_id"] is None
    assert me.json()["stationery_client_ids"] == [stationery_id]
    assert me.json()["stationery_client_name"] == "Papeleria MV"

    current = authenticated_client.get("/api/clients/current")
    assert current.status_code == 200
    assert current.json()["id"] == stationery_id
    assert authenticated_client.get(f"/api/clients/{restaurant_id}").status_code == 404

    agents = authenticated_client.get("/api/agents")
    assert agents.status_code == 200
    assert [row["name"] for row in agents.json()] == ["Agente Papelería"]

    # Restaurant APIs remain unavailable even when a restaurant belongs to the
    # same agency, and direct tenant selection cannot bypass the scope.
    assert authenticated_client.get(f"/api/restaurants/{restaurant_id}/orders").status_code == 404
    assert authenticated_client.get(f"/api/marketing/dashboard?client_id={restaurant_id}").status_code == 404


def test_stationery_routes_require_authentication(client):
    assert client.get("/api/stationery/clients").status_code == 401


def test_stationery_routes_enforce_client_scope(authenticated_client):
    with TestingSession() as db:
        user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        stationery = db.scalar(select(Client).where(Client.agency_id == user.agency_id))
        assert user is not None and stationery is not None
        other = Client(
            agency_id=user.agency_id,
            name="Otra Papelería",
            industry="papeleria",
            portal_slug="otra-papeleria",
        )
        db.add(other)
        db.flush()
        db.add(StationeryClientAdmin(client_id=stationery.id, user_id=user.id))
        db.commit()
        stationery_id, other_id = str(stationery.id), str(other.id)

    assigned = authenticated_client.get("/api/stationery/clients")
    assert assigned.status_code == 200
    assert [row["id"] for row in assigned.json()] == [stationery_id]

    assert authenticated_client.get(
        f"/api/stationery/catalog/versions?client_id={stationery_id}"
    ).status_code == 200
    assert authenticated_client.get(
        f"/api/stationery/catalog/versions?client_id={other_id}"
    ).status_code == 404


def test_stationery_whatsapp_channel_requires_the_assigned_client_administrator(authenticated_client):
    """A stationery admin can configure only its own channel and own agents."""
    with TestingSession() as db:
        admin = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        stationery = db.scalar(select(Client).where(Client.agency_id == admin.agency_id))
        assert admin is not None and stationery is not None
        other = Client(
            agency_id=admin.agency_id,
            name="Otra Papelería",
            industry="papeleria",
            portal_slug="otra-papeleria-whatsapp",
        )
        other_admin = User(
            agency_id=admin.agency_id,
            name="Admin ajena",
            email="admin-ajena@prisma.com",
            password_hash=hash_password("clave-segura-1"),
            role="admin",
        )
        seller_user = User(
            agency_id=admin.agency_id,
            name="Vendedora sin panel",
            email="vendedora@prisma.com",
            password_hash=hash_password("clave-segura-1"),
            role="staff",
        )
        db.add_all([other, other_admin, seller_user])
        db.flush()
        own_agent = Agent(agency_id=admin.agency_id, client_id=stationery.id, name="Asesora Comercial")
        other_agent = Agent(agency_id=admin.agency_id, client_id=other.id, name="Agente ajeno")
        db.add_all([own_agent, other_agent])
        db.add_all([
            StationeryClientAdmin(client_id=stationery.id, user_id=admin.id),
            StationeryClientAdmin(client_id=other.id, user_id=other_admin.id),
        ])
        db.commit()
        stationery_id, other_id = str(stationery.id), str(other.id)
        own_agent_id, other_agent_id = str(own_agent.id), str(other_agent.id)

    configured = authenticated_client.put(
        f"/api/whatsapp/channels/{stationery_id}", json={"agent_id": own_agent_id}
    )
    assert configured.status_code == 200
    assert configured.json()["client_id"] == stationery_id
    assert configured.json()["agent_id"] == own_agent_id
    assert authenticated_client.put(
        f"/api/whatsapp/channels/{stationery_id}", json={"agent_id": other_agent_id}
    ).status_code == 400

    authenticated_client.post("/api/auth/logout")
    assert authenticated_client.post(
        "/api/auth/login", json={"email": "admin-ajena@prisma.com", "password": "clave-segura-1"}
    ).status_code == 200
    assert authenticated_client.get(f"/api/whatsapp/channels/{stationery_id}").status_code == 404
    assert authenticated_client.put(
        f"/api/whatsapp/channels/{stationery_id}", json={"agent_id": own_agent_id}
    ).status_code == 404

    authenticated_client.post("/api/auth/logout")
    assert authenticated_client.post(
        "/api/auth/login", json={"email": "vendedora@prisma.com", "password": "clave-segura-1"}
    ).status_code == 200
    assert authenticated_client.get(f"/api/whatsapp/channels/{stationery_id}").status_code == 403
    assert authenticated_client.get(f"/api/whatsapp/channels/{other_id}").status_code == 403


def test_global_admin_can_configure_a_stationery_qr_channel_with_its_own_agent(global_admin_client):
    with TestingSession() as db:
        admin = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        client = db.scalar(select(Client).where(Client.agency_id == admin.agency_id))
        assert admin is not None and client is not None
        agent = Agent(agency_id=client.agency_id, client_id=client.id, name="Agente del cliente")
        db.add(agent)
        db.commit()
        client_id, agent_id = str(client.id), str(agent.id)

    response = global_admin_client.put(
        f"/api/whatsapp/channels/{client_id}", json={"agent_id": agent_id}
    )
    assert response.status_code == 200
    assert response.json()["client_id"] == client_id
    assert response.json()["agent_id"] == agent_id
