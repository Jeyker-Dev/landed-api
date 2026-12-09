from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.clock import Clock
from app.db import get_session
from app.preferences.repository import SqlAlchemyUserPreferencesRepository
from app.preferences.service import UserPreferencesService


def get_user_preferences_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> UserPreferencesService:
    """Build UserPreferencesService with a request-scoped repository and app clock."""
    clock: Clock = request.app.state.clock
    return UserPreferencesService(
        preferences=SqlAlchemyUserPreferencesRepository(session),
        clock=clock,
    )
