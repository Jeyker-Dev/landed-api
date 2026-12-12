from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.preferences.domain import (
    NormalizedPreferences,
    PreferencesInput,
    Seniority,
    UserPreferences,
)
from app.preferences.errors import InvalidPreferences
from app.preferences.service import UserPreferencesService


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current


class FakeUserPreferencesRepository:
    def __init__(self) -> None:
        self._by_user_id: dict[UUID, UserPreferences] = {}

    async def get_by_user_id(self, user_id: UUID) -> UserPreferences | None:
        return self._by_user_id.get(user_id)

    async def upsert(
        self,
        user_id: UUID,
        preferences: NormalizedPreferences,
        updated_at: datetime,
    ) -> UserPreferences:
        stored = UserPreferences(
            user_id=user_id,
            seniority=preferences.seniority,
            stack=preferences.stack,
            time_zone=preferences.time_zone,
            min_salary=preferences.min_salary,
            min_salary_currency=preferences.min_salary_currency,
            languages=preferences.languages,
            country=preferences.country,
            updated_at=updated_at,
        )
        self._by_user_id[user_id] = stored
        return stored


async def test_get_preferences_returns_defaults_when_user_has_none() -> None:
    user_id = uuid4()
    service = UserPreferencesService(
        preferences=FakeUserPreferencesRepository(),
        clock=FakeClock(datetime(2026, 12, 9, 12, 0, tzinfo=UTC)),
    )

    prefs = await service.get_preferences(user_id)

    assert prefs == UserPreferences(
        user_id=user_id,
        seniority=(),
        stack=(),
        time_zone=None,
        min_salary=None,
        min_salary_currency=None,
        languages=(),
        country=None,
        updated_at=None,
    )


async def test_update_preferences_normalizes_uses_clock_and_replaces_existing() -> None:
    user_id = uuid4()
    t1 = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    t2 = datetime(2026, 12, 9, 13, 0, tzinfo=UTC)
    clock = FakeClock(t1)
    repo = FakeUserPreferencesRepository()
    service = UserPreferencesService(preferences=repo, clock=clock)

    first = await service.update_preferences(
        user_id,
        PreferencesInput(
            seniority=[" Senior ", "mid", "SENIOR"],
            stack=["py", "PostgreSQL", "postgres"],
            time_zone=" America/New_York ",
            min_salary=100000,
            min_salary_currency=" usd ",
            languages=[" EN ", "es", "en"],
            country=" ar ",
        ),
    )
    assert first == UserPreferences(
        user_id=user_id,
        seniority=(Seniority.SENIOR, Seniority.MID),
        stack=("python", "postgresql"),
        time_zone="America/New_York",
        min_salary=100000,
        min_salary_currency="USD",
        languages=("en", "es"),
        country="AR",
        updated_at=t1,
    )

    clock._current = t2
    replaced = await service.update_preferences(
        user_id,
        PreferencesInput(
            seniority=[],
            stack=["k8s"],
            time_zone=None,
            min_salary=None,
            min_salary_currency=None,
            languages=[],
            country=None,
        ),
    )
    assert replaced == UserPreferences(
        user_id=user_id,
        seniority=(),
        stack=("kubernetes",),
        time_zone=None,
        min_salary=None,
        min_salary_currency=None,
        languages=(),
        country=None,
        updated_at=t2,
    )
    assert await service.get_preferences(user_id) == replaced


async def test_update_preferences_rejects_invalid_input_without_persisting() -> None:
    user_id = uuid4()
    repo = FakeUserPreferencesRepository()
    service = UserPreferencesService(
        preferences=repo,
        clock=FakeClock(datetime(2026, 12, 9, 12, 0, tzinfo=UTC)),
    )

    with pytest.raises(InvalidPreferences):
        await service.update_preferences(
            user_id,
            PreferencesInput(stack=["unknown-tech"]),
        )

    assert await repo.get_by_user_id(user_id) is None
