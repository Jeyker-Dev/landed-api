from datetime import UTC, datetime
from uuid import UUID, uuid4

from app.feed.service import FeedService
from app.jobs.domain import Job, JobIn, JobPage, UpsertResult
from app.preferences.domain import NormalizedPreferences, UserPreferences
from app.preferences.service import UserPreferencesService

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


class FakeClock:
    def now(self) -> datetime:
        return NOW


class FakeJobRepository:
    def __init__(self, jobs: list[Job]) -> None:
        self._jobs = jobs

    async def upsert_many(self, jobs: list[JobIn]) -> UpsertResult:
        _ = jobs
        return UpsertResult(inserted=0, updated=0, skipped_duplicates=0)

    async def list_jobs(self, *, limit: int, offset: int) -> JobPage:
        return JobPage(items=self._jobs[offset : offset + limit], total=len(self._jobs))

    async def list_all(self) -> list[Job]:
        return list(self._jobs)


class FakeUserPreferencesRepository:
    def __init__(self, stored: UserPreferences | None) -> None:
        self._stored = stored

    async def get_by_user_id(self, user_id: UUID) -> UserPreferences | None:
        _ = user_id
        return self._stored

    async def upsert(
        self,
        user_id: UUID,
        preferences: NormalizedPreferences,
        updated_at: datetime,
    ) -> UserPreferences:
        _ = (user_id, preferences, updated_at)
        raise NotImplementedError


def _job(external_id: str, remote_scope: str | None, *, tags: list[str] | None = None) -> Job:
    return Job(
        id=uuid4(),
        source="remotive",
        external_id=external_id,
        url=f"https://example.com/{external_id}",
        title="Senior Python Engineer",
        company="Acme",
        fetched_at=NOW,
        dedup_key=f"acme|{external_id}",
        remote_scope=remote_scope,
        tags=tags or ["python"],
    )


def _prefs(user_id: UUID, country: str | None) -> UserPreferences:
    return UserPreferences(
        user_id=user_id,
        seniority=(),
        stack=("python",),
        time_zone=None,
        min_salary=None,
        min_salary_currency=None,
        languages=(),
        country=country,
        updated_at=NOW,
    )


async def test_feed_service_excludes_non_matching_country_locks_before_total_and_pagination() -> (
    None
):
    user_id = uuid4()
    jobs = [
        _job("us-locked", "remote: United States"),
        _job("ar-locked", "Remote - Argentina"),
        _job("regional", "Americas only"),
        _job("worldwide", "Remote - Worldwide"),
    ]
    service = FeedService(
        jobs=FakeJobRepository(jobs),
        preferences=UserPreferencesService(
            preferences=FakeUserPreferencesRepository(_prefs(user_id, "AR")),
            clock=FakeClock(),
        ),
    )

    page = await service.list_feed(user_id, limit=2, offset=0)

    assert page.total == 3
    returned_ids = [item.job.external_id for item in page.items]
    assert "us-locked" not in returned_ids
    assert len(returned_ids) == 2

    second_page = await service.list_feed(user_id, limit=2, offset=2)
    assert second_page.total == 3
    assert [item.job.external_id for item in second_page.items] == ["regional"]
