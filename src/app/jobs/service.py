from collections.abc import Sequence

from app.jobs.domain import JobIn, JobPage, JobRepository, UpsertResult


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
