import secrets
import string
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

MIN_PASSWORD_LENGTH = 12
INBOUND_PREFIX_MAX_LENGTH = 12
INBOUND_PREFIX_FALLBACK = "user"
INBOUND_SUFFIX_LENGTH = 10
INBOUND_ALPHABET = string.ascii_lowercase + string.digits
MAX_INBOUND_GENERATION_ATTEMPTS = 5
DEFAULT_INBOUND_EMAIL_DOMAIN = "in.landed.local"


def normalize_email(email: str) -> str:
    """Strip surrounding whitespace and lowercase the email address."""
    return email.strip().lower()


def generate_inbound_local_part(email: str) -> str:
    """Generate a per-user inbound email local part formatted as '{prefix}.{suffix}'."""
    local_source = normalize_email(email).partition("@")[0]
    slug = "".join(ch for ch in local_source if ch in INBOUND_ALPHABET)[:INBOUND_PREFIX_MAX_LENGTH]
    prefix = slug or INBOUND_PREFIX_FALLBACK
    suffix = "".join(secrets.choice(INBOUND_ALPHABET) for _ in range(INBOUND_SUFFIX_LENGTH))
    return f"{prefix}.{suffix}"


def format_inbound_email(local_part: str, domain: str) -> str:
    """Build a full inbound email address from a local part and configured domain."""
    return f"{local_part}@{domain.strip().lower()}"


def extract_inbound_local_part(address: str, expected_domain: str) -> str | None:
    """Return the normalized local part if address matches expected_domain, else None."""
    normalized = address.strip().lower()
    local_part, sep, domain = normalized.partition("@")
    if not sep or not local_part or "@" in domain:
        return None
    if domain != expected_domain.strip().lower():
        return None
    return local_part


@dataclass(frozen=True, slots=True)
class User:
    """Domain entity representing an application user."""

    id: UUID
    email: str
    inbound_local_part: str
    password_hash: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class PasswordHasher(Protocol):
    """Port for hashing plain-text passwords."""

    def hash(self, password: str) -> str: ...


class UserRepository(Protocol):
    """Persistence port for user entities."""

    async def get_by_id(self, user_id: UUID) -> User | None: ...

    async def get_by_email(self, email: str) -> User | None: ...

    async def get_by_inbound_local_part(self, local_part: str) -> User | None: ...

    async def add(self, user: User) -> User: ...
