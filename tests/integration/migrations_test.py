import asyncio
import re
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.db import Base

INITIAL_REVISION = "2e215cbe92c7"
INBOUND_LOCAL_PART_REVISION = "17b874e8517c"
INBOUND_EMAILS_REVISION = "b9eb30c4caf6"
JOBS_REVISION = "aea2ddc6c572"
USER_PREFERENCES_REVISION = "aa7f93247632"


def _alembic_config(database_url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def _get_table_names(conn: Connection) -> set[str]:
    return set(inspect(conn).get_table_names())


def _get_columns(conn: Connection, table: str) -> dict[str, dict[str, object]]:
    return {col["name"]: dict(col) for col in inspect(conn).get_columns(table)}


def _has_unique_column(conn: Connection, table: str, column: str) -> bool:
    inspector = inspect(conn)
    uniques = inspector.get_unique_constraints(table)
    indexes = inspector.get_indexes(table)
    return any(uc["column_names"] == [column] for uc in uniques) or any(
        idx.get("unique") and idx["column_names"] == [column] for idx in indexes
    )


def _has_index_on(conn: Connection, table: str, column: str) -> bool:
    indexes = inspect(conn).get_indexes(table)
    return any(idx["column_names"] == [column] for idx in indexes)


@pytest.mark.usefixtures("ensure_test_database")
async def test_initial_migration_creates_and_drops_auth_tables(
    test_database_url: str,
) -> None:
    cfg = _alembic_config(test_database_url)
    await asyncio.to_thread(command.downgrade, cfg, "base")
    await asyncio.to_thread(command.upgrade, cfg, "head")

    engine = create_async_engine(test_database_url)
    try:
        async with engine.connect() as conn:
            tables = await conn.run_sync(_get_table_names)
            assert {"users", "refresh_tokens"}.issubset(tables)

            users_cols = await conn.run_sync(_get_columns, "users")
            assert set(users_cols) == {
                "id",
                "email",
                "inbound_local_part",
                "password_hash",
                "is_active",
                "created_at",
                "updated_at",
            }
            assert users_cols["inbound_local_part"]["nullable"] is False
            assert users_cols["is_active"]["nullable"] is False
            assert await conn.run_sync(_has_unique_column, "users", "email")
            assert await conn.run_sync(_has_unique_column, "users", "inbound_local_part")
            assert await conn.run_sync(_has_index_on, "users", "inbound_local_part")

            rt_cols = await conn.run_sync(_get_columns, "refresh_tokens")
            assert set(rt_cols) == {
                "id",
                "user_id",
                "family_id",
                "token_hash",
                "expires_at",
                "revoked_at",
                "created_at",
            }
            assert rt_cols["revoked_at"]["nullable"] is True
            assert await conn.run_sync(_has_unique_column, "refresh_tokens", "token_hash")
            assert await conn.run_sync(_has_index_on, "refresh_tokens", "user_id")
            assert await conn.run_sync(_has_index_on, "refresh_tokens", "family_id")

            fks = await conn.run_sync(lambda c: inspect(c).get_foreign_keys("refresh_tokens"))
            assert len(fks) == 1
            assert fks[0]["referred_table"] == "users"
            assert fks[0]["referred_columns"] == ["id"]
            assert fks[0]["constrained_columns"] == ["user_id"]
            assert fks[0]["options"].get("ondelete") == "CASCADE"

        await asyncio.to_thread(command.downgrade, cfg, "base")

        async with engine.connect() as conn:
            tables_after = await conn.run_sync(_get_table_names)
            assert "users" not in tables_after
            assert "refresh_tokens" not in tables_after
    finally:
        await engine.dispose()
        assert Base.metadata is not None


@pytest.mark.usefixtures("ensure_test_database")
async def test_inbound_local_part_migration_backfills_existing_users_and_downgrades(
    test_database_url: str,
) -> None:
    cfg = _alembic_config(test_database_url)
    await asyncio.to_thread(command.downgrade, cfg, "base")
    await asyncio.to_thread(command.upgrade, cfg, INITIAL_REVISION)

    now = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    first_id = uuid4()
    second_id = uuid4()
    engine = create_async_engine(test_database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users "
                    "(id, email, password_hash, is_active, created_at, updated_at) "
                    "VALUES (:id, :email, :password_hash, true, :created_at, :updated_at)"
                ),
                [
                    {
                        "id": first_id,
                        "email": "alice.dev@example.com",
                        "password_hash": "hash-1",
                        "created_at": now,
                        "updated_at": now,
                    },
                    {
                        "id": second_id,
                        "email": "._-+@example.com",
                        "password_hash": "hash-2",
                        "created_at": now,
                        "updated_at": now,
                    },
                ],
            )

        await asyncio.to_thread(command.upgrade, cfg, "head")

        async with engine.connect() as conn:
            users_cols = await conn.run_sync(_get_columns, "users")
            assert users_cols["inbound_local_part"]["nullable"] is False
            assert await conn.run_sync(_has_unique_column, "users", "inbound_local_part")
            assert await conn.run_sync(_has_index_on, "users", "inbound_local_part")

            rows = (
                await conn.execute(
                    text("SELECT email, inbound_local_part FROM users ORDER BY email")
                )
            ).all()
            by_email = {row.email: row.inbound_local_part for row in rows}
            assert re.fullmatch(r"alicedev\.[a-z0-9]{10}", by_email["alice.dev@example.com"])
            assert re.fullmatch(r"user\.[a-z0-9]{10}", by_email["._-+@example.com"])
            assert len(set(by_email.values())) == 2

        await asyncio.to_thread(command.downgrade, cfg, INITIAL_REVISION)

        async with engine.connect() as conn:
            users_cols_after = await conn.run_sync(_get_columns, "users")
            assert "inbound_local_part" not in users_cols_after
            assert not await conn.run_sync(_has_index_on, "users", "inbound_local_part")
            count = (await conn.execute(text("SELECT count(*) FROM users"))).scalar_one()
            assert count == 2
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("ensure_test_database")
async def test_inbound_emails_migration_creates_and_drops_table(
    test_database_url: str,
) -> None:
    cfg = _alembic_config(test_database_url)
    await asyncio.to_thread(command.downgrade, cfg, "base")
    await asyncio.to_thread(command.upgrade, cfg, INBOUND_LOCAL_PART_REVISION)

    engine = create_async_engine(test_database_url)
    try:
        async with engine.connect() as conn:
            tables_before = await conn.run_sync(_get_table_names)
            assert "inbound_emails" not in tables_before

        await asyncio.to_thread(command.upgrade, cfg, "head")

        async with engine.connect() as conn:
            tables = await conn.run_sync(_get_table_names)
            assert "inbound_emails" in tables

            cols = await conn.run_sync(_get_columns, "inbound_emails")
            assert set(cols) == {
                "id",
                "user_id",
                "message_id",
                "from_address",
                "subject",
                "body_text",
                "body_html",
                "sent_at",
                "received_at",
                "raw_size",
            }
            assert cols["user_id"]["nullable"] is False
            assert cols["message_id"]["nullable"] is False
            assert cols["from_address"]["nullable"] is False
            assert cols["subject"]["nullable"] is True
            assert cols["body_text"]["nullable"] is False
            assert cols["body_html"]["nullable"] is True
            assert cols["sent_at"]["nullable"] is True
            assert cols["received_at"]["nullable"] is False
            assert cols["raw_size"]["nullable"] is False
            assert await conn.run_sync(_has_index_on, "inbound_emails", "user_id")

            uniques = await conn.run_sync(
                lambda c: inspect(c).get_unique_constraints("inbound_emails")
            )
            assert any(uc["column_names"] == ["user_id", "message_id"] for uc in uniques)

            fks = await conn.run_sync(lambda c: inspect(c).get_foreign_keys("inbound_emails"))
            assert len(fks) == 1
            assert fks[0]["referred_table"] == "users"
            assert fks[0]["referred_columns"] == ["id"]
            assert fks[0]["constrained_columns"] == ["user_id"]
            assert fks[0]["options"].get("ondelete") == "CASCADE"

        await asyncio.to_thread(command.downgrade, cfg, INBOUND_LOCAL_PART_REVISION)

        async with engine.connect() as conn:
            tables_after = await conn.run_sync(_get_table_names)
            assert "inbound_emails" not in tables_after
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("ensure_test_database")
async def test_jobs_migration_creates_and_drops_table(
    test_database_url: str,
) -> None:
    cfg = _alembic_config(test_database_url)
    await asyncio.to_thread(command.downgrade, cfg, "base")
    await asyncio.to_thread(command.upgrade, cfg, INBOUND_EMAILS_REVISION)

    engine = create_async_engine(test_database_url)
    try:
        async with engine.connect() as conn:
            tables_before = await conn.run_sync(_get_table_names)
            assert "jobs" not in tables_before

        await asyncio.to_thread(command.upgrade, cfg, "head")

        async with engine.connect() as conn:
            tables = await conn.run_sync(_get_table_names)
            assert "jobs" in tables

            cols = await conn.run_sync(_get_columns, "jobs")
            assert set(cols) == {
                "id",
                "source",
                "external_id",
                "url",
                "title",
                "company",
                "description",
                "location",
                "remote_scope",
                "salary_min",
                "salary_max",
                "salary_currency",
                "tags",
                "posted_at",
                "fetched_at",
                "dedup_key",
            }
            assert cols["source"]["nullable"] is False
            assert cols["external_id"]["nullable"] is False
            assert cols["url"]["nullable"] is False
            assert cols["title"]["nullable"] is False
            assert cols["company"]["nullable"] is False
            assert cols["description"]["nullable"] is True
            assert cols["location"]["nullable"] is True
            assert cols["remote_scope"]["nullable"] is True
            assert cols["salary_min"]["nullable"] is True
            assert cols["salary_max"]["nullable"] is True
            assert cols["salary_currency"]["nullable"] is True
            assert cols["tags"]["nullable"] is False
            assert cols["posted_at"]["nullable"] is True
            assert cols["fetched_at"]["nullable"] is False
            assert cols["dedup_key"]["nullable"] is False

            assert await conn.run_sync(_has_index_on, "jobs", "dedup_key")
            assert await conn.run_sync(_has_index_on, "jobs", "posted_at")

            uniques = await conn.run_sync(lambda c: inspect(c).get_unique_constraints("jobs"))
            assert any(uc["column_names"] == ["source", "external_id"] for uc in uniques)

        await asyncio.to_thread(command.downgrade, cfg, INBOUND_EMAILS_REVISION)

        async with engine.connect() as conn:
            tables_after = await conn.run_sync(_get_table_names)
            assert "jobs" not in tables_after
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("ensure_test_database")
async def test_user_preferences_migration_creates_and_drops_table(
    test_database_url: str,
) -> None:
    cfg = _alembic_config(test_database_url)
    await asyncio.to_thread(command.downgrade, cfg, "base")
    await asyncio.to_thread(command.upgrade, cfg, JOBS_REVISION)

    engine = create_async_engine(test_database_url)
    try:
        async with engine.connect() as conn:
            tables_before = await conn.run_sync(_get_table_names)
            assert "user_preferences" not in tables_before

        await asyncio.to_thread(command.upgrade, cfg, "head")

        async with engine.connect() as conn:
            tables = await conn.run_sync(_get_table_names)
            assert "user_preferences" in tables

            cols = await conn.run_sync(_get_columns, "user_preferences")
            assert set(cols) == {
                "user_id",
                "seniority",
                "stack",
                "time_zone",
                "min_salary",
                "min_salary_currency",
                "languages",
                "country",
                "updated_at",
            }
            assert cols["user_id"]["nullable"] is False
            assert cols["seniority"]["nullable"] is False
            assert cols["stack"]["nullable"] is False
            assert cols["time_zone"]["nullable"] is True
            assert cols["min_salary"]["nullable"] is True
            assert cols["min_salary_currency"]["nullable"] is True
            assert cols["languages"]["nullable"] is False
            assert cols["country"]["nullable"] is True
            assert cols["updated_at"]["nullable"] is False

            pk = await conn.run_sync(lambda c: inspect(c).get_pk_constraint("user_preferences"))
            assert pk["constrained_columns"] == ["user_id"]

            fks = await conn.run_sync(lambda c: inspect(c).get_foreign_keys("user_preferences"))
            assert len(fks) == 1
            assert fks[0]["referred_table"] == "users"
            assert fks[0]["referred_columns"] == ["id"]
            assert fks[0]["constrained_columns"] == ["user_id"]
            assert fks[0]["options"].get("ondelete") == "CASCADE"

            checks = await conn.run_sync(
                lambda c: inspect(c).get_check_constraints("user_preferences")
            )
            check_names = {ck["name"] for ck in checks}
            assert "ck_user_preferences_salary_pair" in check_names

        await asyncio.to_thread(command.downgrade, cfg, JOBS_REVISION)

        async with engine.connect() as conn:
            tables_after = await conn.run_sync(_get_table_names)
            assert "user_preferences" not in tables_after
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("ensure_test_database")
async def test_user_preferences_country_migration_adds_and_drops_column(
    test_database_url: str,
) -> None:
    cfg = _alembic_config(test_database_url)
    await asyncio.to_thread(command.downgrade, cfg, "base")
    await asyncio.to_thread(command.upgrade, cfg, USER_PREFERENCES_REVISION)

    engine = create_async_engine(test_database_url)
    try:
        async with engine.connect() as conn:
            cols_before = await conn.run_sync(_get_columns, "user_preferences")
            assert "country" not in cols_before

        await asyncio.to_thread(command.upgrade, cfg, "head")

        async with engine.connect() as conn:
            cols_after = await conn.run_sync(_get_columns, "user_preferences")
            assert "country" in cols_after
            assert cols_after["country"]["nullable"] is True

        await asyncio.to_thread(command.downgrade, cfg, USER_PREFERENCES_REVISION)

        async with engine.connect() as conn:
            cols_downgraded = await conn.run_sync(_get_columns, "user_preferences")
            assert "country" not in cols_downgraded
    finally:
        await engine.dispose()
