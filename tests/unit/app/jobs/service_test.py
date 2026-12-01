from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import uuid4

from app.jobs.domain import Job, JobIn, JobPage, UpsertResult, build_dedup_key
from app.jobs.service import JobService


class FakeJobRepository:
    def __init__(self) -> None:
        self.items: list[Job] = []

    async def upsert_many(self, jobs: Sequence[JobIn]) -> UpsertResult:
        inserted = 0
        updated = 0
        skipped = 0
        for job in jobs:
            dedup_key = build_dedup_key(job.company, job.title)
            existing_idx = next(
                (
                    idx
                    for idx, item in enumerate(self.items)
                    if item.source == job.source and item.external_id == job.external_id
                ),
                None,
            )
            if existing_idx is not None:
                existing = self.items[existing_idx]
                self.items[existing_idx] = Job(
                    id=existing.id,
                    source=job.source,
                    external_id=job.external_id,
                    url=job.url,
                    title=job.title,
                    company=job.company,
                    description=job.description,
                    location=job.location,
                    remote_scope=job.remote_scope,
                    salary_min=job.salary_min,
                    salary_max=job.salary_max,
                    salary_currency=job.salary_currency,
                    tags=list(job.tags),
                    posted_at=job.posted_at,
                    fetched_at=job.fetched_at,
                    dedup_key=dedup_key,
                )
                updated += 1
                continue

            if any(
                item.dedup_key == dedup_key and item.source != job.source for item in self.items
            ):
                skipped += 1
                continue

            self.items.append(
                Job(
                    id=uuid4(),
                    source=job.source,
                    external_id=job.external_id,
                    url=job.url,
                    title=job.title,
                    company=job.company,
                    description=job.description,
                    location=job.location,
                    remote_scope=job.remote_scope,
                    salary_min=job.salary_min,
                    salary_max=job.salary_max,
                    salary_currency=job.salary_currency,
                    tags=list(job.tags),
                    posted_at=job.posted_at,
                    fetched_at=job.fetched_at,
                    dedup_key=dedup_key,
                )
            )
            inserted += 1
        return UpsertResult(inserted=inserted, updated=updated, skipped_duplicates=skipped)

    async def list_jobs(self, limit: int = 20, offset: int = 0) -> JobPage:
        ordered = sorted(
            self.items,
            key=lambda item: (
                item.posted_at is not None,
                item.posted_at or datetime.min.replace(tzinfo=UTC),
            ),
            reverse=True,
        )
        return JobPage(items=ordered[offset : offset + limit], total=len(ordered))


async def test_job_service_upsert_and_list_delegates_to_repository() -> None:
    repo = FakeJobRepository()
    service = JobService(jobs=repo)
    t1 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 1, 11, 0, tzinfo=UTC)

    result = await service.upsert_many(
        [
            JobIn(
                source="remotive",
                external_id="1",
                url="https://remotive.com/1",
                title="Python Engineer",
                company="Acme Inc.",
                posted_at=t1,
                fetched_at=t2,
                tags=["python"],
            ),
            JobIn(
                source="arbeitnow",
                external_id="a1",
                url="https://arbeitnow.com/a1",
                title="Python Engineer",
                company="Acme",
                posted_at=t2,
                fetched_at=t2,
            ),
        ]
    )

    assert result == UpsertResult(inserted=1, updated=0, skipped_duplicates=1)

    page = await service.list_jobs(limit=10, offset=0)
    assert page.total == 1
    assert len(page.items) == 1
    assert page.items[0].source == "remotive"
