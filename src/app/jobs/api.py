from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.auth.dependencies import get_current_user
from app.jobs.dependencies import get_job_service
from app.jobs.domain import Job
from app.jobs.schemas import JobListResponse, JobResponse
from app.jobs.service import JobService
from app.users.domain import User

DEFAULT_JOBS_LIMIT = 20
MAX_JOBS_LIMIT = 100

router = APIRouter(prefix="/jobs", tags=["jobs"])


def _to_job_response(job: Job) -> JobResponse:
    return JobResponse(
        id=job.id,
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
        tags=job.tags,
        posted_at=job.posted_at,
        fetched_at=job.fetched_at,
        dedup_key=job.dedup_key,
    )


@router.get("", response_model=JobListResponse)
async def list_jobs(
    _current_user: Annotated[User, Depends(get_current_user)],
    job_service: Annotated[JobService, Depends(get_job_service)],
    limit: Annotated[int, Query(ge=1, le=MAX_JOBS_LIMIT)] = DEFAULT_JOBS_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> JobListResponse:
    """List normalized job offers ordered by posted_at desc nulls last."""
    page = await job_service.list_jobs(limit=limit, offset=offset)
    return JobListResponse(
        items=[_to_job_response(item) for item in page.items],
        total=page.total,
        limit=limit,
        offset=offset,
    )
