"""
Test setup: every test gets a brand-new SQLite database, so tests never affect
each other and you don't need Postgres running to test.

Each logged-in person gets their OWN HTTP client (own cookie jar), just like
separate browsers.
"""
import os

os.environ.setdefault("JWT_SECRET", "test-secret-that-is-long-enough-for-hs256")
os.environ.setdefault("BCRYPT_ROUNDS", "4")

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.database import Base, get_db
from app.main import app

PASSWORD = "correct-horse-battery"


@pytest.fixture
async def session_factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'test.db'}")

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_db():
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = override_get_db
    yield factory
    app.dependency_overrides.clear()
    await engine.dispose()


@pytest.fixture
async def new_client(session_factory):
    """Factory: `await new_client()` gives a fresh, logged-out client."""
    clients: list[AsyncClient] = []

    async def make() -> AsyncClient:
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        return client

    yield make
    for c in clients:
        await c.aclose()


async def register_firm(new_client, firm="Smith & Lee LLP", email="admin@smithlee.com"):
    client = await new_client()
    r = await client.post("/api/auth/register-firm", json={
        "firm_name": firm, "full_name": "Ada Admin", "email": email, "password": PASSWORD,
    })
    assert r.status_code == 201, r.text
    return client, r.json()


async def add_user(admin_client, email, role, name=None):
    r = await admin_client.post("/api/users", json={
        "email": email, "full_name": name or email.split("@")[0].title(),
        "role": role, "temporary_password": PASSWORD,
    })
    assert r.status_code == 201, r.text
    return r.json()


async def login(new_client, email):
    client = await new_client()
    r = await client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return client


@pytest.fixture
async def firm(new_client):
    """
    A ready-made firm:
      admin, two partners (Paula leads matter "Acme v. Globex"), an associate on
      the team, a paralegal NOT on the team, plus a separate rival firm.
    """
    admin, _ = await register_firm(new_client)
    paula = await add_user(admin, "paula@smithlee.com", "partner", "Paula Partner")
    peter = await add_user(admin, "peter@smithlee.com", "partner", "Peter Partner")
    alex = await add_user(admin, "alex@smithlee.com", "associate", "Alex Associate")
    pam = await add_user(admin, "pam@smithlee.com", "paralegal", "Pam Paralegal")

    paula_c = await login(new_client, "paula@smithlee.com")
    r = await paula_c.post("/api/matters", json={
        "matter_number": "2026-001", "name": "Acme v. Globex", "client_name": "Acme Corp",
    })
    assert r.status_code == 201, r.text
    matter = r.json()
    r = await paula_c.post(f"/api/matters/{matter['id']}/members", json={"user_id": alex["id"]})
    assert r.status_code == 201, r.text

    rival_admin, _ = await register_firm(new_client, "Rival LLP", "admin@rival.com")

    return {
        "admin": admin,
        "paula": paula_c, "paula_user": paula,
        "peter": await login(new_client, "peter@smithlee.com"), "peter_user": peter,
        "alex": await login(new_client, "alex@smithlee.com"), "alex_user": alex,
        "pam": await login(new_client, "pam@smithlee.com"), "pam_user": pam,
        "rival_admin": rival_admin,
        "matter": matter,
    }
