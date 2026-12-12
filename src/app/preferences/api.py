from typing import Annotated

from fastapi import APIRouter, Depends

from app.auth.dependencies import get_current_user
from app.preferences.dependencies import get_user_preferences_service
from app.preferences.domain import PreferencesInput, UserPreferences
from app.preferences.schemas import UserPreferencesResponse, UserPreferencesUpdate
from app.preferences.service import UserPreferencesService
from app.users.domain import User

router = APIRouter(prefix="/users/me/preferences", tags=["users"])


def _to_response(preferences: UserPreferences) -> UserPreferencesResponse:
    return UserPreferencesResponse(
        seniority=list(preferences.seniority),
        stack=list(preferences.stack),
        time_zone=preferences.time_zone,
        min_salary=preferences.min_salary,
        min_salary_currency=preferences.min_salary_currency,
        languages=list(preferences.languages),
        country=preferences.country,
        updated_at=preferences.updated_at,
    )


@router.get("", response_model=UserPreferencesResponse)
async def read_user_preferences(
    current_user: Annotated[User, Depends(get_current_user)],
    preferences_service: Annotated[UserPreferencesService, Depends(get_user_preferences_service)],
) -> UserPreferencesResponse:
    """Return the authenticated user's stored preferences or defaults."""
    preferences = await preferences_service.get_preferences(current_user.id)
    return _to_response(preferences)


@router.put("", response_model=UserPreferencesResponse)
async def replace_user_preferences(
    payload: UserPreferencesUpdate,
    current_user: Annotated[User, Depends(get_current_user)],
    preferences_service: Annotated[UserPreferencesService, Depends(get_user_preferences_service)],
) -> UserPreferencesResponse:
    """Replace the authenticated user's full preferences document."""
    preferences = await preferences_service.update_preferences(
        current_user.id,
        PreferencesInput(
            seniority=payload.seniority,
            stack=payload.stack,
            time_zone=payload.time_zone,
            min_salary=payload.min_salary,
            min_salary_currency=payload.min_salary_currency,
            languages=payload.languages,
            country=payload.country,
        ),
    )
    return _to_response(preferences)
