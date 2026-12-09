from uuid import UUID

from app.clock import Clock
from app.preferences.domain import (
    PreferencesInput,
    UserPreferences,
    UserPreferencesRepository,
    default_user_preferences,
    validate_and_normalize_preferences,
)


class UserPreferencesService:
    """Application service for reading and replacing user job-search preferences."""

    def __init__(
        self,
        preferences: UserPreferencesRepository,
        clock: Clock,
    ) -> None:
        self._preferences = preferences
        self._clock = clock

    async def get_preferences(self, user_id: UUID) -> UserPreferences:
        """Return stored preferences for user_id, or empty defaults if none exist."""
        stored = await self._preferences.get_by_user_id(user_id)
        if stored is None:
            return default_user_preferences(user_id)
        return stored

    async def update_preferences(
        self,
        user_id: UUID,
        raw: PreferencesInput,
    ) -> UserPreferences:
        """Validate, normalize, and fully replace stored preferences for user_id."""
        normalized = validate_and_normalize_preferences(raw)
        return await self._preferences.upsert(user_id, normalized, self._clock.now())
