from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class JobResponse(BaseModel):
    """Public HTTP representation of a normalized job offer."""

    id: UUID
    source: str
    external_id: str
    url: str
    title: str
    company: str
    description: str | None
    location: str | None
    remote_scope: str | None
    salary_min: int | None
    salary_max: int | None
    salary_currency: str | None
    tags: list[str]
    posted_at: datetime | None
    fetched_at: datetime
    dedup_key: str


class JobListResponse(BaseModel):
    """Paginated HTTP response returned by GET /jobs."""

    items: list[JobResponse]
    total: int
    limit: int
    offset: int
