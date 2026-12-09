from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.clock import Clock
from app.db import get_session
from app.feed.service import FeedService
from app.jobs.repository import SqlAlchemyJobRepository
from app.preferences.repository import SqlAlchemyUserPreferencesRepository
from app.preferences.service import UserPreferencesService


def get_feed_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> FeedService:
    """Build FeedService with request-scoped repositories and the app clock."""
    clock: Clock = request.app.state.clock
    return FeedService(
        jobs=SqlAlchemyJobRepository(session),
        preferences=UserPreferencesService(
            preferences=SqlAlchemyUserPreferencesRepository(session),
            clock=clock,
        ),
    )
