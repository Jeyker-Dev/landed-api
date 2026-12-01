import asyncio
import hashlib
import hmac
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.auth.passwords import PasswordHasher
from app.config import Settings
from app.main import create_app

TEST_JWT_SECRET = "test-secret-key-with-at-least-32-chars"
TEST_INBOUND_WEBHOOK_SECRET = "test-inbound-webhook-secret-32-chars"


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


@pytest.fixture
async def migrated_db_url(test_database_url: str, ensure_test_database: None) -> AsyncIterator[str]:
    _ = ensure_test_database
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", test_database_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    engine = create_async_engine(test_database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE inbound_emails, refresh_tokens, users CASCADE"))
        yield test_database_url
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE inbound_emails, refresh_tokens, users CASCADE"))
        await engine.dispose()


async def _insert_user(
    database_url: str,
    *,
    email: str,
    inbound_local_part: str,
    now: datetime,
) -> str:
    user_id = str(uuid4())
    password_hash = PasswordHasher().hash("correct-horse-12")
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users "
                    "(id, email, inbound_local_part, password_hash, "
                    "is_active, created_at, updated_at) "
                    "VALUES (:id, :email, :inbound_local_part, :password_hash, "
                    "true, :created_at, :updated_at)"
                ),
                {
                    "id": user_id,
                    "email": email,
                    "inbound_local_part": inbound_local_part,
                    "password_hash": password_hash,
                    "created_at": now,
                    "updated_at": now,
                },
            )
    finally:
        await engine.dispose()
    return user_id


def _make_settings(
    database_url: str,
    *,
    inbound_max_bytes: int = 5 * 1024 * 1024,
) -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
        inbound_email_domain="in.landed.local",
        inbound_webhook_secret=SecretStr(TEST_INBOUND_WEBHOOK_SECRET),
        inbound_max_bytes=inbound_max_bytes,
    )


def _sign_headers(
    *,
    recipient: str,
    timestamp: int,
    raw_body: bytes,
    secret: str = TEST_INBOUND_WEBHOOK_SECRET,
) -> dict[str, str]:
    ts = str(timestamp)
    payload = f"{ts}.{recipient}.".encode() + raw_body
    signature = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return {
        "Content-Type": "message/rfc822",
        "X-Landed-Recipient": recipient,
        "X-Landed-Timestamp": ts,
        "X-Landed-Signature": signature,
    }


def _sample_mime(
    *, message_id: str | None = "<offer-1@acme.com>", body: str = "Job offer"
) -> bytes:
    lines = [
        'From: "Acme Recruiting" <jobs@acme.com>',
        "To: original-recipient@gmail.com",
        "Subject: =?UTF-8?B?UmVtb3RlIFJvbGUgLSBDYWbDqQ==?=",
        "Date: Mon, 30 Nov 2026 10:00:00 -0400",
        "Content-Type: text/plain; charset=utf-8",
    ]
    if message_id is not None:
        lines.append(f"Message-ID: {message_id}")
    lines.extend(["", body])
    return "\r\n".join(lines).encode()


async def test_inbound_email_valid_signature_stores_email_for_envelope_recipient(
    migrated_db_url: str,
) -> None:
    fixed_now = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
    user_id = await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        inbound_local_part="alice.8f3k2q1234",
        now=fixed_now,
    )
    recipient = "ALICE.8F3K2Q1234@in.landed.local"
    raw_body = _sample_mime()
    headers = _sign_headers(
        recipient=recipient,
        timestamp=int(fixed_now.timestamp()),
        raw_body=raw_body,
    )
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        response = await client.post("/inbound/email", content=raw_body, headers=headers)

    assert response.status_code == 202
    assert response.json() == {"status": "accepted"}

    engine = create_async_engine(migrated_db_url)
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text(
                        "SELECT user_id, message_id, from_address, subject, "
                        "body_text, body_html, sent_at, received_at, raw_size "
                        "FROM inbound_emails"
                    )
                )
            ).one()
            assert str(row.user_id) == user_id
            assert row.message_id == "<offer-1@acme.com>"
            assert row.from_address == "jobs@acme.com"
            assert row.subject == "Remote Role - Café"
            assert row.body_text == "Job offer"
            assert row.body_html is None
            assert row.sent_at == datetime(2026, 11, 30, 14, 0, tzinfo=UTC)
            assert row.received_at == fixed_now
            assert row.raw_size == len(raw_body)
    finally:
        await engine.dispose()


async def test_inbound_email_rejects_bad_signature_missing_headers_and_expired_timestamps(
    migrated_db_url: str,
) -> None:
    fixed_now = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
    await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        inbound_local_part="alice.8f3k2q1234",
        now=fixed_now,
    )
    recipient = "alice.8f3k2q1234@in.landed.local"
    raw_body = _sample_mime()
    ts = int(fixed_now.timestamp())
    valid_headers = _sign_headers(recipient=recipient, timestamp=ts, raw_body=raw_body)

    bad_requests: list[tuple[bytes, dict[str, str]]] = [
        (
            raw_body,
            _sign_headers(
                recipient=recipient,
                timestamp=ts,
                raw_body=raw_body,
                secret="wrong-secret-key-with-at-least-32-chars",
            ),
        ),
        (_sample_mime(body="Tampered body"), valid_headers),
        (raw_body, {**valid_headers, "X-Landed-Recipient": "other.1234567890@in.landed.local"}),
        (raw_body, {k: v for k, v in valid_headers.items() if k != "X-Landed-Signature"}),
        (raw_body, {k: v for k, v in valid_headers.items() if k != "X-Landed-Timestamp"}),
        (raw_body, {k: v for k, v in valid_headers.items() if k != "X-Landed-Recipient"}),
        (
            raw_body,
            _sign_headers(
                recipient=recipient,
                timestamp=int((fixed_now - timedelta(seconds=301)).timestamp()),
                raw_body=raw_body,
            ),
        ),
        (
            raw_body,
            _sign_headers(
                recipient=recipient,
                timestamp=int((fixed_now + timedelta(seconds=301)).timestamp()),
                raw_body=raw_body,
            ),
        ),
    ]

    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))
    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        for body, headers in bad_requests:
            resp = await client.post("/inbound/email", content=body, headers=headers)
            assert resp.status_code == 401

    engine = create_async_engine(migrated_db_url)
    try:
        async with engine.connect() as conn:
            count = (await conn.execute(text("SELECT count(*) FROM inbound_emails"))).scalar_one()
            assert count == 0
    finally:
        await engine.dispose()


async def test_inbound_email_drops_unknown_recipient_and_wrong_domain_with_202(
    migrated_db_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fixed_now = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
    await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        inbound_local_part="alice.8f3k2q1234",
        now=fixed_now,
    )
    raw_body = _sample_mime(body="SENSITIVE_EMAIL_BODY")
    ts = int(fixed_now.timestamp())
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))

    with caplog.at_level(logging.INFO):
        async with (
            application.router.lifespan_context(application),
            AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
        ):
            for recipient in ("unknown.0000000000@in.landed.local", "alice.8f3k2q1234@wrong.dev"):
                headers = _sign_headers(recipient=recipient, timestamp=ts, raw_body=raw_body)
                resp = await client.post("/inbound/email", content=raw_body, headers=headers)
                assert resp.status_code == 202
                assert resp.json() == {"status": "accepted"}

    assert "SENSITIVE_EMAIL_BODY" not in caplog.text
    engine = create_async_engine(migrated_db_url)
    try:
        async with engine.connect() as conn:
            count = (await conn.execute(text("SELECT count(*) FROM inbound_emails"))).scalar_one()
            assert count == 0
    finally:
        await engine.dispose()


async def test_inbound_email_deduplicates_same_message_id_for_same_user(
    migrated_db_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    fixed_now = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
    await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        inbound_local_part="alice.8f3k2q1234",
        now=fixed_now,
    )
    await _insert_user(
        migrated_db_url,
        email="bob@example.com",
        inbound_local_part="bob.1111111111",
        now=fixed_now,
    )
    raw_body = _sample_mime(message_id="<retry-1@acme.com>", body="RETRY_SECRET_BODY")
    ts = int(fixed_now.timestamp())
    alice_headers = _sign_headers(
        recipient="alice.8f3k2q1234@in.landed.local", timestamp=ts, raw_body=raw_body
    )
    bob_headers = _sign_headers(
        recipient="bob.1111111111@in.landed.local", timestamp=ts, raw_body=raw_body
    )
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))

    with caplog.at_level(logging.INFO):
        async with (
            application.router.lifespan_context(application),
            AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
        ):
            first = await client.post("/inbound/email", content=raw_body, headers=alice_headers)
            second = await client.post("/inbound/email", content=raw_body, headers=alice_headers)
            third = await client.post("/inbound/email", content=raw_body, headers=bob_headers)

    assert first.status_code == 202
    assert first.json() == {"status": "accepted"}
    assert second.status_code == 202
    assert second.json() == {"status": "accepted"}
    assert third.status_code == 202
    assert third.json() == {"status": "accepted"}
    assert "RETRY_SECRET_BODY" not in caplog.text

    engine = create_async_engine(migrated_db_url)
    try:
        async with engine.connect() as conn:
            count = (await conn.execute(text("SELECT count(*) FROM inbound_emails"))).scalar_one()
            assert count == 2
    finally:
        await engine.dispose()


async def test_inbound_email_deduplicates_missing_message_id_by_body_hash(
    migrated_db_url: str,
) -> None:
    fixed_now = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
    await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        inbound_local_part="alice.8f3k2q1234",
        now=fixed_now,
    )
    raw_body = _sample_mime(message_id=None, body="No message id body")
    headers = _sign_headers(
        recipient="alice.8f3k2q1234@in.landed.local",
        timestamp=int(fixed_now.timestamp()),
        raw_body=raw_body,
    )
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        first = await client.post("/inbound/email", content=raw_body, headers=headers)
        second = await client.post("/inbound/email", content=raw_body, headers=headers)

    assert first.status_code == 202
    assert second.status_code == 202

    engine = create_async_engine(migrated_db_url)
    try:
        async with engine.connect() as conn:
            message_ids = (
                (await conn.execute(text("SELECT message_id FROM inbound_emails"))).scalars().all()
            )
            assert message_ids == [hashlib.sha256(raw_body).hexdigest()]
    finally:
        await engine.dispose()


async def test_inbound_email_returns_413_for_oversized_body_before_reading_all(
    migrated_db_url: str,
) -> None:
    fixed_now = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
    max_bytes = 256
    oversized_body = _sample_mime(body="x" * 400)
    recipient = "alice.8f3k2q1234@in.landed.local"
    headers = _sign_headers(
        recipient=recipient,
        timestamp=int(fixed_now.timestamp()),
        raw_body=oversized_body,
    )
    application = create_app(
        settings=_make_settings(migrated_db_url, inbound_max_bytes=max_bytes),
        clock=FakeClock(fixed_now),
    )

    chunks_yielded = 0

    async def chunked_stream() -> AsyncIterator[bytes]:
        nonlocal chunks_yielded
        for idx in range(10):
            chunks_yielded += 1
            yield b"a" * 100
            if idx == 9:  # pragma: no cover
                return

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        resp_content_length = await client.post(
            "/inbound/email", content=oversized_body, headers=headers
        )
        stream_headers = {k: v for k, v in headers.items() if k.lower() != "content-length"}
        resp_stream = await client.post(
            "/inbound/email", content=chunked_stream(), headers=stream_headers
        )

    assert resp_content_length.status_code == 413
    assert resp_stream.status_code == 413
    assert chunks_yielded < 10


async def test_inbound_email_returns_400_for_garbage_body(migrated_db_url: str) -> None:
    fixed_now = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
    await _insert_user(
        migrated_db_url,
        email="alice@example.com",
        inbound_local_part="alice.8f3k2q1234",
        now=fixed_now,
    )
    garbage = b"this is definitely not an email message"
    headers = _sign_headers(
        recipient="alice.8f3k2q1234@in.landed.local",
        timestamp=int(fixed_now.timestamp()),
        raw_body=garbage,
    )
    application = create_app(settings=_make_settings(migrated_db_url), clock=FakeClock(fixed_now))

    async with (
        application.router.lifespan_context(application),
        AsyncClient(transport=ASGITransport(app=application), base_url="http://test") as client,
    ):
        response = await client.post("/inbound/email", content=garbage, headers=headers)

    assert response.status_code == 400
