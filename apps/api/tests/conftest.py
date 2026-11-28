import os

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

runtime_database_url = os.getenv("DATABASE_URL", "")
test_database_url = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://openlivery:openlivery@localhost:5432/openlivery_test",
)
parsed_test_database = make_url(test_database_url)
if not parsed_test_database.database or not parsed_test_database.database.endswith("_test"):
    raise RuntimeError("TEST_DATABASE_URL debe apuntar a una base aislada cuyo nombre termine en _test")
if runtime_database_url and make_url(runtime_database_url).render_as_string(hide_password=True) == parsed_test_database.render_as_string(hide_password=True):
    raise RuntimeError("TEST_DATABASE_URL no puede ser la misma base configurada para la aplicación")
os.environ["DATABASE_URL"] = test_database_url
os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
os.environ.setdefault("TRIAL_ACTIVATION_ELIGIBLE_SINCE", "2026-01-01T00:00:00+00:00")

from app.database import Base, engine as app_engine, get_db  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Client, User, now_utc  # noqa: E402


# Do not retain PostgreSQL connections between tests.  A TestClient request and
# direct ORM helper can otherwise return different transactional connections to
# a QueuePool; a leaked request transaction then blocks cleanup of the next
# test.  Each test connection must be physically closed after rollback.
test_engine = create_engine(
    os.environ["DATABASE_URL"],
    pool_pre_ping=True,
    poolclass=NullPool,
)
TestingSession = sessionmaker(
    bind=test_engine,
    autoflush=False,
    expire_on_commit=False,
    # Route handlers call commit().  Within an outer test transaction, turn
    # those commits into savepoint releases so the fixture can roll everything
    # back without any DDL or TRUNCATE between individual tests.
    join_transaction_mode="create_savepoint",
)


def override_get_db():
    db = TestingSession()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


def _truncate_test_database() -> None:
    """Reset residual data once at suite startup, outside per-test lifecycles."""
    table_names = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    if not table_names:
        return
    with test_engine.begin() as connection:
        connection.execute(text(f"TRUNCATE TABLE {table_names} RESTART IDENTITY CASCADE"))


@pytest.fixture(scope="session", autouse=True)
def initialize_test_database():
    Base.metadata.create_all(test_engine)
    # The activation-evidence migration deliberately forbids both DELETE and
    # TRUNCATE.  A caller may provide a newly-created disposable database,
    # which is already empty and therefore needs no reset.
    if os.getenv("TEST_DATABASE_FRESH") != "1":
        _truncate_test_database()
    yield
    app_engine.dispose()
    test_engine.dispose()


@pytest.fixture(autouse=True)
def isolate_database(monkeypatch):
    # Never inherit staging/production behavior from the container. These
    # settings keep first-run registration local (no real SMTP delivery) while
    # the database guard above guarantees all destructive setup is test-only.
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "development")
    monkeypatch.setattr(settings, "frontend_url", "http://localhost:3000")
    monkeypatch.setattr(settings, "allow_multi_agency", False)
    monkeypatch.setattr(settings, "rate_limit_enabled", False)
    # Provider readiness tests must never inherit real staging credentials.
    for field in (
        "meta_app_id", "meta_app_secret", "meta_redirect_uri", "meta_graph_api_version",
        "instagram_client_id", "instagram_client_secret", "instagram_redirect_uri", "instagram_api_version",
        "tiktok_client_key", "tiktok_client_secret", "tiktok_redirect_uri",
    ):
        monkeypatch.setattr(settings, field, "")
    # Every request and direct ORM helper in this test joins one outer
    # transaction.  A route-level commit only releases a savepoint; rollback
    # below resets the database without acquiring DDL or TRUNCATE locks.
    app_engine.dispose()
    connection = test_engine.connect()
    transaction = connection.begin()
    TestingSession.configure(bind=connection)
    try:
        yield
    finally:
        app.dependency_overrides.clear()
        if transaction.is_active:
            transaction.rollback()
        connection.close()
        TestingSession.configure(bind=test_engine)
        app_engine.dispose()


@pytest.fixture
def client():
    app.dependency_overrides[get_db] = override_get_db
    # Staging correctly issues Secure session cookies. Use an HTTPS test origin
    # so httpx applies the same browser rule and sends the cookie on subsequent
    # authenticated requests instead of silently dropping it over HTTP.
    try:
        with TestClient(app, base_url="https://testserver") as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def authenticated_client(client: TestClient):
    response = client.post(
        "/api/auth/register",
        json={
            "agency_name": "Agencia Prisma",
            "name": "Ana Admin",
            "email": "ana@prisma.com",
            "password": "contrasena-segura",
        },
    )
    assert response.status_code == 201
    assert client.cookies.get("access_token")
    # Tests using production-like callback domains must exercise an actually
    # verified account; otherwise get_current_user correctly rejects the
    # pending first-run registration as soon as frontend_url stops being local.
    with TestingSession() as db:
        user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        assert user is not None
        owner = db.scalar(select(Client).where(
            Client.agency_id == user.agency_id,
            Client.portal_email == user.email,
        ))
        assert owner is not None
        user.email_verification_pending = False
        owner.portal_email_verified_at = now_utc()
        db.commit()
    return client


@pytest.fixture
def global_admin_client(authenticated_client: TestClient):
    """Use an explicit AYV global admin only in tests creating extra clients.

    Normal authenticated users must remain unable to create arbitrary clients;
    this fixture models the legitimate platform-admin path instead of weakening
    the endpoint or promoting the shared normal-user fixture.
    """
    with TestingSession() as db:
        user = db.scalar(select(User).where(User.email == "ana@prisma.com"))
        assert user is not None
        user.is_vendiq_admin = True
        initial_client = db.scalar(select(Client).where(Client.agency_id == user.agency_id))
        assert initial_client is not None
        initial_client.portal_email_verified_at = now_utc()
        db.commit()
    return authenticated_client
