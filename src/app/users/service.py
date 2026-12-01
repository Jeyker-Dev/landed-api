from uuid import UUID, uuid4

from app.clock import Clock
from app.users.domain import (
    DEFAULT_INBOUND_EMAIL_DOMAIN,
    MAX_INBOUND_GENERATION_ATTEMPTS,
    MIN_PASSWORD_LENGTH,
    PasswordHasher,
    User,
    UserRepository,
    extract_inbound_local_part,
    generate_inbound_local_part,
    normalize_email,
)
from app.users.errors import (
    EmailAlreadyRegistered,
    InboundAddressCollision,
    PasswordTooShort,
)


class UserService:
    """Application service for user management use cases."""

    def __init__(
        self,
        users: UserRepository,
        hasher: PasswordHasher,
        clock: Clock,
        inbound_email_domain: str = DEFAULT_INBOUND_EMAIL_DOMAIN,
    ) -> None:
        self._users = users
        self._hasher = hasher
        self._clock = clock
        self._inbound_email_domain = inbound_email_domain

    async def create_user(self, email: str, password: str) -> User:
        """Validate, normalize, hash password, and persist a new active user."""
        normalized_email = normalize_email(email)
        if len(password) < MIN_PASSWORD_LENGTH:
            raise PasswordTooShort(
                f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
            )

        existing = await self._users.get_by_email(normalized_email)
        if existing is not None:
            raise EmailAlreadyRegistered(f"Email {normalized_email!r} is already registered.")

        now = self._clock.now()
        user_id = uuid4()
        password_hash = self._hasher.hash(password)

        for attempt in range(1, MAX_INBOUND_GENERATION_ATTEMPTS + 1):
            user = User(
                id=user_id,
                email=normalized_email,
                inbound_local_part=generate_inbound_local_part(normalized_email),
                password_hash=password_hash,
                is_active=True,
                created_at=now,
                updated_at=now,
            )
            try:
                return await self._users.add(user)
            except InboundAddressCollision as exc:
                if attempt == MAX_INBOUND_GENERATION_ATTEMPTS:
                    raise InboundAddressCollision(
                        f"Could not allocate a unique inbound email address for "
                        f"{normalized_email!r} after {MAX_INBOUND_GENERATION_ATTEMPTS} attempts."
                    ) from exc

        raise AssertionError("unreachable")  # pragma: no cover

    async def get_by_id(self, user_id: UUID) -> User | None:
        """Retrieve a user by primary identifier."""
        return await self._users.get_by_id(user_id)

    async def get_by_email(self, email: str) -> User | None:
        """Retrieve a user by normalized email address."""
        return await self._users.get_by_email(normalize_email(email))

    async def get_by_inbound_email(self, address: str) -> User | None:
        """Retrieve a user by full inbound email address if its domain matches configuration."""
        local_part = extract_inbound_local_part(address, self._inbound_email_domain)
        if local_part is None:
            return None
        return await self._users.get_by_inbound_local_part(local_part)
