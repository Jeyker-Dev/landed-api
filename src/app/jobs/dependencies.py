from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.jobs.repository import SqlAlchemyJobRepository
from app.jobs.service import JobService


def get_job_service(
    session: Annotated[AsyncSession, Depends(get_session)],
) -> JobService:
    """Build JobService with a request-scoped repository."""
    return JobService(jobs=SqlAlchemyJobRepository(session))
