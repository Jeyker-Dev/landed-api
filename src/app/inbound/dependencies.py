from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.passwords import PasswordHasher
from app.clock import Clock
from app.config import Settings
from app.db import get_session
from app.inbound.repository import SqlAlchemyInboundEmailRepository
from app.inbound.service import InboundEmailService
from app.users.repository import SqlAlchemyUserRepository
from app.users.service import UserService


def get_inbound_email_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> InboundEmailService:
    """Build InboundEmailService with request-scoped repositories and app singletons."""
    settings: Settings = request.app.state.settings
    clock: Clock = request.app.state.clock
    hasher: PasswordHasher = request.app.state.password_hasher
    user_service = UserService(
        users=SqlAlchemyUserRepository(session),
        hasher=hasher,
        clock=clock,
        inbound_email_domain=settings.inbound_email_domain,
    )
    return InboundEmailService(
        users=user_service,
        emails=SqlAlchemyInboundEmailRepository(session),
        clock=clock,
    )
