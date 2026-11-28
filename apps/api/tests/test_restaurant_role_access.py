import pytest


@pytest.fixture
def restaurant_owner(client, monkeypatch):
    sent = []
    monkeypatch.setattr("app.services.portal_verification.send_verification_email", lambda email, code: sent.append(code))
    assert client.post(
        "/api/auth/register",
        json={"agency_name": "Agencia Roles", "industry": "restaurante", "name": "Dueño", "email": "owner@roles.com", "password": "contrasena-segura"},
    ).status_code == 201
    assert client.post("/api/portal/email-verification/confirm", json={"code": sent[-1]}).status_code == 200
    owner_login = client.post("/api/auth/unified-login", json={"email": "owner@roles.com", "password": "contrasena-segura"})
    assert owner_login.status_code == 200
    assert owner_login.json()["redirect_to"].startswith("/?client_id=")
    client.verification_codes = sent
    return client


@pytest.mark.parametrize("role", ["cashier", "waiter", "kitchen", "delivery"])
def test_operational_staff_is_limited_to_its_restaurant_panel(restaurant_owner, role):
    client = restaurant_owner
    client_id = client.get("/api/clients/current").json()["id"]
    staff_email = f"{role}@roles.com"
    created = client.post(
        f"/api/restaurants/{client_id}/staff",
        json={"name": role, "email": staff_email, "password": "clave-segura-1", "role": role},
    )
    assert created.status_code == 201

    client.post("/api/auth/logout")
    login = client.post("/api/auth/login", json={"email": staff_email, "password": "clave-segura-1"})
    assert login.status_code == 200
    assert "verification_type" not in login.json()
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["restaurant_role"] == role
    assert me.json()["restaurant_client_id"] == client_id

    client.post("/api/auth/logout")
    unified_login = client.post("/api/auth/unified-login", json={"email": staff_email, "password": "clave-segura-1"})
    assert unified_login.status_code == 200
    assert unified_login.json()["redirect_to"] == f"/orders?client_id={client_id}"

    assert client.get("/api/restaurants/{}/orders".format(client_id)).status_code == 200
    assert client.get("/api/restaurants/{}/menu".format(client_id)).status_code == 200
    assert client.get("/api/dashboard").status_code == 403
    assert client.get("/api/agents").status_code == 403
    assert client.get("/api/clients/{}".format(client_id)).status_code == 403


def test_local_unverified_waiter_can_login_without_sending_code(restaurant_owner, monkeypatch):
    from app.models import User
    from conftest import TestingSession

    client = restaurant_owner
    client_id = client.get("/api/clients/current").json()["id"]
    created = client.post(
        f"/api/restaurants/{client_id}/staff",
        json={"name": "Mesero sin verificar", "email": "waiter-unverified@roles.com", "password": "clave-segura-1", "role": "waiter"},
    )
    assert created.status_code == 201
    user_id = created.json()["user_id"]
    with TestingSession() as db:
        assert db.get(User, user_id).email_verification_pending is True

    attempted_codes = []

    def fail_if_email_is_attempted(*args):
        attempted_codes.append(True)
        raise AssertionError("login should not send an email in local development")

    monkeypatch.setattr("app.services.portal_verification.send_verification_email", fail_if_email_is_attempted)
    client.post("/api/auth/logout")
    login = client.post("/api/auth/unified-login", json={"email": "waiter-unverified@roles.com", "password": "clave-segura-1"})
    assert login.status_code == 200
    assert login.json()["redirect_to"] == f"/orders?client_id={client_id}"
    assert attempted_codes == []
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["restaurant_role"] == "waiter"
    assert me.json()["restaurant_client_id"] == client_id
    assert client.get("/api/agents").status_code == 403


def test_restaurant_admin_navigation_and_tenant_isolation(restaurant_owner):
    from sqlalchemy import select

    from app.models import Agent, Client, Conversation, Lead, User
    from app.models_restaurant import RestaurantStaff
    from conftest import TestingSession

    client = restaurant_owner
    own_client_id = client.get("/api/clients/current").json()["id"]
    with TestingSession() as db:
        own_client = db.get(Client, own_client_id)
        owner = db.scalar(select(User).where(User.email == "owner@roles.com"))
        db.add(RestaurantStaff(client_id=own_client.id, user_id=owner.id, role="admin"))
        other_client = Client(
            agency_id=own_client.agency_id,
            name="Otra Pyme",
            industry="restaurante",
            portal_slug="otra-pyme",
        )
        db.add(other_client)
        db.flush()
        other_agent = Agent(agency_id=own_client.agency_id, client_id=other_client.id, name="Agente ajeno")
        db.add(other_agent)
        db.flush()
        db.add(Conversation(agency_id=own_client.agency_id, client_id=other_client.id, agent_id=other_agent.id))
        db.add(Lead(agency_id=own_client.agency_id, client_id=other_client.id, agent_id=other_agent.id, name="Lead ajeno"))
        db.commit()
        other_client_id = str(other_client.id)
        other_agent_id = str(other_agent.id)

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["restaurant_role"] == "admin"
    assert client.get("/api/agents").status_code == 200
    assert all(row["client_id"] == own_client_id for row in client.get("/api/agents").json())
    assert client.get(f"/api/agents/{other_agent_id}").status_code == 404
    assert client.get(f"/api/clients/{other_client_id}").status_code in {403, 404}
    assert client.get(f"/api/conversations?client_id={other_client_id}").json() == []
    assert client.get(f"/api/leads?client_id={other_client_id}").json() == []
    assert client.get(f"/api/whatsapp/channels/{other_client_id}").status_code in {404, 403}
    assert client.get("/api/agency").status_code == 403
    assert client.get("/api/providers").status_code == 403


def test_restaurant_admin_can_configure_its_own_whatsapp_channel(restaurant_owner):
    from sqlalchemy import select

    from app.models import Agent, Client, User
    from conftest import TestingSession

    client = restaurant_owner
    client_id = client.get("/api/clients/current").json()["id"]
    with TestingSession() as db:
        owner = db.scalar(select(User).where(User.email == "owner@roles.com"))
        restaurant = db.get(Client, client_id)
        assert owner is not None and restaurant is not None
        agent = Agent(agency_id=restaurant.agency_id, client_id=restaurant.id, name="Agente restaurante")
        db.add(agent)
        db.commit()
        agent_id = str(agent.id)

    configured = client.put(f"/api/whatsapp/channels/{client_id}", json={"agent_id": agent_id})
    assert configured.status_code == 200
    assert configured.json()["client_id"] == client_id
    assert configured.json()["agent_id"] == agent_id
    assert client.get(f"/api/whatsapp/channels/{client_id}").status_code == 200


def test_restaurant_admin_can_view_an_active_staff_panel_without_impersonating(restaurant_owner):
    client = restaurant_owner
    client_id = client.get("/api/clients/current").json()["id"]
    created = client.post(
        f"/api/restaurants/{client_id}/staff",
        json={"name": "Mesero visible", "email": "mesero-visible@roles.com", "password": "clave-segura-1", "role": "waiter"},
    )
    assert created.status_code == 201
    staff_id = created.json()["id"]

    panel = client.get(
        f"/api/restaurants/{client_id}/orders",
        params={"view_as_role": "waiter", "view_as_staff_id": staff_id},
    )
    assert panel.status_code == 200

    invalid_role = client.get(
        f"/api/restaurants/{client_id}/orders",
        params={"view_as_role": "kitchen", "view_as_staff_id": staff_id},
    )
    assert invalid_role.status_code == 404

    client.post("/api/auth/logout")
    assert client.post("/api/auth/login", json={"email": "mesero-visible@roles.com", "password": "clave-segura-1"}).status_code == 200
    denied = client.get(
        f"/api/restaurants/{client_id}/orders",
        params={"view_as_role": "waiter", "view_as_staff_id": staff_id},
    )
    assert denied.status_code == 403


def test_vendiq_admin_keeps_platform_access(client):
    from app.models import Agency, Client, User
    from app.security import hash_password
    from conftest import TestingSession

    with TestingSession() as db:
        agency = Agency(name="AYV", slug="ayv")
        db.add(agency)
        db.flush()
        db.add(User(agency_id=agency.id, name="AYV", email="root@ayv.pe", password_hash=hash_password("clave-segura-1"), role="admin", is_vendiq_admin=True))
        db.add(Client(agency_id=agency.id, name="Pollería Campos", industry="restaurante", portal_slug="polleria-campos"))
        db.commit()
    assert client.post("/api/auth/login", json={"email": "root@ayv.pe", "password": "clave-segura-1"}).status_code == 200
    me = client.get("/api/auth/me")
    assert me.json()["is_vendiq_admin"] is True
    assert me.json()["restaurant_role"] is None
    assert me.json()["restaurant_client_id"] is None
    client.post("/api/auth/logout")
    unified_login = client.post("/api/auth/unified-login", json={"email": "root@ayv.pe", "password": "clave-segura-1"})
    assert unified_login.status_code == 200
    assert unified_login.json()["redirect_to"] == "/"
    assert client.get("/api/dashboard").status_code == 200
    assert client.get("/api/agents").status_code == 200


def test_waiter_order_scope_applies_to_lists_details_mutations_and_table_accounts(restaurant_owner):
    client = restaurant_owner
    client_id = client.get("/api/clients/current").json()["id"]
    assert client.patch(
        f"/api/restaurants/{client_id}/modalities", json={"dine_in_enabled": True}
    ).status_code == 200
    category = client.post(f"/api/restaurants/{client_id}/menu/categories", json={"name": "Platos"}).json()
    product = client.post(
        f"/api/restaurants/{client_id}/menu/products",
        json={"category_id": category["id"], "name": "Menú", "price": "12.00"},
    ).json()
    for name, email in (("Mesero Uno", "waiter-one@roles.com"), ("Mesero Dos", "waiter-two@roles.com")):
        assert client.post(
            f"/api/restaurants/{client_id}/staff",
            json={"name": name, "email": email, "password": "clave-segura-1", "role": "waiter"},
        ).status_code == 201

    orders = {}
    for email, table in (("waiter-one@roles.com", "1"), ("waiter-two@roles.com", "2")):
        client.post("/api/auth/logout")
        assert client.post("/api/auth/login", json={"email": email, "password": "clave-segura-1"}).status_code == 200
        response = client.post(
            f"/api/restaurants/{client_id}/orders",
            json={"table_number": table, "items": [{"product_id": product["id"], "quantity": 1}]},
        )
        assert response.status_code == 201, response.text
        orders[email] = response.json()

    client.post("/api/auth/logout")
    assert client.post(
        "/api/auth/login", json={"email": "waiter-one@roles.com", "password": "clave-segura-1"}
    ).status_code == 200
    own = orders["waiter-one@roles.com"]
    foreign = orders["waiter-two@roles.com"]
    listed = client.get(f"/api/restaurants/{client_id}/orders")
    assert listed.status_code == 200
    assert {row["id"] for row in listed.json()} == {own["id"]}
    assert client.get(f"/api/restaurants/{client_id}/orders/{own['id']}").status_code == 200
    assert client.get(f"/api/restaurants/{client_id}/orders/{foreign['id']}").status_code == 404
    assert client.patch(
        f"/api/restaurants/{client_id}/orders/{foreign['id']}/status", json={"status": "served"}
    ).status_code == 404
    assert client.patch(
        f"/api/restaurants/{client_id}/orders/{foreign['id']}/items/{foreign['items'][0]['id']}",
        json={"quantity": 2},
    ).status_code == 404
    accounts = client.get(f"/api/restaurants/{client_id}/table-accounts")
    assert accounts.status_code == 200
    assert {row["table_number"] for row in accounts.json()} == {"1"}
    assert {order["id"] for row in accounts.json() for order in row["orders"]} == {own["id"]}


def test_delivery_sees_only_dispatch_data_for_eligible_local_orders(restaurant_owner):
    from decimal import Decimal

    from app.models_orders import RestaurantOrder
    from conftest import TestingSession

    client = restaurant_owner
    client_id = client.get("/api/clients/current").json()["id"]
    assert client.post(
        f"/api/restaurants/{client_id}/staff",
        json={"name": "Repartidor", "email": "delivery@roles.com", "password": "clave-segura-1", "role": "delivery"},
    ).status_code == 201
    with TestingSession() as db:
        delivery = RestaurantOrder(
            client_id=client_id,
            order_number="ORD-DELIVERY-SCOPE",
            source="whatsapp",
            modality="delivery",
            customer_name="Cliente",
            customer_phone="999999999",
            address="Dirección de entrega",
            subtotal=Decimal("25.00"),
            total=Decimal("30.00"),
            order_status="ready",
            payment_status="confirmed",
            payment_reference="referencia-secreta",
        )
        pickup = RestaurantOrder(
            client_id=client_id,
            order_number="ORD-PICKUP-SCOPE",
            source="whatsapp",
            modality="pickup",
            subtotal=Decimal("10.00"),
            total=Decimal("10.00"),
            order_status="ready",
            payment_status="confirmed",
        )
        db.add_all([delivery, pickup])
        db.commit()
        delivery_id, pickup_id = str(delivery.id), str(pickup.id)

    client.post("/api/auth/logout")
    assert client.post(
        "/api/auth/login", json={"email": "delivery@roles.com", "password": "clave-segura-1"}
    ).status_code == 200
    listed = client.get(f"/api/restaurants/{client_id}/orders")
    assert listed.status_code == 200
    assert {row["id"] for row in listed.json()} == {delivery_id}
    assert "total" not in listed.json()[0]
    assert "payment_reference" not in listed.json()[0]
    detail = client.get(f"/api/restaurants/{client_id}/orders/{delivery_id}")
    assert detail.status_code == 200
    assert detail.json()["address"] == "Dirección de entrega"
    assert "total" not in detail.json()
    assert "payment_reference" not in detail.json()
    assert "conversation_id" not in detail.json()
    assert client.get(f"/api/restaurants/{client_id}/orders/{pickup_id}").status_code == 404
    assert client.patch(
        f"/api/restaurants/{client_id}/orders/{pickup_id}/status", json={"status": "on_the_way"}
    ).status_code == 404


def test_restaurant_and_company_boundaries_and_ambiguous_admin_selection(restaurant_owner):
    from decimal import Decimal

    from sqlalchemy import select

    from app.models import Agency, Client, User
    from app.models_orders import RestaurantOrder
    from conftest import TestingSession

    client = restaurant_owner
    own_client_id = client.get("/api/clients/current").json()["id"]
    staff = client.post(
        f"/api/restaurants/{own_client_id}/staff",
        json={"name": "Mesero Aislado", "email": "isolated@roles.com", "password": "clave-segura-1", "role": "waiter"},
    ).json()
    with TestingSession() as db:
        owner = db.scalar(select(User).where(User.email == "owner@roles.com"))
        same_company = Client(agency_id=owner.agency_id, name="Segundo Restaurante", industry="restaurante", portal_slug="segundo-restaurante")
        other_agency = Agency(name="Otra Empresa", slug="otra-empresa")
        db.add_all([same_company, other_agency])
        db.flush()
        other_company = Client(agency_id=other_agency.id, name="Restaurante Ajeno", industry="restaurante", portal_slug="restaurante-ajeno")
        db.add(other_company)
        db.flush()
        same_company_order = RestaurantOrder(
            client_id=same_company.id,
            order_number="ORD-OTHER-RESTAURANT",
            source="whatsapp",
            modality="pickup",
            subtotal=Decimal("10.00"),
            total=Decimal("10.00"),
        )
        other_company_order = RestaurantOrder(
            client_id=other_company.id,
            order_number="ORD-OTHER-COMPANY",
            source="whatsapp",
            modality="pickup",
            subtotal=Decimal("10.00"),
            total=Decimal("10.00"),
        )
        db.add_all([same_company_order, other_company_order])
        db.commit()
        same_company_id, other_company_id = str(same_company.id), str(other_company.id)
        same_company_order_id, other_company_order_id = str(same_company_order.id), str(other_company_order.id)

    client.post("/api/auth/logout")
    assert client.post(
        "/api/auth/login", json={"email": "isolated@roles.com", "password": "clave-segura-1"}
    ).status_code == 200
    assert client.get(f"/api/restaurants/{same_company_id}/orders/{same_company_order_id}").status_code == 404
    assert client.get(f"/api/restaurants/{own_client_id}/orders/{same_company_order_id}").status_code == 404
    assert client.get(f"/api/restaurants/{other_company_id}/orders/{other_company_order_id}").status_code == 404
    assert client.get(f"/api/restaurants/{own_client_id}/orders/{other_company_order_id}").status_code == 404

    client.post("/api/auth/logout")
    assert client.post(
        "/api/auth/login", json={"email": "isolated@roles.com", "password": "clave-segura-1"}
    ).status_code == 200
    assert client.get(f"/api/restaurants/{same_company_id}/orders").status_code == 404
    assert client.get(f"/api/restaurants/{other_company_id}/orders").status_code == 404

    client.post("/api/auth/logout")
    assert client.post(
        "/api/auth/login", json={"email": "owner@roles.com", "password": "contrasena-segura"}
    ).status_code == 200
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["restaurant_client_id"] is None
    assert me.json()["restaurant_role"] is None
    assert client.get(f"/api/restaurants/{own_client_id}/orders").status_code == 404
