import hashlib
import logging
from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.inbound.domain import InboundEmail
from app.inbound.errors import InvalidEmailPayload
from app.inbound.service import InboundEmailService
from app.users.domain import User
from app.users.errors import EmailAlreadyRegistered, InboundAddressCollision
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

    def set_active(self, user_id: UUID, active: bool) -> None:
        existing = self._by_id[user_id]
        self._by_id[user_id] = User(
            id=existing.id,
            email=existing.email,
            inbound_local_part=existing.inbound_local_part,
            password_hash=existing.password_hash,
            is_active=active,
            created_at=existing.created_at,
            updated_at=existing.updated_at,
        )


class FakeInboundEmailRepository:
    def __init__(self) -> None:
        self.items: list[InboundEmail] = []
        self._seen: set[tuple[UUID, str]] = set()

    async def add_if_absent(self, email: InboundEmail) -> bool:
        key = (email.user_id, email.message_id)
        if key in self._seen:
            return False
        self._seen.add(key)
        self.items.append(email)
        return True


def _sample_raw_email(
    *, message_id: str = "<msg-1@example.com>", body: str = "Secret body"
) -> bytes:
    return (
        f"From: recruiter@company.com\r\n"
        f"To: original@example.com\r\n"
        f"Subject: Opportunity\r\n"
        f"Message-ID: {message_id}\r\n"
        f"Date: Mon, 30 Nov 2026 10:00:00 +0000\r\n"
        f"\r\n"
        f"{body}"
    ).encode()


async def test_receive_email_stores_parsed_email_for_matching_user() -> None:
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    user_repo = FakeUserRepository()
    user_service = UserService(
        users=user_repo,
        hasher=FakePasswordHasher(),
        clock=clock,
        inbound_email_domain="in.landed.local",
    )
    user = await user_service.create_user("alice@example.com", "correct-horse-12")
    email_repo = FakeInboundEmailRepository()
    service = InboundEmailService(users=user_service, emails=email_repo, clock=clock)
    raw_body = _sample_raw_email()

    stored = await service.receive_email(f"{user.inbound_local_part}@in.landed.local", raw_body)

    assert stored is True
    assert len(email_repo.items) == 1
    saved = email_repo.items[0]
    assert saved.user_id == user.id
    assert saved.message_id == "<msg-1@example.com>"
    assert saved.from_address == "recruiter@company.com"
    assert saved.subject == "Opportunity"
    assert saved.body_text == "Secret body"
    assert saved.received_at == now
    assert saved.raw_size == len(raw_body)


async def test_receive_email_drops_unknown_wrong_domain_and_inactive_recipient_silently(
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    user_repo = FakeUserRepository()
    user_service = UserService(
        users=user_repo,
        hasher=FakePasswordHasher(),
        clock=clock,
        inbound_email_domain="in.landed.local",
    )
    inactive_user = await user_service.create_user("bob@example.com", "correct-horse-12")
    user_repo.set_active(inactive_user.id, False)
    email_repo = FakeInboundEmailRepository()
    service = InboundEmailService(users=user_service, emails=email_repo, clock=clock)
    raw_body = _sample_raw_email(body="CONFIDENTIAL_BODY_MARKER")

    with caplog.at_level(logging.INFO):
        assert await service.receive_email("missing.1234567890@in.landed.local", raw_body) is False
        assert (
            await service.receive_email(
                f"{inactive_user.inbound_local_part}@wrong.domain", raw_body
            )
            is False
        )
        assert (
            await service.receive_email(
                f"{inactive_user.inbound_local_part}@in.landed.local", raw_body
            )
            is False
        )

    assert email_repo.items == []
    assert len(caplog.records) == 3
    assert "CONFIDENTIAL_BODY_MARKER" not in caplog.text


async def test_receive_email_deduplicates_per_user_and_allows_same_message_for_different_users(
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    user_repo = FakeUserRepository()
    user_service = UserService(
        users=user_repo,
        hasher=FakePasswordHasher(),
        clock=clock,
        inbound_email_domain="in.landed.local",
    )
    alice = await user_service.create_user("alice@example.com", "correct-horse-12")
    bob = await user_service.create_user("bob@example.com", "correct-horse-12")
    email_repo = FakeInboundEmailRepository()
    service = InboundEmailService(users=user_service, emails=email_repo, clock=clock)
    raw_body = _sample_raw_email(message_id="<dup-1@example.com>", body="PRIVATE_BODY_TEXT")

    with caplog.at_level(logging.INFO):
        assert (
            await service.receive_email(f"{alice.inbound_local_part}@in.landed.local", raw_body)
            is True
        )
        assert (
            await service.receive_email(f"{alice.inbound_local_part}@in.landed.local", raw_body)
            is False
        )
        assert (
            await service.receive_email(f"{bob.inbound_local_part}@in.landed.local", raw_body)
            is True
        )

    assert len(email_repo.items) == 2
    assert {item.user_id for item in email_repo.items} == {alice.id, bob.id}
    assert "PRIVATE_BODY_TEXT" not in caplog.text


async def test_receive_email_deduplicates_missing_message_id_by_body_sha256() -> None:
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    user_repo = FakeUserRepository()
    user_service = UserService(
        users=user_repo,
        hasher=FakePasswordHasher(),
        clock=clock,
        inbound_email_domain="in.landed.local",
    )
    alice = await user_service.create_user("alice@example.com", "correct-horse-12")
    email_repo = FakeInboundEmailRepository()
    service = InboundEmailService(users=user_service, emails=email_repo, clock=clock)
    raw_body = b"From: sender@example.com\r\n\r\nNo message id"

    assert (
        await service.receive_email(f"{alice.inbound_local_part}@in.landed.local", raw_body) is True
    )
    assert (
        await service.receive_email(f"{alice.inbound_local_part}@in.landed.local", raw_body)
        is False
    )
    assert len(email_repo.items) == 1
    assert email_repo.items[0].message_id == hashlib.sha256(raw_body).hexdigest()


async def test_receive_email_rejects_garbage_even_for_unknown_recipient() -> None:
    now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    user_service = UserService(
        users=FakeUserRepository(),
        hasher=FakePasswordHasher(),
        clock=clock,
        inbound_email_domain="in.landed.local",
    )
    email_repo = FakeInboundEmailRepository()
    service = InboundEmailService(users=user_service, emails=email_repo, clock=clock)

    with pytest.raises(InvalidEmailPayload):
        await service.receive_email("unknown.1234567890@in.landed.local", b"not an email")
