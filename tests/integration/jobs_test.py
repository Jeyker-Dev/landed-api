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
from app.db import create_engine, create_session_factory
from app.jobs.domain import JobIn, UpsertResult
from app.jobs.repository import SqlAlchemyJobRepository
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
            await conn.execute(text("TRUNCATE TABLE jobs, refresh_tokens, users CASCADE"))
        yield test_database_url
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE jobs, refresh_tokens, users CASCADE"))
        await engine.dispose()


def _make_settings(database_url: str) -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
        inbound_webhook_secret=SecretStr(TEST_INBOUND_WEBHOOK_SECRET),
    )


async def _insert_user(database_url: str, *, email: str, password: str, now: datetime) -> str:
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
                    "true, :created_at, :updated_at)"
                ),
                {
                    "id": user_id,
                    "email": email,
                    "inbound_local_part": "alice.8f3k2q1234",
                    "password_hash": password_hash,
                    "created_at": now,
                    "updated_at": now,
                },
            )
    finally:
        await engine.dispose()
    return user_id


async def _login_access_token(client: AsyncClient, email: str, password: str) -> str:
    resp = await client.post("/auth/token", data={"username": email, "password": password})
    assert resp.status_code == 200
    return str(resp.json()["access_token"])


async def test_repository_upsert_many_inserts_updates_and_skips_cross_source_duplicates(
    migrated_db_url: str,
) -> None:
    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    engine = create_engine(migrated_db_url)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            repo = SqlAlchemyJobRepository(session)
            initial = await repo.upsert_many(
                [
                    JobIn(
                        source="remotive",
                        external_id="rem-1",
                        url="https://remotive.com/jobs/1",
                        title="Senior Python Engineer",
                        company="Café Labs, Inc.",
                        description="Initial description",
                        location="Remote",
                        remote_scope="Worldwide",
                        salary_min=90000,
                        salary_max=120000,
                        salary_currency="USD",
                        tags=["python", "fastapi"],
                        posted_at=t1,
                        fetched_at=t1,
                    ),
                    JobIn(
                        source="arbeitnow",
                        external_id="arb-1",
                        url="https://arbeitnow.com/jobs/1",
                        title="Senior Python Engineer",
                        company="Cafe Labs",
                        fetched_at=t1,
                    ),
                    JobIn(
                        source="remotive",
                        external_id="rem-2",
                        url="https://remotive.com/jobs/2",
                        title="Junior Python Engineer",
                        company="Café Labs, Inc.",
                        posted_at=t2,
                        fetched_at=t1,
                    ),
                ]
            )
            assert initial == UpsertResult(inserted=2, updated=0, skipped_duplicates=1)

            page_after_initial = await repo.list_jobs(limit=10, offset=0)
            assert page_after_initial.total == 2
            first_rem1 = next(j for j in page_after_initial.items if j.external_id == "rem-1")
            original_id = first_rem1.id

        async with session_factory() as session:
            repo = SqlAlchemyJobRepository(session)
            second = await repo.upsert_many(
                [
                    JobIn(
                        source="remotive",
                        external_id="rem-1",
                        url="https://remotive.com/jobs/1-updated",
                        title="Senior Python Engineer",
                        company="Café Labs, Inc.",
                        description="Updated description",
                        location="LATAM",
                        remote_scope="Americas only",
                        salary_min=95000,
                        salary_max=130000,
                        salary_currency="USD",
                        tags=["python", "fastapi", "postgres"],
                        posted_at=t1,
                        fetched_at=t2,
                    ),
                    JobIn(
                        source="weworkremotely",
                        external_id="wwr-99",
                        url="https://weworkremotely.com/jobs/99",
                        title="Senior Python Engineer",
                        company="CAFE LABS LLC",
                        posted_at=t2,
                        fetched_at=t2,
                    ),
                    JobIn(
                        source="weworkremotely",
                        external_id="wwr-100",
                        url="https://weworkremotely.com/jobs/100",
                        title="Staff Go Engineer",
                        company="Beta GmbH",
                        posted_at=None,
                        fetched_at=t2,
                    ),
                ]
            )
            assert second == UpsertResult(inserted=1, updated=1, skipped_duplicates=1)

            page_after_second = await repo.list_jobs(limit=10, offset=0)
            assert page_after_second.total == 3
            updated_rem1 = next(j for j in page_after_second.items if j.external_id == "rem-1")
            assert updated_rem1.id == original_id
            assert updated_rem1.url == "https://remotive.com/jobs/1-updated"
            assert updated_rem1.description == "Updated description"
            assert updated_rem1.location == "LATAM"
            assert updated_rem1.remote_scope == "Americas only"
            assert updated_rem1.salary_min == 95000
            assert updated_rem1.salary_max == 130000
            assert updated_rem1.tags == ["python", "fastapi", "postgres"]
            assert updated_rem1.fetched_at == t2
            assert all(j.external_id not in {"arb-1", "wwr-99"} for j in page_after_second.items)
    finally:
        await engine.dispose()


async def test_get_jobs_requires_auth(migrated_db_url: str) -> None:
    fixed_now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        resp = await client.get("/jobs")

    assert resp.status_code == 401
    assert resp.json() == {"detail": "Could not validate credentials"}
    assert resp.headers.get("WWW-Authenticate") == "Bearer"


async def test_get_jobs_paginates_and_orders_by_posted_at_desc_nulls_last(
    migrated_db_url: str,
) -> None:
    fixed_now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        password="correct-horse-12",
        now=fixed_now,
    )

    engine = create_engine(migrated_db_url)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            repo = SqlAlchemyJobRepository(session)
            await repo.upsert_many(
                [
                    JobIn(
                        source="remotive",
                        external_id="oldest",
                        url="https://example.com/oldest",
                        title="Oldest Role",
                        company="Alpha",
                        posted_at=fixed_now - timedelta(days=3),
                        fetched_at=fixed_now,
                    ),
                    JobIn(
                        source="remotive",
                        external_id="no-date",
                        url="https://example.com/no-date",
                        title="Undated Role",
                        company="Gamma",
                        posted_at=None,
                        fetched_at=fixed_now,
                    ),
                    JobIn(
                        source="remotive",
                        external_id="newest",
                        url="https://example.com/newest",
                        title="Newest Role",
                        company="Delta",
                        posted_at=fixed_now - timedelta(hours=1),
                        fetched_at=fixed_now,
                        tags=["python"],
                        salary_min=100000,
                        salary_max=140000,
                        salary_currency="USD",
                        remote_scope="Worldwide",
                    ),
                    JobIn(
                        source="remotive",
                        external_id="middle",
                        url="https://example.com/middle",
                        title="Middle Role",
                        company="Beta",
                        posted_at=fixed_now - timedelta(days=1),
                        fetched_at=fixed_now,
                    ),
                ]
            )
    finally:
        await engine.dispose()

    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))
    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        token = await _login_access_token(client, "alice@example.com", "correct-horse-12")
        headers = {"Authorization": f"Bearer {token}"}

        page1 = await client.get("/jobs?limit=2&offset=0", headers=headers)
        page2 = await client.get("/jobs?limit=2&offset=2", headers=headers)
        default_page = await client.get("/jobs", headers=headers)

    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["total"] == 4
    assert body1["limit"] == 2
    assert body1["offset"] == 0
    assert [item["external_id"] for item in body1["items"]] == ["newest", "middle"]
    assert body1["items"][0]["tags"] == ["python"]
    assert body1["items"][0]["salary_min"] == 100000
    assert body1["items"][0]["salary_max"] == 140000
    assert body1["items"][0]["salary_currency"] == "USD"
    assert body1["items"][0]["remote_scope"] == "Worldwide"
    assert body1["items"][0]["dedup_key"]

    assert page2.status_code == 200
    body2 = page2.json()
    assert body2["total"] == 4
    assert body2["limit"] == 2
    assert body2["offset"] == 2
    assert [item["external_id"] for item in body2["items"]] == ["oldest", "no-date"]

    assert default_page.status_code == 200
    assert default_page.json()["limit"] == 20
    assert default_page.json()["offset"] == 0
    assert len(default_page.json()["items"]) == 4


async def test_get_jobs_rejects_limit_above_100_with_422(migrated_db_url: str) -> None:
    fixed_now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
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
        headers = {"Authorization": f"Bearer {token}"}

        over_limit = await client.get("/jobs?limit=101", headers=headers)
        zero_limit = await client.get("/jobs?limit=0", headers=headers)
        negative_offset = await client.get("/jobs?offset=-1", headers=headers)

    assert over_limit.status_code == 422
    assert zero_limit.status_code == 422
    assert negative_offset.status_code == 422
