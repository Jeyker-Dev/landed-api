import json
import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

import app.jobs.ingest as ingest_module
from app.config import get_settings
from app.jobs.domain import JobIn, JobSource, SourceIngestResult
from app.jobs.service import ingest_jobs
from app.jobs.sources import (
    GreenhouseSource,
    JobBoardsConfigError,
    LeverSource,
    RemoteOkSource,
    RemotiveSource,
)
from tests.unit.app.jobs.service_test import FakeJobRepository


class _SuccessSource:
    def __init__(self, name: str, jobs: list[JobIn]) -> None:
        self.name = name
        self._jobs = jobs

    async def fetch(self) -> list[JobIn]:
        return list(self._jobs)


class _FailingSource:
    def __init__(self, name: str, exc: Exception) -> None:
        self.name = name
        self._exc = exc

    async def fetch(self) -> list[JobIn]:
        raise self._exc


@pytest.mark.parametrize(
    "exc",
    [
        httpx.TimeoutException("timed out"),
        httpx.HTTPStatusError(
            "bad status",
            request=httpx.Request("GET", "https://remotive.com/api/remote-jobs"),
            response=httpx.Response(502),
        ),
        ValueError("Expecting value: line 1 column 1"),
    ],
)
async def test_ingest_jobs_isolates_failing_source_and_persists_others(
    exc: Exception,
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    repo = FakeJobRepository()
    failing = _FailingSource("remotive", exc)
    working = _SuccessSource(
        "remoteok",
        [
            JobIn(
                source="remoteok",
                external_id="101",
                url="https://remoteok.com/jobs/101",
                title="Senior Python Engineer",
                company="Acme Inc.",
                fetched_at=now,
            )
        ],
    )

    with caplog.at_level(logging.ERROR, logger="app.jobs"):
        results = await ingest_jobs([failing, working], repo)

    assert results == [
        SourceIngestResult(
            source="remotive",
            fetched=0,
            inserted=0,
            updated=0,
            skipped_duplicates=0,
            error=str(exc),
        ),
        SourceIngestResult(
            source="remoteok",
            fetched=1,
            inserted=1,
            updated=0,
            skipped_duplicates=0,
            error=None,
        ),
    ]
    page = await repo.list_jobs()
    assert page.total == 1
    assert page.items[0].source == "remoteok"
    assert any("remotive" in record.message for record in caplog.records)


def test_log_ingest_results_emits_one_structured_line_per_source(
    caplog: pytest.LogCaptureFixture,
) -> None:
    results = [
        SourceIngestResult(
            source="remotive",
            fetched=10,
            inserted=7,
            updated=2,
            skipped_duplicates=1,
            error=None,
        ),
        SourceIngestResult(
            source="remoteok",
            fetched=0,
            inserted=0,
            updated=0,
            skipped_duplicates=0,
            error="HTTP 503\nretry later",
        ),
    ]

    with caplog.at_level(logging.INFO, logger="app.jobs"):
        ingest_module.log_ingest_results(results)

    info_lines = [r.message for r in caplog.records if r.levelno == logging.INFO]
    assert len(info_lines) == 2
    assert (
        "source=remotive fetched=10 inserted=7 updated=2 skipped_duplicates=1 error=none"
        in info_lines[0]
    )
    assert "\n" not in info_lines[1]
    assert "source=remoteok fetched=0 inserted=0 updated=0 skipped_duplicates=0" in info_lines[1]
    assert "HTTP 503" in info_lines[1]


def test_ingest_main_returns_nonzero_when_any_source_fails(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def fake_run_ok() -> list[SourceIngestResult]:
        results = [
            SourceIngestResult(source="remotive", fetched=2, inserted=2),
            SourceIngestResult(source="remoteok", fetched=1, inserted=1),
        ]
        ingest_module.log_ingest_results(results)
        return results

    async def fake_run_partial_fail() -> list[SourceIngestResult]:
        results = [
            SourceIngestResult(source="remotive", error="timeout"),
            SourceIngestResult(source="remoteok", fetched=1, inserted=1),
        ]
        ingest_module.log_ingest_results(results)
        return results

    monkeypatch.setattr(ingest_module, "run_ingest", fake_run_ok)
    with caplog.at_level(logging.INFO, logger="app.jobs"):
        assert ingest_module.main() == 0

    monkeypatch.setattr(ingest_module, "run_ingest", fake_run_partial_fail)
    with caplog.at_level(logging.INFO, logger="app.jobs"):
        assert ingest_module.main() == 1


def test_scheduler_crontab_schedules_jobs_ingest_every_4_hours() -> None:
    crontab = Path("docker/scheduler/crontab").read_text(encoding="utf-8")
    lines = [line.strip() for line in crontab.splitlines() if line.strip()]
    assert "0 */4 * * * python -m app.jobs.ingest" in lines


def test_build_default_sources_includes_one_source_per_configured_board(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    boards_file = tmp_path / "boards.toml"
    boards_file.write_text(
        '[[greenhouse]]\nboard_token = "gitlab"\ncompany = "GitLab"\n\n'
        '[[greenhouse]]\nboard_token = "vercel"\ncompany = "Vercel"\n\n'
        '[[lever]]\nsite = "spotify"\ncompany = "Spotify"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("JOB_BOARDS_FILE", str(boards_file))

    sources = ingest_module.build_default_sources()

    assert len(sources) == 5
    assert isinstance(sources[0], RemotiveSource)
    assert isinstance(sources[1], RemoteOkSource)
    assert isinstance(sources[2], GreenhouseSource)
    assert isinstance(sources[3], GreenhouseSource)
    assert isinstance(sources[4], LeverSource)
    assert [s.name for s in sources] == [
        "remotive",
        "remoteok",
        "greenhouse:gitlab",
        "greenhouse:vercel",
        "lever:spotify",
    ]


async def test_run_ingest_raises_clear_error_when_boards_file_missing_or_invalid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    missing = tmp_path / "missing_boards.toml"
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://app:app@localhost:5432/app")
    monkeypatch.setenv("JWT_SECRET", "a" * 32)
    monkeypatch.setenv("INBOUND_WEBHOOK_SECRET", "b" * 32)
    monkeypatch.setenv("JOB_BOARDS_FILE", str(missing))
    get_settings.cache_clear()
    try:
        with pytest.raises(JobBoardsConfigError, match="missing_boards.toml"):
            await ingest_module.run_ingest()
    finally:
        get_settings.cache_clear()


async def test_one_failing_board_does_not_affect_other_boards() -> None:
    fixtures_dir = Path(__file__).resolve().parents[3] / "fixtures" / "jobs"
    greenhouse_payload = json.loads((fixtures_dir / "greenhouse.json").read_text(encoding="utf-8"))
    lever_payload = json.loads((fixtures_dir / "lever.json").read_text(encoding="utf-8"))

    def handler(request: httpx.Request) -> httpx.Response:
        if "/boards/broken/jobs" in str(request.url):
            return httpx.Response(503, text="Service Unavailable")
        if "/boards/gitlab/jobs" in str(request.url):
            return httpx.Response(200, json=greenhouse_payload)
        if "/postings/spotify" in str(request.url):
            return httpx.Response(200, json=lever_payload)
        return httpx.Response(404)

    repo = FakeJobRepository()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        sources: list[JobSource] = [
            GreenhouseSource("broken", "Broken Co", client=client),
            GreenhouseSource("gitlab", "GitLab", client=client),
            LeverSource("spotify", "Spotify", client=client),
        ]
        results = await ingest_jobs(sources, repo)

    assert len(results) == 3
    assert results[0].source == "greenhouse:broken"
    assert results[0].error is not None
    assert results[1] == SourceIngestResult(
        source="greenhouse:gitlab",
        fetched=2,
        inserted=2,
        updated=0,
        skipped_duplicates=0,
        error=None,
    )
    assert results[2] == SourceIngestResult(
        source="lever:spotify",
        fetched=2,
        inserted=2,
        updated=0,
        skipped_duplicates=0,
        error=None,
    )
    page = await repo.list_jobs(limit=20, offset=0)
    assert page.total == 4
