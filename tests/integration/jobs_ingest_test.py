import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.db import create_engine, create_session_factory
from app.jobs.domain import JobSource, SourceIngestResult
from app.jobs.repository import SqlAlchemyJobRepository
from app.jobs.service import ingest_jobs
from app.jobs.sources import GreenhouseSource, LeverSource, RemoteOkSource, RemotiveSource

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "jobs"


class _FixedClock:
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
            await conn.execute(text("TRUNCATE TABLE jobs, refresh_tokens, users CASCADE"))
        yield test_database_url
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE jobs, refresh_tokens, users CASCADE"))
        await engine.dispose()


async def test_ingest_jobs_twice_is_idempotent_with_real_repository(
    migrated_db_url: str,
) -> None:
    remotive_payload = json.loads((FIXTURES_DIR / "remotive.json").read_text(encoding="utf-8"))
    remoteok_payload = json.loads((FIXTURES_DIR / "remoteok.json").read_text(encoding="utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "remotive.com":
            return httpx.Response(200, json=remotive_payload)
        if request.url.host == "remoteok.com":
            return httpx.Response(200, json=remoteok_payload)
        return httpx.Response(404)

    t1 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 1, 16, 0, tzinfo=UTC)
    clock = _FixedClock(t1)

    engine = create_engine(migrated_db_url)
    session_factory = create_session_factory(engine)
    try:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client,
            session_factory() as session,
        ):
            repo = SqlAlchemyJobRepository(session)
            sources: list[JobSource] = [
                RemotiveSource(client=client, clock=clock),
                RemoteOkSource(client=client, clock=clock),
            ]
            first_results = await ingest_jobs(sources, repo)

        assert first_results == [
            SourceIngestResult(
                source="remotive",
                fetched=2,
                inserted=2,
                updated=0,
                skipped_duplicates=0,
                error=None,
            ),
            SourceIngestResult(
                source="remoteok",
                fetched=2,
                inserted=2,
                updated=0,
                skipped_duplicates=0,
                error=None,
            ),
        ]

        clock = _FixedClock(t2)
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client,
            session_factory() as session,
        ):
            repo = SqlAlchemyJobRepository(session)
            sources_second: list[JobSource] = [
                RemotiveSource(client=client, clock=clock),
                RemoteOkSource(client=client, clock=clock),
            ]
            second_results = await ingest_jobs(sources_second, repo)

            assert second_results == [
                SourceIngestResult(
                    source="remotive",
                    fetched=2,
                    inserted=0,
                    updated=2,
                    skipped_duplicates=0,
                    error=None,
                ),
                SourceIngestResult(
                    source="remoteok",
                    fetched=2,
                    inserted=0,
                    updated=2,
                    skipped_duplicates=0,
                    error=None,
                ),
            ]

            page = await repo.list_jobs(limit=20, offset=0)
            assert page.total == 4
            assert all(job.fetched_at == t2 for job in page.items)
    finally:
        await engine.dispose()


async def test_ingest_jobs_skips_cross_source_duplicates_via_repository(
    migrated_db_url: str,
) -> None:
    remotive_payload = {
        "jobs": [
            {
                "id": "rem-42",
                "url": "https://remotive.com/remote-jobs/42",
                "title": "Senior Python Engineer",
                "company_name": "Acme Labs, Inc.",
                "publication_date": "2026-12-01T10:00:00Z",
            }
        ]
    }
    remoteok_payload = [
        {"legal": "Notice"},
        {
            "id": "rok-99",
            "url": "https://remoteok.com/remote-jobs/99",
            "position": "Senior Python Engineer",
            "company": "Acme Labs",
            "date": "2026-12-01T10:00:00+00:00",
        },
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "remotive.com":
            return httpx.Response(200, json=remotive_payload)
        return httpx.Response(200, json=remoteok_payload)

    clock = _FixedClock(datetime(2026, 12, 1, 12, 0, tzinfo=UTC))
    engine = create_engine(migrated_db_url)
    session_factory = create_session_factory(engine)
    try:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client,
            session_factory() as session,
        ):
            repo = SqlAlchemyJobRepository(session)
            results = await ingest_jobs(
                [
                    RemotiveSource(client=client, clock=clock),
                    RemoteOkSource(client=client, clock=clock),
                ],
                repo,
            )
            page = await repo.list_jobs(limit=10, offset=0)

        assert results == [
            SourceIngestResult(source="remotive", fetched=1, inserted=1),
            SourceIngestResult(source="remoteok", fetched=1, skipped_duplicates=1),
        ]
        assert page.total == 1
        assert page.items[0].source == "remotive"
    finally:
        await engine.dispose()


async def test_ingest_greenhouse_and_lever_persists_and_is_idempotent(
    migrated_db_url: str,
) -> None:
    greenhouse_payload = json.loads((FIXTURES_DIR / "greenhouse.json").read_text(encoding="utf-8"))
    lever_payload = json.loads((FIXTURES_DIR / "lever.json").read_text(encoding="utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "boards-api.greenhouse.io":
            return httpx.Response(200, json=greenhouse_payload)
        if request.url.host == "api.lever.co":
            return httpx.Response(200, json=lever_payload)
        return httpx.Response(404)

    clock = _FixedClock(datetime(2026, 12, 1, 14, 0, tzinfo=UTC))
    engine = create_engine(migrated_db_url)
    session_factory = create_session_factory(engine)
    try:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client,
            session_factory() as session,
        ):
            repo = SqlAlchemyJobRepository(session)
            sources: list[JobSource] = [
                GreenhouseSource("gitlab", "GitLab", client=client, clock=clock),
                LeverSource("spotify", "Spotify", client=client, clock=clock),
            ]
            first_results = await ingest_jobs(sources, repo)
            second_results = await ingest_jobs(sources, repo)
            page = await repo.list_jobs(limit=20, offset=0)

        assert first_results == [
            SourceIngestResult(source="greenhouse:gitlab", fetched=2, inserted=2),
            SourceIngestResult(source="lever:spotify", fetched=2, inserted=2),
        ]
        assert second_results == [
            SourceIngestResult(source="greenhouse:gitlab", fetched=2, updated=2),
            SourceIngestResult(source="lever:spotify", fetched=2, updated=2),
        ]
        assert page.total == 4
        assert {job.source for job in page.items} == {"greenhouse", "lever"}
    finally:
        await engine.dispose()
