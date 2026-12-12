import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.auth.passwords import PasswordHasher
from app.config import Settings
from app.main import create_app

TEST_JWT_SECRET = "test-secret-key-with-at-least-32-chars"
TEST_INBOUND_WEBHOOK_SECRET = "test-inbound-webhook-secret-32-chars"


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


@pytest.fixture
async def migrated_db_url(test_database_url: str, ensure_test_database: None) -> AsyncIterator[str]:
    _ = ensure_test_database
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", test_database_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    engine = create_async_engine(test_database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("TRUNCATE TABLE user_preferences, refresh_tokens, users CASCADE")
            )
        yield test_database_url
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("TRUNCATE TABLE user_preferences, refresh_tokens, users CASCADE")
            )
        await engine.dispose()


async def _insert_user(
    database_url: str,
    *,
    email: str,
    password: str,
    now: datetime,
    is_active: bool = True,
) -> str:
    user_id = str(uuid4())
    password_hash = PasswordHasher().hash(password)
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users "
                    "(id, email, inbound_local_part, password_hash, "
                    "is_active, created_at, updated_at) "
                    "VALUES (:id, :email, :inbound_local_part, :password_hash, "
                    ":is_active, :created_at, :updated_at)"
                ),
                {
                    "id": user_id,
                    "email": email,
                    "inbound_local_part": f"user.{user_id[:10]}",
                    "password_hash": password_hash,
                    "is_active": is_active,
                    "created_at": now,
                    "updated_at": now,
                },
            )
    finally:
        await engine.dispose()
    return user_id


def _make_settings(database_url: str) -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
        inbound_webhook_secret=SecretStr(TEST_INBOUND_WEBHOOK_SECRET),
    )


async def _login_access_token(client: AsyncClient, email: str, password: str) -> str:
    resp = await client.post("/auth/token", data={"username": email, "password": password})
    assert resp.status_code == 200
    return str(resp.json()["access_token"])


async def test_get_preferences_returns_defaults_when_unset(migrated_db_url: str) -> None:
    fixed_now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        password="correct-horse-12",
        now=fixed_now,
    )
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        token = await _login_access_token(client, "alice@example.com", "correct-horse-12")
        resp = await client.get(
            "/users/me/preferences",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert resp.status_code == 200
    assert resp.json() == {
        "seniority": [],
        "stack": [],
        "time_zone": None,
        "min_salary": None,
        "min_salary_currency": None,
        "languages": [],
        "country": None,
        "updated_at": None,
    }


async def test_put_then_get_round_trip_normalizes_and_replaces_full_document(
    migrated_db_url: str,
) -> None:
    t1 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    t2 = t1 + timedelta(minutes=5)
    clock = FakeClock(t1)
    await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        password="correct-horse-12",
        now=t1,
    )
    application = create_app(settings=_make_settings(migrated_db_url), clock=clock)

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        token = await _login_access_token(client, "alice@example.com", "correct-horse-12")
        headers = {"Authorization": f"Bearer {token}"}

        put_resp = await client.put(
            "/users/me/preferences",
            headers=headers,
            json={
                "seniority": [" Senior ", "MID", "senior"],
                "stack": ["py", "PostgreSQL", "postgres", "k8s"],
                "time_zone": " America/Argentina/Buenos_Aires ",
                "min_salary": 95000,
                "min_salary_currency": " usd ",
                "languages": [" ES ", "en", "es"],
                "country": " ar ",
            },
        )
        assert put_resp.status_code == 200
        expected_first = {
            "seniority": ["senior", "mid"],
            "stack": ["python", "postgresql", "kubernetes"],
            "time_zone": "America/Argentina/Buenos_Aires",
            "min_salary": 95000,
            "min_salary_currency": "USD",
            "languages": ["es", "en"],
            "country": "AR",
            "updated_at": "2026-12-09T12:00:00Z",
        }
        assert put_resp.json() == expected_first

        get_resp = await client.get("/users/me/preferences", headers=headers)
        assert get_resp.status_code == 200
        assert get_resp.json() == expected_first

        clock.current = t2
        replace_resp = await client.put(
            "/users/me/preferences",
            headers=headers,
            json={
                "seniority": [],
                "stack": ["ts"],
                "time_zone": None,
                "min_salary": None,
                "min_salary_currency": None,
                "languages": ["pt"],
                "country": None,
            },
        )
        assert replace_resp.status_code == 200
        expected_second = {
            "seniority": [],
            "stack": ["typescript"],
            "time_zone": None,
            "min_salary": None,
            "min_salary_currency": None,
            "languages": ["pt"],
            "country": None,
            "updated_at": "2026-12-09T12:05:00Z",
        }
        assert replace_resp.json() == expected_second

        get_after = await client.get("/users/me/preferences", headers=headers)
        assert get_after.status_code == 200
        assert get_after.json() == expected_second


@pytest.mark.parametrize(
    "invalid_payload",
    [
        {"stack": ["unknown-tech"]},
        {"seniority": ["principal"]},
        {"time_zone": "Mars/Olympus"},
        {"time_zone": ""},
        {"min_salary": 100000, "min_salary_currency": None},
        {"min_salary": None, "min_salary_currency": "USD"},
        {"min_salary": -1, "min_salary_currency": "USD"},
        {"min_salary": True, "min_salary_currency": "USD"},
        {"min_salary": 100000, "min_salary_currency": "US"},
        {"min_salary": 100000, "min_salary_currency": "US1"},
        {"languages": ["english"]},
        {"languages": ["12"]},
        {"country": "XX"},
        {"country": "USA"},
        {"country": ""},
        {"country": "12"},
    ],
)
async def test_put_preferences_rejects_invalid_values_with_422(
    migrated_db_url: str,
    invalid_payload: dict[str, object],
) -> None:
    fixed_now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        password="correct-horse-12",
        now=fixed_now,
    )
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        token = await _login_access_token(client, "alice@example.com", "correct-horse-12")
        resp = await client.put(
            "/users/me/preferences",
            headers={"Authorization": f"Bearer {token}"},
            json=invalid_payload,
        )

    assert resp.status_code == 422


async def test_preferences_require_valid_auth_token(migrated_db_url: str) -> None:
    fixed_now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        get_no_auth = await client.get("/users/me/preferences")
        put_no_auth = await client.put("/users/me/preferences", json={})
        get_bad_auth = await client.get(
            "/users/me/preferences",
            headers={"Authorization": "Bearer not-a-jwt"},
        )
        put_bad_auth = await client.put(
            "/users/me/preferences",
            headers={"Authorization": "Bearer not-a-jwt"},
            json={},
        )

    for resp in (get_no_auth, put_no_auth, get_bad_auth, put_bad_auth):
        assert resp.status_code == 401
        assert resp.json() == {"detail": "Could not validate credentials"}
        assert resp.headers.get("www-authenticate") == "Bearer"


async def test_users_cannot_read_another_users_preferences(migrated_db_url: str) -> None:
    fixed_now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        password="correct-horse-12",
        now=fixed_now,
    )
    await _insert_user(
        migrated_db_url,
        email="bob@example.com",
        password="correct-horse-12",
        now=fixed_now,
    )
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        alice_token = await _login_access_token(client, "alice@example.com", "correct-horse-12")
        bob_token = await _login_access_token(client, "bob@example.com", "correct-horse-12")

        put_alice = await client.put(
            "/users/me/preferences",
            headers={"Authorization": f"Bearer {alice_token}"},
            json={"stack": ["python"], "seniority": ["senior"]},
        )
        assert put_alice.status_code == 200

        get_bob = await client.get(
            "/users/me/preferences",
            headers={"Authorization": f"Bearer {bob_token}"},
        )
        assert get_bob.status_code == 200
        assert get_bob.json() == {
            "seniority": [],
            "stack": [],
            "time_zone": None,
            "min_salary": None,
            "min_salary_currency": None,
            "languages": [],
            "country": None,
            "updated_at": None,
        }
