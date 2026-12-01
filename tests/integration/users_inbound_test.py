import asyncio
import re
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import app.users.service as user_service_module
from app.auth.passwords import PasswordHasher
from app.db import create_engine, create_session_factory
from app.users.errors import InboundAddressCollision
from app.users.repository import SqlAlchemyUserRepository
from app.users.service import UserService


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current


@pytest.fixture
async def migrated_db_url(test_database_url: str, ensure_test_database: None) -> AsyncIterator[str]:
    _ = ensure_test_database
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", test_database_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    engine = create_async_engine(test_database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE refresh_tokens, users CASCADE"))
        yield test_database_url
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE refresh_tokens, users CASCADE"))
        await engine.dispose()


async def test_sqlalchemy_user_service_persists_unique_inbound_and_looks_up(
    migrated_db_url: str,
) -> None:
    engine = create_engine(migrated_db_url)
    try:
        session_factory = create_session_factory(engine)
        async with session_factory() as session:
            service = UserService(
                users=SqlAlchemyUserRepository(session),
                hasher=PasswordHasher(),
                clock=FakeClock(datetime(2026, 11, 20, 12, 0, tzinfo=UTC)),
                inbound_email_domain="in.landed.local",
            )
            alice = await service.create_user("alice@example.com", "correct-horse-12")
            bob = await service.create_user("alice@other.com", "correct-horse-12")

            assert re.fullmatch(r"alice\.[a-z0-9]{10}", alice.inbound_local_part)
            assert re.fullmatch(r"alice\.[a-z0-9]{10}", bob.inbound_local_part)
            assert alice.inbound_local_part != bob.inbound_local_part

            full_address = f"{alice.inbound_local_part}@in.landed.local"
            assert await service.get_by_inbound_email(full_address) == alice
            assert await service.get_by_inbound_email(f"  {full_address.upper()} ") == alice
            assert (
                await service.get_by_inbound_email(f"{alice.inbound_local_part}@wrong.domain")
                is None
            )
            assert await service.get_by_inbound_email("unknown.1234567890@in.landed.local") is None
    finally:
        await engine.dispose()


async def test_sqlalchemy_user_service_retries_collision_and_fails_after_five(
    migrated_db_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_engine(migrated_db_url)
    try:
        session_factory = create_session_factory(engine)
        async with session_factory() as session:
            service = UserService(
                users=SqlAlchemyUserRepository(session),
                hasher=PasswordHasher(),
                clock=FakeClock(datetime(2026, 11, 20, 12, 0, tzinfo=UTC)),
            )
            monkeypatch.setattr(
                user_service_module, "generate_inbound_local_part", lambda _e: "alice.colliding1"
            )
            await service.create_user("alice1@example.com", "correct-horse-12")

            candidates = iter(["alice.colliding1", "alice.unique0002"])
            monkeypatch.setattr(
                user_service_module, "generate_inbound_local_part", lambda _e: next(candidates)
            )
            second = await service.create_user("alice2@example.com", "correct-horse-12")
            assert second.inbound_local_part == "alice.unique0002"

            monkeypatch.setattr(
                user_service_module, "generate_inbound_local_part", lambda _e: "alice.colliding1"
            )
            with pytest.raises(InboundAddressCollision):
                await service.create_user("alice3@example.com", "correct-horse-12")
    finally:
        await engine.dispose()
