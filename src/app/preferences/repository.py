from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.preferences.domain import NormalizedPreferences, Seniority, UserPreferences
from app.preferences.models import UserPreferencesModel


def _to_domain(model: UserPreferencesModel) -> UserPreferences:
    return UserPreferences(
        user_id=model.user_id,
        seniority=tuple(Seniority(item) for item in model.seniority),
        stack=tuple(model.stack),
        time_zone=model.time_zone,
        min_salary=model.min_salary,
        min_salary_currency=model.min_salary_currency,
        languages=tuple(model.languages),
        country=model.country,
        updated_at=model.updated_at,
    )


class SqlAlchemyUserPreferencesRepository:
    """SQLAlchemy implementation of UserPreferencesRepository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_user_id(self, user_id: UUID) -> UserPreferences | None:
        """Load stored preferences for user_id, or None when never saved."""
        stmt = select(UserPreferencesModel).where(UserPreferencesModel.user_id == user_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return _to_domain(model) if model is not None else None

    async def upsert(
        self,
        user_id: UUID,
        preferences: NormalizedPreferences,
        updated_at: datetime,
    ) -> UserPreferences:
        """Insert or fully replace stored preferences for user_id."""
        seniority_values = [item.value for item in preferences.seniority]
        stack_values = list(preferences.stack)
        language_values = list(preferences.languages)
        stmt = (
            pg_insert(UserPreferencesModel)
            .values(
                user_id=user_id,
                seniority=seniority_values,
                stack=stack_values,
                time_zone=preferences.time_zone,
                min_salary=preferences.min_salary,
                min_salary_currency=preferences.min_salary_currency,
                languages=language_values,
                country=preferences.country,
                updated_at=updated_at,
            )
            .on_conflict_do_update(
                index_elements=[UserPreferencesModel.user_id],
                set_={
                    "seniority": seniority_values,
                    "stack": stack_values,
                    "time_zone": preferences.time_zone,
                    "min_salary": preferences.min_salary,
                    "min_salary_currency": preferences.min_salary_currency,
                    "languages": language_values,
                    "country": preferences.country,
                    "updated_at": updated_at,
                },
            )
            .returning(UserPreferencesModel)
        )
        result = await self._session.execute(stmt)
        model = result.scalar_one()
        await self._session.commit()
        return _to_domain(model)
