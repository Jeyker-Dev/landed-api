import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.auth.passwords import PasswordHasher
from app.db import create_engine, create_session_factory
from app.preferences.domain import NormalizedPreferences, Seniority
from app.preferences.repository import SqlAlchemyUserPreferencesRepository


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


async def _insert_user(database_url: str, *, email: str, now: datetime) -> str:
    user_id = str(uuid4())
    password_hash = PasswordHasher().hash("correct-horse-12")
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


async def test_repository_get_upsert_and_cascade_delete(migrated_db_url: str) -> None:
    t1 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 9, 13, 0, tzinfo=UTC)
    user_id = await _insert_user(migrated_db_url, email="alice@example.com", now=t1)
    user_uuid = UUID(user_id)

    engine = create_engine(migrated_db_url)
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            repo = SqlAlchemyUserPreferencesRepository(session)
            assert await repo.get_by_user_id(user_uuid) is None

            created = await repo.upsert(
                user_uuid,
                NormalizedPreferences(
                    seniority=(Seniority.SENIOR,),
                    stack=("python", "postgresql"),
                    time_zone="America/New_York",
                    min_salary=100000,
                    min_salary_currency="USD",
                    languages=("en", "es"),
                    country="AR",
                ),
                t1,
            )
            assert created.user_id == user_uuid
            assert created.seniority == (Seniority.SENIOR,)
            assert created.stack == ("python", "postgresql")
            assert created.time_zone == "America/New_York"
            assert created.min_salary == 100000
            assert created.min_salary_currency == "USD"
            assert created.languages == ("en", "es")
            assert created.country == "AR"
            assert created.updated_at == t1

            updated = await repo.upsert(
                user_uuid,
                NormalizedPreferences(
                    seniority=(),
                    stack=("go",),
                    time_zone=None,
                    min_salary=None,
                    min_salary_currency=None,
                    languages=(),
                    country=None,
                ),
                t2,
            )
            assert updated.seniority == ()
            assert updated.stack == ("go",)
            assert updated.time_zone is None
            assert updated.min_salary is None
            assert updated.min_salary_currency is None
            assert updated.languages == ()
            assert updated.country is None
            assert updated.updated_at == t2
            assert await repo.get_by_user_id(user_uuid) == updated

        async with engine.begin() as conn:
            await conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})

        async with session_factory() as session:
            repo = SqlAlchemyUserPreferencesRepository(session)
            assert await repo.get_by_user_id(user_uuid) is None
    finally:
        await engine.dispose()


async def test_database_check_constraint_rejects_unpaired_salary(migrated_db_url: str) -> None:
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    user_id = await _insert_user(migrated_db_url, email="bob@example.com", now=now)

    engine = create_async_engine(migrated_db_url)
    try:
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    text(
                        "INSERT INTO user_preferences "
                        "(user_id, seniority, stack, time_zone, "
                        "min_salary, min_salary_currency, languages, updated_at) "
                        "VALUES (:user_id, '{}', '{}', NULL, 90000, NULL, '{}', :updated_at)"
                    ),
                    {"user_id": user_id, "updated_at": now},
                )
    finally:
        await engine.dispose()
