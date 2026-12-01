from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.users.domain import User
from app.users.errors import EmailAlreadyRegistered, InboundAddressCollision
from app.users.models import UserModel

_INBOUND_CONSTRAINTS = frozenset(
    {"ix_users_inbound_local_part", "uq_users_inbound_local_part", "users_inbound_local_part_key"}
)


def _is_inbound_collision(exc: IntegrityError) -> bool:
    orig = exc.orig
    if orig is None:
        return False
    cause = getattr(orig, "__cause__", None)
    constraint_name = getattr(cause, "constraint_name", None)
    if constraint_name in _INBOUND_CONSTRAINTS:
        return True
    detail = getattr(orig, "detail", None) or ""
    return "Key (inbound_local_part)=" in detail or "inbound_local_part" in str(orig)


def _to_domain(model: UserModel) -> User:
    return User(
        id=model.id,
        email=model.email,
        inbound_local_part=model.inbound_local_part,
        password_hash=model.password_hash,
        is_active=model.is_active,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


class SqlAlchemyUserRepository:
    """SQLAlchemy implementation of UserRepository."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, user_id: UUID) -> User | None:
        stmt = select(UserModel).where(UserModel.id == user_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return _to_domain(model) if model is not None else None

    async def get_by_email(self, email: str) -> User | None:
        stmt = select(UserModel).where(UserModel.email == email)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return _to_domain(model) if model is not None else None

    async def get_by_inbound_local_part(self, local_part: str) -> User | None:
        normalized = local_part.strip().lower()
        stmt = select(UserModel).where(UserModel.inbound_local_part == normalized)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return _to_domain(model) if model is not None else None

    async def add(self, user: User) -> User:
        model = UserModel(
            id=user.id,
            email=user.email,
            inbound_local_part=user.inbound_local_part,
            password_hash=user.password_hash,
            is_active=user.is_active,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )
        self._session.add(model)
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            if _is_inbound_collision(exc):
                raise InboundAddressCollision(
                    f"Inbound local part {user.inbound_local_part!r} is already in use."
                ) from exc
            raise EmailAlreadyRegistered(f"Email {user.email!r} is already registered.") from exc
        return _to_domain(model)
