import logging
from collections.abc import Sequence

from app.jobs.domain import (
    JobIn,
    JobPage,
    JobRepository,
    JobSource,
    SourceIngestResult,
    UpsertResult,
)

logger = logging.getLogger(__name__)


class JobService:
    """Application service handling normalized job persistence and queries."""

    def __init__(self, jobs: JobRepository) -> None:
        self._jobs = jobs

    async def upsert_many(self, jobs: Sequence[JobIn]) -> UpsertResult:
        """Persist normalized jobs, updating same-source rows and skipping duplicates."""
        return await self._jobs.upsert_many(jobs)

    async def list_jobs(self, limit: int = 20, offset: int = 0) -> JobPage:
        """Return paginated normalized job offers ordered newest-posted first."""
        return await self._jobs.list_jobs(limit=limit, offset=offset)


async def ingest_jobs(
    sources: Sequence[JobSource],
    repository: JobRepository,
) -> list[SourceIngestResult]:
    """Fetch and persist jobs from each source independently, isolating source errors."""
    results: list[SourceIngestResult] = []
    for source in sources:
        try:
            fetched_jobs = await source.fetch()
            upsert = await repository.upsert_many(fetched_jobs)
        except Exception as exc:
            logger.exception("Failed to ingest jobs from source=%s", source.name)
            error_message = str(exc).strip() or type(exc).__name__
            results.append(SourceIngestResult(source=source.name, error=error_message))
            continue

        results.append(
            SourceIngestResult(
                source=source.name,
                fetched=len(fetched_jobs),
                inserted=upsert.inserted,
                updated=upsert.updated,
                skipped_duplicates=upsert.skipped_duplicates,
                error=None,
            )
        )
    return results
