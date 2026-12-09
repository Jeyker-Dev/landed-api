from collections.abc import Sequence
from uuid import uuid4

from sqlalchemy import func, or_, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.domain import Job, JobIn, JobPage, UpsertResult, build_dedup_key
from app.jobs.models import JobModel


def _to_domain(model: JobModel) -> Job:
    return Job(
        id=model.id,
        source=model.source,
        external_id=model.external_id,
        url=model.url,
        title=model.title,
        company=model.company,
        description=model.description,
        location=model.location,
        remote_scope=model.remote_scope,
        salary_min=model.salary_min,
        salary_max=model.salary_max,
        salary_currency=model.salary_currency,
        tags=list(model.tags),
        posted_at=model.posted_at,
        fetched_at=model.fetched_at,
        dedup_key=model.dedup_key,
    )


def _apply_mutable_fields(model: JobModel, job: JobIn, dedup_key: str) -> None:
    model.url = job.url
    model.title = job.title
    model.company = job.company
    model.description = job.description
    model.location = job.location
    model.remote_scope = job.remote_scope
    model.salary_min = job.salary_min
    model.salary_max = job.salary_max
    model.salary_currency = job.salary_currency
    model.tags = list(job.tags)
    model.posted_at = job.posted_at
    model.fetched_at = job.fetched_at
    model.dedup_key = dedup_key


def _build_new_model(job: JobIn, dedup_key: str) -> JobModel:
    return JobModel(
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


class SqlAlchemyJobRepository:
    """SQLAlchemy implementation of JobRepository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _load_existing_lookup(
        self,
        external_keys: set[tuple[str, str]],
        dedup_keys: set[str],
    ) -> tuple[dict[tuple[str, str], JobModel], dict[str, set[str]]]:
        stmt = select(JobModel).where(
            or_(
                tuple_(JobModel.source, JobModel.external_id).in_(external_keys),
                JobModel.dedup_key.in_(dedup_keys),
            )
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        by_external: dict[tuple[str, str], JobModel] = {}
        sources_by_dedup: dict[str, set[str]] = {}
        for row in rows:
            by_external[(row.source, row.external_id)] = row
            sources_by_dedup.setdefault(row.dedup_key, set()).add(row.source)
        return by_external, sources_by_dedup

    async def upsert_many(self, jobs: Sequence[JobIn]) -> UpsertResult:
        """Insert, update same-source, and skip cross-source duplicate job offers."""
        if not jobs:
            return UpsertResult()

        prepared = [(job, build_dedup_key(job.company, job.title)) for job in jobs]
        external_keys = {(job.source, job.external_id) for job, _ in prepared}
        dedup_keys = {dedup_key for _, dedup_key in prepared}
        by_external, sources_by_dedup = await self._load_existing_lookup(external_keys, dedup_keys)

        inserted = 0
        updated = 0
        skipped_duplicates = 0

        for job, dedup_key in prepared:
            ext_key = (job.source, job.external_id)
            existing = by_external.get(ext_key)
            if existing is not None:
                _apply_mutable_fields(existing, job, dedup_key)
                sources_by_dedup.setdefault(dedup_key, set()).add(job.source)
                updated += 1
                continue

            existing_sources = sources_by_dedup.get(dedup_key, set())
            if any(source != job.source for source in existing_sources):
                skipped_duplicates += 1
                continue

            model = _build_new_model(job, dedup_key)
            self._session.add(model)
            by_external[ext_key] = model
            sources_by_dedup.setdefault(dedup_key, set()).add(job.source)
            inserted += 1

        await self._session.commit()
        return UpsertResult(
            inserted=inserted,
            updated=updated,
            skipped_duplicates=skipped_duplicates,
        )

    async def list_jobs(self, limit: int = 20, offset: int = 0) -> JobPage:
        """Return a page of jobs ordered by posted_at DESC NULLS LAST."""
        total_stmt = select(func.count()).select_from(JobModel)
        total = (await self._session.execute(total_stmt)).scalar_one()

        items_stmt = (
            select(JobModel)
            .order_by(
                JobModel.posted_at.desc().nulls_last(),
                JobModel.fetched_at.desc(),
                JobModel.id.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = (await self._session.execute(items_stmt)).scalars().all()
        return JobPage(items=[_to_domain(row) for row in rows], total=total)

    async def list_all(self) -> list[Job]:
        """Return every stored job ordered by posted_at DESC NULLS LAST."""
        stmt = select(JobModel).order_by(
            JobModel.posted_at.desc().nulls_last(),
            JobModel.fetched_at.desc(),
            JobModel.id.asc(),
        )
        rows = (await self._session.execute(stmt)).scalars().all()
        return [_to_domain(row) for row in rows]
