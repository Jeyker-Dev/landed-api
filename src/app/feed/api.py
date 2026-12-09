from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.auth.dependencies import get_current_user
from app.feed.dependencies import get_feed_service
from app.feed.schemas import FeedItemResponse, FeedResponse, ScoreReasonResponse
from app.feed.service import FeedService
from app.jobs.schemas import JobResponse
from app.users.domain import User

router = APIRouter(prefix="/feed", tags=["feed"])

DEFAULT_FEED_LIMIT = 20
MAX_FEED_LIMIT = 100


@router.get("", response_model=FeedResponse)
async def list_feed(
    current_user: Annotated[User, Depends(get_current_user)],
    feed_service: Annotated[FeedService, Depends(get_feed_service)],
    limit: Annotated[int, Query(ge=1, le=MAX_FEED_LIMIT)] = DEFAULT_FEED_LIMIT,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FeedResponse:
    """Return the requesting user's job feed, scored and sorted by compatibility."""
    page = await feed_service.list_feed(current_user.id, limit=limit, offset=offset)
    return FeedResponse(
        items=[
            FeedItemResponse(
                job=JobResponse.model_validate(item.job, from_attributes=True),
                score=item.score,
                reasons=[
                    ScoreReasonResponse(rule=r.rule, points=r.points, detail=r.detail)
                    for r in item.reasons
                ],
            )
            for item in page.items
        ],
        total=page.total,
        limit=limit,
        offset=offset,
    )
