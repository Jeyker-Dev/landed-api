import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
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
from app.db import create_engine, create_session_factory
from app.jobs.domain import JobIn
from app.jobs.repository import SqlAlchemyJobRepository
from app.main import create_app

TEST_JWT_SECRET = "test-secret-key-with-at-least-32-chars"
TEST_INBOUND_WEBHOOK_SECRET = "test-inbound-webhook-secret-32-chars"
PASSWORD = "correct-horse-12"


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
                text("TRUNCATE TABLE user_preferences, jobs, refresh_tokens, users CASCADE")
            )
        yield test_database_url
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("TRUNCATE TABLE user_preferences, jobs, refresh_tokens, users CASCADE")
            )
        await engine.dispose()


def _make_settings(database_url: str) -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
        inbound_webhook_secret=SecretStr(TEST_INBOUND_WEBHOOK_SECRET),
    )


async def _insert_user(database_url: str, *, email: str, now: datetime) -> str:
    user_id = str(uuid4())
    password_hash = PasswordHasher().hash(PASSWORD)
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users "
                    "(id, email, inbound_local_part, password_hash, "
                    "is_active, created_at, updated_at) "
                    "VALUES (:id, :email, :inbound_local_part, :password_hash, "
                    "true, :created_at, :updated_at)"
                ),
                {
                    "id": user_id,
                    "email": email,
                    "inbound_local_part": f"user.{user_id[:10]}",
                    "password_hash": password_hash,
                    "created_at": now,
                    "updated_at": now,
                },
            )
    finally:
        await engine.dispose()
    return user_id


async def _put_preferences(client: AsyncClient, token: str, body: dict[str, object]) -> None:
    resp = await client.put(
        "/users/me/preferences",
        json=body,
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200


async def _login(client: AsyncClient, email: str) -> str:
    resp = await client.post("/auth/token", data={"username": email, "password": PASSWORD})
    assert resp.status_code == 200
    return str(resp.json()["access_token"])


async def _seed_jobs(database_url: str, now: datetime) -> dict[str, str]:
    """Insert three jobs and return their ids keyed by external_id."""
    engine = create_engine(database_url)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            repo = SqlAlchemyJobRepository(session)
            await repo.upsert_many(
                [
                    JobIn(
                        source="remotive",
                        external_id="senior-python",
                        url="https://remotive.com/jobs/senior-python",
                        title="Senior Python Engineer",
                        company="Acme",
                        remote_scope="Remote - Worldwide",
                        tags=["python", "django"],
                        posted_at=now - timedelta(days=1),
                        fetched_at=now,
                    ),
                    JobIn(
                        source="remotive",
                        external_id="junior-go",
                        url="https://remotive.com/jobs/junior-go",
                        title="Junior Go Developer",
                        company="Beta",
                        remote_scope=None,
                        tags=["go"],
                        posted_at=now,
                        fetched_at=now,
                    ),
                    JobIn(
                        source="remoteok",
                        external_id="mid-python",
                        url="https://remoteok.com/jobs/mid-python",
                        title="Python Engineer",
                        company="Gamma",
                        remote_scope="Remote - Germany",
                        tags=["python"],
                        posted_at=now - timedelta(days=2),
                        fetched_at=now,
                    ),
                ]
            )
            rows = await session.execute(text("SELECT external_id, id FROM jobs"))
            return {str(external_id): str(job_id) for external_id, job_id in rows.all()}
    finally:
        await engine.dispose()


async def test_feed_requires_authentication(migrated_db_url: str) -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        resp = await client.get("/feed")

    assert resp.status_code == 401


async def test_feed_is_sorted_by_score_with_reasons_for_the_requesting_user(
    migrated_db_url: str,
) -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    await _insert_user(migrated_db_url, email="alice@example.com", now=now)
    ids = await _seed_jobs(migrated_db_url, now)
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        token = await _login(client, "alice@example.com")
        await _put_preferences(
            client,
            token,
            {
                "seniority": ["senior"],
                "stack": ["python"],
                "time_zone": None,
                "min_salary": None,
                "min_salary_currency": None,
                "languages": [],
            },
        )
        resp = await client.get("/feed", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    order = [item["job"]["id"] for item in body["items"]]
    assert order[0] == ids["senior-python"]
    # No salary preference is set, so the salary rule is skipped: 40 + 20 + 25.
    assert body["items"][0]["score"] == 85
    assert {reason["rule"] for reason in body["items"][0]["reasons"]} == {
        "stack",
        "seniority",
        "remote_location",
    }
    assert body["items"][-1]["job"]["id"] == ids["junior-go"]
    assert body["items"][-1]["score"] == 0


async def test_feed_scores_differ_per_user_preferences(migrated_db_url: str) -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    await _insert_user(migrated_db_url, email="alice@example.com", now=now)
    await _insert_user(migrated_db_url, email="bob@example.com", now=now)
    ids = await _seed_jobs(migrated_db_url, now)
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        alice = await _login(client, "alice@example.com")
        bob = await _login(client, "bob@example.com")
        await _put_preferences(
            client,
            alice,
            {
                "seniority": [],
                "stack": ["go"],
                "time_zone": None,
                "min_salary": None,
                "min_salary_currency": None,
                "languages": [],
            },
        )
        resp = await client.get("/feed", headers={"Authorization": f"Bearer {alice}"})
        bob_resp = await client.get("/feed", headers={"Authorization": f"Bearer {bob}"})

    def score_of(items: list[Any], job_id: str) -> int:
        match = next(item for item in items if item["job"]["id"] == job_id)
        return int(match["score"])

    alice_items = resp.json()["items"]
    bob_items = bob_resp.json()["items"]
    assert [item["job"]["id"] for item in alice_items] == [
        ids["senior-python"],
        ids["junior-go"],
        ids["mid-python"],
    ]
    assert score_of(alice_items, ids["junior-go"]) == 15
    assert score_of(bob_items, ids["junior-go"]) == 0


async def test_feed_paginates_the_scored_list(migrated_db_url: str) -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    await _insert_user(migrated_db_url, email="alice@example.com", now=now)
    await _seed_jobs(migrated_db_url, now)
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        token = await _login(client, "alice@example.com")
        full = await client.get("/feed", headers={"Authorization": f"Bearer {token}"})
        page = await client.get(
            "/feed",
            params={"limit": 1, "offset": 1},
            headers={"Authorization": f"Bearer {token}"},
        )

    full_ids = [item["job"]["id"] for item in full.json()["items"]]
    assert page.status_code == 200
    assert page.json()["total"] == 3
    assert [item["job"]["id"] for item in page.json()["items"]] == [full_ids[1]]


async def test_feed_excludes_job_locked_to_another_country(migrated_db_url: str) -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    await _insert_user(migrated_db_url, email="alice@example.com", now=now)
    ids = await _seed_jobs(migrated_db_url, now)
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        token = await _login(client, "alice@example.com")
        await _put_preferences(client, token, {"country": "AR"})
        resp = await client.get("/feed", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    returned_ids = {item["job"]["id"] for item in body["items"]}
    assert ids["mid-python"] not in returned_ids
    assert returned_ids == {ids["senior-python"], ids["junior-go"]}


async def test_feed_keeps_job_locked_to_users_country_with_reason(migrated_db_url: str) -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    await _insert_user(migrated_db_url, email="hans@example.com", now=now)
    ids = await _seed_jobs(migrated_db_url, now)
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        token = await _login(client, "hans@example.com")
        await _put_preferences(client, token, {"country": "DE"})
        resp = await client.get("/feed", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    de_item = next(item for item in body["items"] if item["job"]["id"] == ids["mid-python"])
    location_reason = next(r for r in de_item["reasons"] if r["rule"] == "remote_location")
    assert location_reason["points"] == 25
    assert "Germany" in location_reason["detail"]


async def test_feed_penalizes_locked_job_when_user_country_is_null(migrated_db_url: str) -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    await _insert_user(migrated_db_url, email="alice@example.com", now=now)
    ids = await _seed_jobs(migrated_db_url, now)
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        token = await _login(client, "alice@example.com")
        resp = await client.get("/feed", headers={"Authorization": f"Bearer {token}"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 3
    de_item = next(item for item in body["items"] if item["job"]["id"] == ids["mid-python"])
    location_reason = next(r for r in de_item["reasons"] if r["rule"] == "remote_location")
    assert location_reason["points"] == -25


async def test_feed_differs_between_users_with_different_countries(migrated_db_url: str) -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    await _insert_user(migrated_db_url, email="de_user@example.com", now=now)
    await _insert_user(migrated_db_url, email="ar_user@example.com", now=now)
    ids = await _seed_jobs(migrated_db_url, now)
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        de_token = await _login(client, "de_user@example.com")
        ar_token = await _login(client, "ar_user@example.com")
        await _put_preferences(client, de_token, {"country": "DE"})
        await _put_preferences(client, ar_token, {"country": "AR"})
        de_resp = await client.get("/feed", headers={"Authorization": f"Bearer {de_token}"})
        ar_resp = await client.get("/feed", headers={"Authorization": f"Bearer {ar_token}"})

    de_body = de_resp.json()
    ar_body = ar_resp.json()
    assert de_body["total"] == 3
    assert ar_body["total"] == 2
    assert ids["mid-python"] in {item["job"]["id"] for item in de_body["items"]}
    assert ids["mid-python"] not in {item["job"]["id"] for item in ar_body["items"]}
