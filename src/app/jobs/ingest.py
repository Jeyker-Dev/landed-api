import asyncio
import logging
from collections.abc import Sequence
from pathlib import Path

from app.clock import Clock, SystemClock
from app.config import get_settings
from app.db import create_engine, create_session_factory
from app.jobs.domain import JobSource, SourceIngestResult
from app.jobs.repository import SqlAlchemyJobRepository
from app.jobs.service import ingest_jobs
from app.jobs.sources import (
    GreenhouseSource,
    LeverSource,
    RemoteOkSource,
    RemotiveSource,
    load_job_boards_config,
)

logger = logging.getLogger("app.jobs.ingest")


def build_default_sources(
    clock: Clock | None = None,
    *,
    boards_file: str | Path | None = None,
) -> list[JobSource]:
    """Build the default external job source adapters including configured boards."""
    resolved_clock = clock or SystemClock()
    boards_config = load_job_boards_config(boards_file)
    sources: list[JobSource] = [
        RemotiveSource(clock=resolved_clock),
        RemoteOkSource(clock=resolved_clock),
    ]
    sources.extend(
        GreenhouseSource(board.board_token, board.company, clock=resolved_clock)
        for board in boards_config.greenhouse
    )
    sources.extend(
        LeverSource(board.site, board.company, clock=resolved_clock)
        for board in boards_config.lever
    )
    return sources


def log_ingest_results(results: Sequence[SourceIngestResult]) -> None:
    """Log one structured info line per source with fetched and upsert counts."""
    for result in results:
        error_text = (
            result.error.replace("\r", " ").replace("\n", " ")
            if result.error is not None
            else "none"
        )
        logger.info(
            "jobs_ingest source=%s fetched=%d inserted=%d updated=%d "
            "skipped_duplicates=%d error=%s",
            result.source,
            result.fetched,
            result.inserted,
            result.updated,
            result.skipped_duplicates,
            error_text,
        )


async def run_ingest(clock: Clock | None = None) -> list[SourceIngestResult]:
    """Run one ingestion pass across all default sources against configured PostgreSQL."""
    settings = get_settings()
    sources = build_default_sources(clock=clock, boards_file=settings.job_boards_file)
    engine = create_engine(settings.database_url)
    try:
        session_factory = create_session_factory(engine)
        async with session_factory() as session:
            repository = SqlAlchemyJobRepository(session)
            results = await ingest_jobs(sources, repository)
    finally:
        await engine.dispose()

    log_ingest_results(results)
    return results


def main() -> int:
    """Configure logging, run job ingestion, and return non-zero if any source failed."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    results = asyncio.run(run_ingest())
    return 1 if any(result.error is not None for result in results) else 0


if __name__ == "__main__":
    raise SystemExit(main())
