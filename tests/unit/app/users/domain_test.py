import re
import secrets
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

import app.users.domain as domain_module
from app.users.domain import (
    User,
    extract_inbound_local_part,
    format_inbound_email,
    generate_inbound_local_part,
    normalize_email,
)


def test_normalize_email_strips_whitespace_and_lowercases() -> None:
    assert normalize_email("  Alice.Example@Domain.COM \n") == "alice.example@domain.com"


def test_generate_inbound_local_part_format_and_prefix_slug() -> None:
    local_part = generate_inbound_local_part("  Jeyker.Dev+work@Example.COM ")

    assert re.fullmatch(r"[a-z0-9]{1,12}\.[a-z0-9]{10}", local_part) is not None
    prefix, suffix = local_part.split(".")
    assert prefix == "jeykerdevwor"
    assert len(prefix) == 12
    assert len(suffix) == 10


def test_generate_inbound_local_part_falls_back_to_user_when_slug_is_empty() -> None:
    local_part = generate_inbound_local_part("._-+@example.com")

    prefix, suffix = local_part.split(".")
    assert prefix == "user"
    assert re.fullmatch(r"[a-z0-9]{10}", suffix) is not None


def test_generate_inbound_local_part_uses_secrets_choice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_choice(seq: str) -> str:
        calls.append(seq)
        return "a"

    monkeypatch.setattr(secrets, "choice", fake_choice)

    local_part = generate_inbound_local_part("alice@example.com")

    assert local_part == "alice.aaaaaaaaaa"
    assert len(calls) == 10
    assert all(seq == "abcdefghijklmnopqrstuvwxyz0123456789" for seq in calls)


def test_format_and_extract_inbound_email() -> None:
    assert format_inbound_email("alice.8f3k2q1234", "IN.Landed.Local") == (
        "alice.8f3k2q1234@in.landed.local"
    )
    assert (
        extract_inbound_local_part("  ALICE.8F3K2Q1234@IN.LANDED.LOCAL ", "in.landed.local")
        == "alice.8f3k2q1234"
    )
    assert extract_inbound_local_part("alice.8f3k2q1234@other.domain", "in.landed.local") is None
    assert extract_inbound_local_part("invalid-address", "in.landed.local") is None


def test_user_dataclass_is_frozen() -> None:
    now = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
    user = User(
        id=uuid4(),
        email="alice@example.com",
        inbound_local_part="alice.1234567890",
        password_hash="hashed",
        is_active=True,
        created_at=now,
        updated_at=now,
    )

    with pytest.raises(FrozenInstanceError):
        user.email = "other@example.com"  # type: ignore[misc]


def test_users_domain_does_not_import_framework_libraries() -> None:
    assert domain_module.__file__ is not None
    source_text = Path(domain_module.__file__).read_text(encoding="utf-8")
    for forbidden in ("fastapi", "pydantic", "sqlalchemy", "random"):
        assert forbidden not in source_text
