import hashlib
import inspect as python_inspect

import pytest
from app.database import IS_SQLITE, Base, get_db
from app.main import app
from app.models.organization import Organization
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

TEST_API_KEY = "am_test_key_for_ci"
TEST_API_KEY_HASH = hashlib.sha256(TEST_API_KEY.encode()).hexdigest()

if IS_SQLITE:
    # StaticPool ensures all engine.connect() calls share the same underlying
    # SQLite connection, so tables created in setup_db are visible to every
    # session used during the test (including those spawned by TestClient).
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
else:
    # A PostgreSQL DATABASE_URL means the suite runs against that database, with the schema
    # built by the real Alembic migrations, so the PostgreSQL SQL paths are actually exercised.
    from app.database import engine
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


@pytest.fixture(scope="session", autouse=True)
def _postgres_schema():
    if IS_SQLITE:
        yield
        return
    import os

    from alembic import command
    from alembic.config import Config

    # The suite wipes the whole schema, so it must never be pointed at real data by accident.
    if os.environ.get("AGENTMETRICS_TEST_DB_RESET") != "1":
        pytest.exit(
            "Refusing to run against PostgreSQL: the tests drop and recreate the public schema. "
            "Set AGENTMETRICS_TEST_DB_RESET=1 to confirm DATABASE_URL points at a disposable database.",
            returncode=2,
        )

    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(Config("alembic.ini"), "head")
    yield


@pytest.fixture(autouse=True)
def setup_db():
    if IS_SQLITE:
        Base.metadata.create_all(bind=engine)
        yield
        Base.metadata.drop_all(bind=engine)
        return
    yield
    tables = [t for t in inspect(engine).get_table_names() if t != "alembic_version"]
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE "
                + ", ".join(f'"{t}"' for t in tables)
                + " RESTART IDENTITY CASCADE"
            )
        )


# Follow-up alert evaluations run on real timers. Tests that care schedule and run them by hand.
@pytest.fixture(autouse=True)
def no_real_followup_timers(monkeypatch):
    from app.services import alert_service

    monkeypatch.setattr(alert_service, "_schedule_followup", lambda org_id, delay: None)
    alert_service._pending_followup.clear()
    yield
    alert_service._pending_followup.clear()


@pytest.fixture(autouse=True)
def reset_auth_throttle():
    from app.core import auth_throttle

    auth_throttle.reset_all()
    yield
    auth_throttle.reset_all()


@pytest.fixture
def db():
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


# Seed the default organization with a known test API key.
@pytest.fixture
def org(db):
    organization = Organization(
        email="test@example.com",
        company_name="Test Co",
        plan="free",
        sdk_key_hash=TEST_API_KEY_HASH,
    )
    db.add(organization)
    db.commit()
    db.refresh(organization)
    return organization


@pytest.fixture
def client(db, org):
    def override_get_db():
        try:
            yield db
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, headers={"Authorization": f"Bearer {TEST_API_KEY}"}) as c:
        yield c
    app.dependency_overrides.clear()


# A test that opens the application's own database session instead of taking the fixture.
def _opens_its_own_session(item: pytest.Item) -> bool:
    test = getattr(item, "obj", None)
    if test is None:
        return False
    try:
        return "SessionLocal" in python_inspect.getsource(test)
    except (TypeError, OSError):
        return False


# Label every test from what it needs, so `pytest -m unit` stays fast and CI can leave out the
# end-to-end tests on pull requests. A test that carries its own marker keeps it.
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if any(item.get_closest_marker(name) for name in ("unit", "integration", "e2e")):
            continue
        uses = set(getattr(item, "fixturenames", ()))
        if "test_live" in item.nodeid:
            item.add_marker(pytest.mark.e2e)
        elif {"client", "db", "org"} & uses or "migrations" in item.nodeid:
            item.add_marker(pytest.mark.integration)
        elif _opens_its_own_session(item):
            item.add_marker(pytest.mark.integration)
        else:
            item.add_marker(pytest.mark.unit)
