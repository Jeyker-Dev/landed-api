import re
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

import app.users.service as user_service_module
from app.errors import BusinessRuleError
from app.users.domain import User
from app.users.errors import EmailAlreadyRegistered, InboundAddressCollision, PasswordTooShort
from app.users.service import UserService


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current


class FakePasswordHasher:
    def hash(self, password: str) -> str:
        return f"hashed:{password}"


class FakeUserRepository:
    def __init__(self) -> None:
        self._by_id: dict[UUID, User] = {}

    async def get_by_id(self, user_id: UUID) -> User | None:
        return self._by_id.get(user_id)

    async def get_by_email(self, email: str) -> User | None:
        return next((user for user in self._by_id.values() if user.email == email), None)

    async def get_by_inbound_local_part(self, local_part: str) -> User | None:
        normalized = local_part.strip().lower()
        return next(
            (user for user in self._by_id.values() if user.inbound_local_part == normalized),
            None,
        )

    async def add(self, user: User) -> User:
        if await self.get_by_email(user.email) is not None:
            raise EmailAlreadyRegistered(user.email)
        if await self.get_by_inbound_local_part(user.inbound_local_part) is not None:
            raise InboundAddressCollision(user.inbound_local_part)
        self._by_id[user.id] = user
        return user


def _make_service(
    repo: FakeUserRepository | None = None,
    now: datetime | None = None,
    inbound_email_domain: str = "in.landed.local",
) -> UserService:
    return UserService(
        users=repo or FakeUserRepository(),
        hasher=FakePasswordHasher(),
        clock=FakeClock(now or datetime(2026, 11, 16, 12, 0, tzinfo=UTC)),
        inbound_email_domain=inbound_email_domain,
    )


async def test_create_user_normalizes_email_and_uses_injected_clock() -> None:
    fixed_now = datetime(2026, 11, 16, 14, 30, tzinfo=UTC)
    repo = FakeUserRepository()
    service = _make_service(repo=repo, now=fixed_now)

    user = await service.create_user("  Alice@Example.COM  ", "correct-horse-12")

    assert user.email == "alice@example.com"
    assert re.fullmatch(r"alice\.[a-z0-9]{10}", user.inbound_local_part) is not None
    assert user.password_hash == "hashed:correct-horse-12"
    assert user.is_active is True
    assert user.created_at == fixed_now
    assert user.updated_at == fixed_now
    assert await repo.get_by_id(user.id) == user


async def test_create_user_retries_on_inbound_collision_and_succeeds_on_second_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeUserRepository()
    candidates = iter(["alice.0000000001", "alice.0000000001", "alice.0000000002"])
    monkeypatch.setattr(
        user_service_module, "generate_inbound_local_part", lambda _e: next(candidates)
    )
    service = _make_service(repo=repo)

    first = await service.create_user("alice1@example.com", "correct-horse-12")
    second = await service.create_user("alice2@example.com", "correct-horse-12")

    assert first.inbound_local_part == "alice.0000000001"
    assert second.inbound_local_part == "alice.0000000002"


async def test_create_user_raises_after_five_inbound_collisions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeUserRepository()
    setup_service = _make_service(repo=repo)
    monkeypatch.setattr(
        user_service_module, "generate_inbound_local_part", lambda _e: "alice.colliding1"
    )
    await setup_service.create_user("alice1@example.com", "correct-horse-12")

    attempts = 0

    def always_colliding(_email: str) -> str:
        nonlocal attempts
        attempts += 1
        return "alice.colliding1"

    monkeypatch.setattr(user_service_module, "generate_inbound_local_part", always_colliding)
    service = _make_service(repo=repo)

    with pytest.raises(InboundAddressCollision) as exc_info:
        await service.create_user("alice2@example.com", "correct-horse-12")

    assert isinstance(exc_info.value, BusinessRuleError)
    assert attempts == 5
    assert await repo.get_by_email("alice2@example.com") is None


async def test_get_by_inbound_email_matches_case_insensitively_and_checks_domain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = FakeUserRepository()
    monkeypatch.setattr(
        user_service_module, "generate_inbound_local_part", lambda _e: "alice.8f3k2q1234"
    )
    service = _make_service(repo=repo, inbound_email_domain="in.landed.local")
    created = await service.create_user("alice@example.com", "correct-horse-12")

    assert await service.get_by_inbound_email("alice.8f3k2q1234@in.landed.local") == created
    assert await service.get_by_inbound_email("  ALICE.8F3K2Q1234@IN.LANDED.LOCAL ") == created
    assert await service.get_by_inbound_email("alice.8f3k2q1234@wrong.domain") is None
    assert await service.get_by_inbound_email("unknown.1234567890@in.landed.local") is None


async def test_create_user_accepts_exactly_12_character_password() -> None:
    service = _make_service()

    user = await service.create_user("alice@example.com", "a" * 12)

    assert user.email == "alice@example.com"


async def test_create_user_rejects_password_shorter_than_12_chars() -> None:
    service = _make_service()

    with pytest.raises(PasswordTooShort) as exc_info:
        await service.create_user("alice@example.com", "a" * 11)

    assert isinstance(exc_info.value, BusinessRuleError)


async def test_create_user_rejects_duplicate_email_after_normalization() -> None:
    service = _make_service()
    await service.create_user("alice@example.com", "correct-horse-12")

    with pytest.raises(EmailAlreadyRegistered) as exc_info:
        await service.create_user("  ALICE@example.com ", "another-secret-12")

    assert isinstance(exc_info.value, BusinessRuleError)


async def test_get_by_id_and_get_by_email_normalize_lookup() -> None:
    service = _make_service()
    created = await service.create_user("alice@example.com", "correct-horse-12")

    assert await service.get_by_id(created.id) == created
    assert await service.get_by_id(uuid4()) is None
    assert await service.get_by_email("  ALICE@Example.COM ") == created
    assert await service.get_by_email("missing@example.com") is None
