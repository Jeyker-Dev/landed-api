from dataclasses import dataclass
from uuid import UUID

from app.feed.domain import ScoredJob, score_job
from app.jobs.domain import JobRepository
from app.preferences.service import UserPreferencesService


@dataclass(frozen=True, slots=True)
class FeedPage:
    """One page of scored jobs for a user, sorted by score descending."""

    items: list[ScoredJob]
    total: int


class FeedService:
    """Scores every stored job against the requesting user's preferences."""

    def __init__(
        self,
        jobs: JobRepository,
        preferences: UserPreferencesService,
    ) -> None:
        self._jobs = jobs
        self._preferences = preferences

    async def list_feed(self, user_id: UUID, limit: int, offset: int) -> FeedPage:
        """Return a page of jobs ordered by score; ties keep the newest-posted first."""
        prefs = await self._preferences.get_preferences(user_id)
        scored = [
            result
            for job in await self._jobs.list_all()
            if (result := score_job(job, prefs)) is not None
        ]
        scored.sort(key=lambda item: item.score, reverse=True)
        return FeedPage(items=scored[offset : offset + limit], total=len(scored))
