from pydantic import BaseModel

from app.jobs.schemas import JobResponse


class ScoreReasonResponse(BaseModel):
    """One rule outcome explaining part of a job's score."""

    rule: str
    points: int
    detail: str


class FeedItemResponse(BaseModel):
    """A job offer with its compatibility score and the reasons behind it."""

    job: JobResponse
    score: int
    reasons: list[ScoreReasonResponse]


class FeedResponse(BaseModel):
    """Paginated HTTP response returned by GET /feed."""

    items: list[FeedItemResponse]
    total: int
    limit: int
    offset: int
